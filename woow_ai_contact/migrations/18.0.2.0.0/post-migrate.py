# -*- coding: utf-8 -*-
"""18.0.2.0.0: "AI connection" and "AI assistant" are split.

Every AI contact (now "AI assistant") gets its own AI connection made from its
backend settings; the key is copied from SQL column to SQL column. The old
columns stay in woow_ai_contact for one version (rollback to 18.0.1.8.1).
Idempotent. See models/ai_connection_migration.py.
"""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['woow.ai.connection']._migrate_legacy_contacts()
