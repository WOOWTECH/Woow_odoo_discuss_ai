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
LiteLLM or n8n: replies are no longer filtered for Hermes "MEDIA:" lines.
The script runs once per upgrade to 18.0.2.1.0; the flag column is gone
after it.

Translations: Odoo 18 builds such as the PaaS image's 18.0-20250807 keep the
old translation of a field label, help or selection value whose English
changed (ir_model.upsert_en merges the languages), and right after this
script Odoo loads the module's .po without overwriting. An upgraded database would still show, for example in zh_TW,
"OpenAI 相容（Hermes、LiteLLM）", helps naming Hermes or Live Chat, or the
18.0.1.x name 「AI 聯絡人」. So this module's shipped translations are loaded
once over the old ones here. A translation an administrator changed for one
of this module's labels, helps or views is replaced by the shipped one;
noupdate records (the scheduled actions, the bot tag) are not overwritten by
Odoo and keep their names.
"""

import logging
from urllib.parse import urlsplit

from odoo import SUPERUSER_ID, api
from odoo.tools import sql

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


def reload_translations(cr):
    """Load woow_ai_contact's .po files over the existing translations, for the installed languages
    other than English. Returns the language codes."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module'].search([('name', '=', 'woow_ai_contact')])._update_translations(
            filter_lang=langs, overwrite=True)
    return langs


def migrate(cr, version):
    if not version:
        return
    found = sorted(set(hermes_connections(cr)) | set(hermes_host_connections(cr)))
    if found:
        _logger.info("woow_ai_contact 18.0.2.1.0: Hermes is not supported any more. %s AI connection(s) were "
                     "marked as Hermes agents or point at a host named like Hermes; they are kept as they are, "
                     "(id, backend): %s. Point them at LiteLLM or n8n, or archive them", len(found), found)
    langs = reload_translations(cr)
    if langs:
        _logger.info("woow_ai_contact 18.0.2.1.0: translations of this module reloaded over the old ones (%s)",
                     ', '.join(langs))
