# -*- coding: utf-8 -*-
"""18.0.2.2.0: Discuss AI follows the cross-product contract v1 (docs/CONTRACT.md).

What the upgrade changes in the data, each step logged (INFO, ids and counts only):

- "Safe for Customers" (``customer_safe``) is no longer computed from the
  18.0.2.0.0 capability boxes. A LiteLLM connection is always safe for
  customers (contract "F4"), so its stored value becomes True. An n8n
  connection keeps its stored value: an administrator ticks it after checking
  the workflow.
- n8n timeouts: up to 18.0.2.1.0 an n8n call waited at most 90 seconds,
  whatever was stored; from 18.0.2.2.0 the stored value counts, up to 300.
  Stored values above 90 become 90, so no effective wait changes. The longest
  timeout of the active connections (the dispatcher's time budget follows it)
  is logged before and after.
- Portal customers get answers only through connections safe for customers.
  So that nothing in use stops, the n8n connections of active AI assistants
  shared with portal customers (the Portal group is allowed, or a portal user
  is under Shared With, with direct chats on) are ticked safe for customers
  first; their ids are logged, and their forms say "ticked by the upgrade"
  (list filter "Ticked by the Upgrade") until an administrator checks the
  workflow and confirms or unticks it.
- Monthly usage: ``total_tokens`` becomes a stored column; the rows of before
  (and rows a rollback to 18.0.2.1.0 counted on) get prompt + completion tokens.
- Active AI assistants whose connection is not ready (archived, no endpoint
  URL, or LiteLLM without key or model) are logged. From 18.0.2.2.0 they
  answer with one notice and no backend call; 18.0.2.1.0 called the backend
  and posted the error message each time. The README says what to check
  before the upgrade.
- This module's translations are reloaded over the old ones (the 18.0.2.1.0
  rule): labels changed (後端網址, 未就緒, 歡迎訊息...).

The first run is recorded (system parameter FIRST_RUN_PARAM; a new install
records it too). The script runs again only when the module is upgraded after
a rollback below 18.0.2.2.0; such a run settles only the connections that
upgrade itself creates (the 18.0.2.0.0 step, from 18.0.1.x), so what
administrators decided since the first run stays (a connection they unticked,
a longer n8n timeout).
"""

import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.woow_ai_contact.hooks import UPGRADE_2_2_0_PARAM as FIRST_RUN_PARAM

_logger = logging.getLogger(__name__)


def connections_to_settle(cr):
    """The connections whose n8n timeout (and customer tick) this run may set: None (all of them) on the
    first run; afterwards the ids of the connections created in this transaction, i.e. by this upgrade's
    18.0.2.0.0 step after a rollback to 18.0.1.x (a rollback to 18.0.2.1.0 keeps the connections and so
    what administrators decided on them). Odoo stamps create_date with the transaction's start time."""
    cr.execute("SELECT 1 FROM ir_config_parameter WHERE key = %s", (FIRST_RUN_PARAM,))
    if not cr.fetchone():
        return None
    cr.execute("SELECT id FROM woow_ai_connection WHERE create_date >= (now() AT TIME ZONE 'UTC') ORDER BY id")
    return [row[0] for row in cr.fetchall()]


def record_first_run(env):
    """Record the first run (FIRST_RUN_PARAM: its time, UTC), once."""
    ICP = env['ir.config_parameter'].sudo()
    if not ICP.get_param(FIRST_RUN_PARAM):
        ICP.set_param(FIRST_RUN_PARAM, str(env.cr.now().replace(microsecond=0)))


def longest_timeout(cr):
    """The longest timeout of the active connections that active assistants use (what the dispatcher's
    time budget follows), or None."""
    cr.execute("""
        SELECT max(n.timeout_seconds) FROM woow_ai_connection n
         WHERE n.active AND EXISTS (SELECT 1 FROM woow_ai_contact c WHERE c.connection_id = n.id AND c.active)
    """)
    return (cr.fetchone() or [None])[0]


def set_litellm_customer_safe(cr):
    """LiteLLM connections are always safe for customers. A connection without a value (on the path from
    18.0.1.x, the 18.0.2.0.0 step of this upgrade creates the n8n ones without it) is not. Returns the
    LiteLLM ids changed."""
    cr.execute("UPDATE woow_ai_connection SET customer_safe = FALSE WHERE customer_safe IS NULL "
               "AND backend_type <> 'openai'")
    cr.execute("""UPDATE woow_ai_connection SET customer_safe = TRUE
                   WHERE backend_type = 'openai' AND customer_safe IS NOT TRUE RETURNING id""")
    return sorted(row[0] for row in cr.fetchall())


def tick_portal_shared_n8n(env):
    """Tick "Safe for Customers" on the n8n connections of the active AI assistants that portal customers
    chat with today, so that nothing in use stops, among the connections this run settles
    (connections_to_settle). Each is marked ticked by the upgrade (customer_safe_by_upgrade), shown on its
    form until an administrator checks the workflow. Returns the connection ids ticked."""
    scope = connections_to_settle(env.cr)
    contacts = env['woow.ai.contact'].search([('discuss_direct_chat', '=', True)]).filtered('portal_shared')
    connections = contacts.connection_id.filtered(
        lambda c: c.backend_type == 'n8n' and not c.customer_safe and (scope is None or c.id in scope))
    if connections:
        connections.write({'customer_safe': True, 'customer_safe_by_upgrade': True})
    return sorted(connections.ids)


def clamp_n8n_timeouts(cr):
    """n8n timeouts above 90 s become 90 s (the effective cap until 18.0.2.1.0), on the connections this run
    settles (connections_to_settle). Returns the ids changed."""
    scope = connections_to_settle(cr)
    cr.execute("""UPDATE woow_ai_connection SET timeout_seconds = 90
                   WHERE backend_type = 'n8n' AND timeout_seconds > 90 AND (%s OR id = ANY(%s)) RETURNING id""",
               (scope is None, scope or []))
    return sorted(row[0] for row in cr.fetchall())


def fill_total_tokens(cr):
    """Stored totals = prompt + completion: the rows of before (NULL), and rows a rollback to 18.0.2.1.0
    counted on meanwhile (that code does not keep the column)."""
    cr.execute("""UPDATE woow_ai_usage_month
                     SET total_tokens = COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)
                   WHERE total_tokens IS DISTINCT FROM COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)""")
    return cr.rowcount


def blocked_assistants(env):
    """(assistant id, connection id) of the active AI assistants whose connection is not ready."""
    blocked = env['woow.ai.connection'].with_context(active_test=False).search([('readiness', '=', 'blocked')])
    contacts = env['woow.ai.contact'].search([('connection_id', 'in', blocked.ids)], order='id')
    return [(contact.id, contact.connection_id.id) for contact in contacts]


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    before = longest_timeout(cr)
    safe = set_litellm_customer_safe(cr)
    _logger.info("woow_ai_contact 18.0.2.2.0: %s LiteLLM connection(s) marked safe for customers (always, contract "
                 "v1): %s", len(safe), safe)
    env.invalidate_all()
    ticked = tick_portal_shared_n8n(env)
    _logger.info("woow_ai_contact 18.0.2.2.0: portal customers now get answers only through connections safe for "
                 "customers; %s n8n connection(s) used by assistants shared with portal customers were ticked safe "
                 "for customers so they keep answering. Check these workflows (no company data, no tools, no memory "
                 "across conversations): %s; their forms say so until confirmed (filter 'Ticked by the Upgrade')",
                 len(ticked), ticked)
    clamped = clamp_n8n_timeouts(cr)
    _logger.info("woow_ai_contact 18.0.2.2.0: %s n8n connection(s) had a timeout above 90 s, set to 90 s (the "
                 "effective wait until now): %s; longest timeout of the active connections: %s s before, %s s "
                 "after", len(clamped), clamped, before, longest_timeout(cr))
    _logger.info("woow_ai_contact 18.0.2.2.0: total tokens stored on %s monthly usage row(s)", fill_total_tokens(cr))
    env.invalidate_all()
    blocked = blocked_assistants(env)
    if blocked:
        _logger.info("woow_ai_contact 18.0.2.2.0: %s active AI assistant(s) use a connection that is not ready; they "
                     "now answer with one notice and no backend call. Fix the connection (URL, key, LiteLLM "
                     "model) or archive the assistant, (assistant id, connection id): %s", len(blocked), blocked)
    langs = env['woow.ai.connection']._reload_module_translations()
    if langs:
        _logger.info("woow_ai_contact 18.0.2.2.0: translations of this module reloaded over the old ones (%s)",
                     ', '.join(langs))
    record_first_run(env)
