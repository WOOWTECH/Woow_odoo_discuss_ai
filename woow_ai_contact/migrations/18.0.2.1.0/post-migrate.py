# -*- coding: utf-8 -*-
"""18.0.2.1.0: AI connections are n8n or LiteLLM only; Hermes is not supported any more.

18.0.2.0.0 could mark an OpenAI compatible connection as a Hermes agent
(``is_hermes``, ``hermes_locked_confirmed``). Both fields are removed: Odoo
drops their columns at the end of this ``-u`` (ir.model.data._process_end).
The connections themselves are not changed (active, URL, key, settings):
they are ordinary LiteLLM (OpenAI compatible) connections from now on.
Discuss direct chats never checked the Hermes confirmation, so they answer
as before. The connections that were marked are logged (INFO), so an
administrator can point them at LiteLLM or n8n.

From 18.0.1.x nothing is marked (the flag came with 18.0.2.0.0). Running it
again finds nothing: the column is gone after the first upgrade.
"""

import logging

from odoo.tools import sql

_logger = logging.getLogger(__name__)


def hermes_connection_ids(cr):
    """Ids of the AI connections 18.0.2.0.0 marked as Hermes agents ([] without that column)."""
    if not sql.column_exists(cr, 'woow_ai_connection', 'is_hermes'):
        return []
    cr.execute("SELECT id FROM woow_ai_connection WHERE is_hermes ORDER BY id")
    return [row[0] for row in cr.fetchall()]


def migrate(cr, version):
    if not version:
        return
    ids = hermes_connection_ids(cr)
    if ids:
        _logger.info("woow_ai_contact 18.0.2.1.0: Hermes is not supported any more. %s AI connection(s) "
                     "marked as Hermes agents are kept unchanged as LiteLLM (OpenAI compatible) connections, "
                     "ids %s: point them at LiteLLM or n8n", len(ids), ids)
