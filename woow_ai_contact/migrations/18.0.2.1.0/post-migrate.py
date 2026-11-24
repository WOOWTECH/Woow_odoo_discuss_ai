# -*- coding: utf-8 -*-
"""18.0.2.1.0: AI connections are n8n or LiteLLM only; Hermes is not supported any more.

18.0.2.0.0 could mark an OpenAI compatible connection as a Hermes agent
(``is_hermes``, ``hermes_locked_confirmed``). Both fields are removed: Odoo
drops their columns at the end of this ``-u`` (ir.model.data._process_end).
The connections themselves are not changed (backend, active, URL, key,
settings): from now on they are ordinary connections of their backend
(normally LiteLLM; 18.0.2.0.0 also let an administrator tick an n8n one).
Discuss direct chats never checked the Hermes confirmation, so they answer
as before. The connections that were marked are logged (INFO), so an
administrator can point them at LiteLLM or n8n.

From 18.0.1.x nothing is marked (the flag came with 18.0.2.0.0). Running it
again finds nothing: the column is gone after the first upgrade.

Translations: Odoo 18 keeps the old translation of a field label, help or
selection value whose English changed (ir_model.upsert_en merges the
languages), and right after this script it loads the module's .po without
overwriting. An upgraded database would still show, for example in zh_TW,
"OpenAI 相容（Hermes、LiteLLM）", helps naming Hermes or Live Chat, or the
18.0.1.x name 「AI 聯絡人」. So this module's shipped translations are loaded
once over the old ones here. A translation an administrator changed for one
of this module's labels, helps or views is replaced by the shipped one;
noupdate records (the scheduled actions, the bot tag) are not overwritten by
Odoo and keep their names.
"""

import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import sql

_logger = logging.getLogger(__name__)


def hermes_connections(cr):
    """(id, backend type) of the AI connections 18.0.2.0.0 marked as Hermes agents ([] without that column)."""
    if not sql.column_exists(cr, 'woow_ai_connection', 'is_hermes'):
        return []
    cr.execute("SELECT id, backend_type FROM woow_ai_connection WHERE is_hermes ORDER BY id")
    return [tuple(row) for row in cr.fetchall()]


def reload_translations(cr):
    """Load woow_ai_contact's .po files of the installed languages over the existing translations."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['ir.module.module'].search([('name', '=', 'woow_ai_contact')])._update_translations(overwrite=True)


def migrate(cr, version):
    if not version:
        return
    marked = hermes_connections(cr)
    if marked:
        _logger.info("woow_ai_contact 18.0.2.1.0: Hermes is not supported any more. %s AI connection(s) were "
                     "marked as Hermes agents and are kept as they are, (id, backend): %s. Point them at LiteLLM "
                     "or n8n, or archive them", len(marked), marked)
    reload_translations(cr)
    _logger.info("woow_ai_contact 18.0.2.1.0: translations of this module reloaded over the old ones")
