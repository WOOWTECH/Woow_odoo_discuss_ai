# -*- coding: utf-8 -*-
"""18.0.2.1.0: AI connections are n8n or LiteLLM only; Hermes is not supported any more.

18.0.2.0.0 could mark an OpenAI compatible connection as a Hermes agent
(``is_hermes``, ``hermes_locked_confirmed``). Both fields are removed: Odoo
drops their columns at the end of this ``-u`` (ir.model.data._process_end).
The connections themselves are not changed (backend, active, URL, key,
settings): from now on they are ordinary connections of their backend
(normally LiteLLM; 18.0.2.0.0 also let an administrator tick an n8n one).
Discuss direct chats never checked the Hermes confirmation, so they answer
as before. The connections that were marked, and on every upgrade path (also
from 18.0.1.x, which knew no flag) the connections whose endpoint host name
contains "hermes", are logged (INFO), so an administrator can point them at
LiteLLM or n8n: replies are no longer filtered for Hermes "MEDIA:" lines. A
Hermes behind a host not named like Hermes is not found by its name, so a
second INFO line lists the LiteLLM (OpenAI compatible) connections set up
the way Hermes ones were (the 18.0.1.2.0 rule: no model, or documents sent
as links only) as possibly Hermes. The script runs once per upgrade to
18.0.2.1.0; the flag column is gone after it.

Translations: Odoo 18 builds such as the PaaS image's 18.0-20250807 keep the
old translation of a field label, help or selection value whose English
changed (ir_model.upsert_en merges the languages), and right after this
script Odoo loads the module's .po without overwriting. An upgraded database would still show, for example in zh_TW,
"OpenAI 相容（Hermes、LiteLLM）", helps naming Hermes or Live Chat, or the
18.0.1.x name 「AI 聯絡人」. So this module's shipped translations are loaded
once over the old ones here, for this module's own records only: field
labels and helps, option names, views, menus, actions and the constraint
message, in every installed language but English. A translation an
administrator changed for one of them is replaced by the shipped one.
Records this module shares with other modules (the core models it extends:
Contact, User, Discussion Channel) get their translations back as they were
before the load, and noupdate records (the scheduled actions, the bot tag)
are not overwritten by Odoo.
"""

import json
import logging
from urllib.parse import urlsplit

from odoo import SUPERUSER_ID, api
from odoo.tools import SQL, sql

_logger = logging.getLogger(__name__)


def hermes_connections(cr):
    """(id, backend type) of the AI connections 18.0.2.0.0 marked as Hermes agents ([] without that column)."""
    if not sql.column_exists(cr, 'woow_ai_connection', 'is_hermes'):
        return []
    cr.execute("SELECT id, backend_type FROM woow_ai_connection WHERE is_hermes ORDER BY id")
    return [tuple(row) for row in cr.fetchall()]


def hermes_host_connections(cr):
    """(id, backend type) of the AI connections whose endpoint host name contains "hermes"."""
    if not sql.table_exists(cr, 'woow_ai_connection'):
        return []
    cr.execute("SELECT id, backend_type, endpoint_url FROM woow_ai_connection WHERE endpoint_url ILIKE '%hermes%' "
               "ORDER BY id")
    found = []
    for connection_id, backend_type, url in cr.fetchall():
        try:
            host = (urlsplit(url.strip()).hostname or '').lower()
        except ValueError:
            continue
        if 'hermes' in host:
            found.append((connection_id, backend_type))
    return found


def possibly_hermes_connections(cr):
    """(id, backend type) of the LiteLLM (OpenAI compatible) connections set up the way Hermes ones were
    (the 18.0.1.2.0 rule): no model, or documents sent as links only."""
    if not sql.table_exists(cr, 'woow_ai_connection'):
        return []
    cr.execute("""SELECT id, backend_type FROM woow_ai_connection
                   WHERE backend_type = 'openai' AND (COALESCE(btrim(model), '') = '' OR document_mode = 'link')
                   ORDER BY id""")
    return [tuple(row) for row in cr.fetchall()]


def shared_translations(env):
    """Raw translated values of this module's records that other modules own too (the core models it
    extends), as (table, column, id, value): put back after the reload."""
    cr = env.cr
    cr.execute("""SELECT DISTINCT d.model, d.res_id FROM ir_model_data d
                    JOIN ir_model_data o ON o.model = d.model AND o.res_id = d.res_id AND o.module <> d.module
                   WHERE d.module = 'woow_ai_contact' ORDER BY d.model, d.res_id""")
    kept = []
    for model_name, res_id in cr.fetchall():
        if model_name not in env:
            continue
        model = env[model_name]
        for name, field in model._fields.items():
            if not (field.translate and field.store and field.column_type):
                continue
            cr.execute(SQL('SELECT %s FROM %s WHERE id = %s', SQL.identifier(name), SQL.identifier(model._table),
                           res_id))
            row = cr.fetchone()
            if row:
                kept.append((model._table, name, res_id, row[0]))
    return kept


def reload_translations(cr):
    """Load woow_ai_contact's .po files over the existing translations of this module's own records,
    for the installed languages other than English. Returns the language codes."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if not langs:
        return langs
    kept = shared_translations(env)
    env.flush_all()
    env['ir.module.module'].search([('name', '=', 'woow_ai_contact')])._update_translations(
        filter_lang=langs, overwrite=True)
    for table, column, res_id, value in kept:
        cr.execute(SQL('UPDATE %s SET %s = %s WHERE id = %s', SQL.identifier(table), SQL.identifier(column),
                       None if value is None else json.dumps(value), res_id))
    env.invalidate_all()
    return langs


def migrate(cr, version):
    if not version:
        return
    found = sorted(set(hermes_connections(cr)) | set(hermes_host_connections(cr)))
    if found:
        _logger.info("woow_ai_contact 18.0.2.1.0: Hermes is not supported any more. %s AI connection(s) were "
                     "marked as Hermes agents or point at a host named like Hermes; they are kept as they are, "
                     "(id, backend): %s. Point them at LiteLLM or n8n, or archive them", len(found), found)
    possible = [connection for connection in possibly_hermes_connections(cr) if connection not in found]
    if possible:
        _logger.info("woow_ai_contact 18.0.2.1.0: possibly Hermes: %s LiteLLM (OpenAI compatible) connection(s) "
                     "have no model or send documents as links only, the way Hermes ones were set up; a Hermes "
                     "behind a host not named like Hermes is not found by its name. Check them, (id, backend): %s",
                     len(possible), possible)
    langs = reload_translations(cr)
    if langs:
        _logger.info("woow_ai_contact 18.0.2.1.0: translations of this module reloaded over the old ones (%s)",
                     ', '.join(langs))
