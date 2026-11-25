# -*- coding: utf-8 -*-
"""18.0.1.8.1 -> 18.0.2.0.0: every AI contact gets its own AI connection.

Up to 18.0.1.8.1 the backend settings were columns of ``woow_ai_contact``.
The upgrade creates one ``woow.ai.connection`` per assistant (named after it),
copies the settings, copies the key from SQL column to SQL column (never
through the ORM, never logged) and sets ``connection_id``. Idempotent: an
assistant that already has a connection is left alone.

The old columns stay in ``woow_ai_contact`` for one version, so a rollback to
18.0.1.8.1 keeps working: Odoo drops the column of a field removed from the
code at the end of ``-u`` (the field's reflection, whose xmlid is not loaded
any more, is unlinked by ``ir.model.data._process_end`` and
``ir.model.fields.unlink`` runs ``DROP COLUMN``), so their reflections are
kept out of that cleanup (``noupdate``). A later version drops them on purpose.
"""

import json
import logging

from odoo import api, models
from odoo.tools import SQL, sql

from .ai_connection import (DEFAULT_MAX_DOWNLOAD_MB, DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT, MAX_DOWNLOAD_MB,
                            MAX_MAX_RETRIES, MAX_TIMEOUT)

_logger = logging.getLogger(__name__)

# columns of woow_ai_contact that moved to woow_ai_connection (18.0.2.0.0)
LEGACY_COLUMNS = ('backend_type', 'endpoint_url', 'model', 'timeout_seconds', 'max_retries', 'openai_stream',
                  'document_mode', 'log_payload', 'download_domains', 'max_download_mb')
# fields removed from woow.ai.contact whose reflection must survive the upgrade (their column stays)
LEGACY_SELECTION_FIELDS = ('backend_type', 'document_mode')
# noupdate records renamed by 18.0.2.0.0 (old English name -> new); admins' own names are kept
RENAMED_RECORDS = (
    ('ir.cron', 'ir_cron_run_ai_jobs', 'AI Contacts: Run AI Replies', 'AI Assistants: Run AI Replies',
     'AI 助理：執行 AI 回覆'),
    ('ir.cron', 'ir_cron_cleanup_ai_logs', 'AI Contacts: Delete Old Call Logs and Jobs',
     'AI Assistants: Delete Old Call Logs and Jobs', 'AI 助理：清除舊的呼叫紀錄與工作'),
    ('res.partner.category', 'partner_category_ai_contact', 'AI Contact', 'AI Assistant', 'AI 助理'),
)


def _clamp(value, low, high, default):
    if value is None:
        return default
    return max(low, min(int(value), high))


class WoowAiConnectionMigration(models.Model):
    _inherit = 'woow.ai.connection'

    @api.model
    def _legacy_contact_columns(self):
        """The 18.0.1.8.1 backend columns still present in woow_ai_contact."""
        cr = self.env.cr
        return [column for column in LEGACY_COLUMNS + ('api_key_secret',)
                if sql.column_exists(cr, 'woow_ai_contact', column)]

    @api.model
    def _keep_legacy_contact_columns(self):
        """Keep the reflections of the moved contact fields out of the end of
        the upgrade's cleanup, so Odoo does not drop their columns."""
        names = ['field_woow_ai_contact__%s' % column for column in LEGACY_COLUMNS]
        patterns = ['selection__woow_ai_contact__%s__%%' % field for field in LEGACY_SELECTION_FIELDS]
        self.env.cr.execute("""
            UPDATE ir_model_data SET noupdate = TRUE
             WHERE module = 'woow_ai_contact' AND COALESCE(noupdate, FALSE) = FALSE
               AND ((model = 'ir.model.fields' AND name IN %s)
                    OR (model = 'ir.model.fields.selection' AND name LIKE ANY(%s)))
        """, (tuple(names), patterns))
        return self.env.cr.rowcount

    @api.model
    def _migrate_legacy_contacts(self):
        """Give every AI assistant without a connection its own connection,
        made from its 18.0.1.8.1 columns (see the module docstring).

        Returns:
            dict: {woow.ai.contact id: woow.ai.connection id} created now
        """
        cr = self.env.cr
        columns = self._legacy_contact_columns()
        if not columns:
            return {}
        kept = self._keep_legacy_contact_columns()
        select = ', '.join(column if column in columns else 'NULL AS %s' % column for column in LEGACY_COLUMNS)
        self.env['woow.ai.contact'].flush_model()
        cr.execute("SELECT id, name, %s FROM woow_ai_contact WHERE connection_id IS NULL ORDER BY id"  # noqa: S608
                   % select)  # fixed column names
        rows = cr.dictfetchall()
        created = {}
        Connection = self.sudo().with_context(active_test=False, tracking_disable=True)
        lang = self._migration_lang()
        for row in rows:
            backend_type = row['backend_type'] if row['backend_type'] in ('openai', 'n8n') else 'openai'
            document_mode = self._legacy_document_mode(row, backend_type)
            name = Connection.with_context(lang=lang).env._('%(name)s (AI Connection)', name=row['name'] or '?')
            connection = Connection.create({
                'name': name,
                'description': Connection.with_context(lang=lang).env._(
                    'Created by the 18.0.2.0.0 upgrade from the settings of the AI assistant "%(name)s".',
                    name=row['name'] or '?'),
                'backend_type': backend_type,
                'model': row['model'] or False,
                'timeout_seconds': _clamp(row['timeout_seconds'], 5, MAX_TIMEOUT, DEFAULT_TIMEOUT),
                'max_retries': _clamp(row['max_retries'], 0, MAX_MAX_RETRIES, DEFAULT_MAX_RETRIES),
                'openai_stream': row['openai_stream'] is not False,
                'document_mode': document_mode,
                'log_payload': bool(row['log_payload']),
                'download_domains': row['download_domains'] or False,
                'max_download_mb': _clamp(row['max_download_mb'], 1, MAX_DOWNLOAD_MB, DEFAULT_MAX_DOWNLOAD_MB),
            })
            connection.flush_recordset()
            # the endpoint and the key exactly as they were, SQL to SQL (the key is never read into Python)
            key_value = 'c.api_key_secret' if 'api_key_secret' in columns else 'NULL'
            url_value = 'c.endpoint_url' if 'endpoint_url' in columns else 'NULL'
            cr.execute("""
                UPDATE woow_ai_connection n
                   SET endpoint_url = %s, api_key_secret = %s
                  FROM woow_ai_contact c
                 WHERE c.id = %%s AND n.id = %%s
            """ % (url_value, key_value), (row['id'], connection.id))  # noqa: S608 - fixed column names
            cr.execute("UPDATE woow_ai_contact SET connection_id = %s WHERE id = %s AND connection_id IS NULL",
                       (connection.id, row['id']))
            connection.invalidate_recordset()
            created[row['id']] = connection.id
        self.env['woow.ai.contact'].invalidate_model(['connection_id'])
        self.env.flush_all()
        # call logs of before the upgrade belong to the assistant's connection
        cr.execute("""
            UPDATE woow_ai_call_log l SET connection_id = c.connection_id
              FROM woow_ai_contact c
             WHERE l.contact_id = c.id AND l.connection_id IS NULL AND c.connection_id IS NOT NULL
        """)
        logs = cr.rowcount
        renamed = self._rename_legacy_records()
        _logger.info("woow_ai_contact 18.0.2.0.0: %s AI connection(s) created for %s AI assistant(s), %s call "
                     "log(s) linked, %s old column reflection(s) kept for a rollback, %s record(s) renamed",
                     len(created), len(rows), logs, kept, renamed)
        return created

    @staticmethod
    def _legacy_document_mode(row, backend_type):
        """document_mode of an 18.0.1.x contact: 'file' or 'link'. 'text' (removed
        by 18.0.1.4.0) is 'link'; a database older than 18.0.1.2.0 has no such
        column: the 18.0.1.2.0 rule (OpenAI compatible without a model: 'link',
        else 'file')."""
        mode = row['document_mode']
        if mode in ('file', 'link'):
            return mode
        if mode == 'text':
            return 'link'
        return 'link' if backend_type == 'openai' and not (row['model'] or '').strip() else 'file'

    @api.model
    def _migration_lang(self):
        """Language of the names given to the new records: the administrator's."""
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        return self.env['woow.ai.contact']._installed_lang(admin.lang if admin else None)

    @api.model
    def _rename_legacy_records(self):
        """noupdate records of this module still named "AI Contact(s)…" get
        their new name, in English and in Traditional Chinese."""
        renamed = 0
        installed = {code for code, _name in self.env['res.lang'].get_installed()}
        for model, xmlid, old, new, new_zh in RENAMED_RECORDS:
            record = self.env.ref('woow_ai_contact.%s' % xmlid, raise_if_not_found=False)
            if not record or record._name != model:
                continue
            record = record.sudo().with_context(active_test=False)
            if record.with_context(lang='en_US').name != old:
                continue
            # a cron's name is the one of its server action
            target = record.ir_actions_server_id if model == 'ir.cron' else record
            if target._fields['name'].translate:
                translations = {'en_US': new}
                if 'zh_TW' in installed:
                    translations['zh_TW'] = new_zh
                target.update_field_translations('name', translations)
            else:
                target.name = new
            renamed += 1
        return renamed

    # --- Translations (18.0.2.1.0 rule, reused by later upgrades) ---

    @api.model
    def _shared_translations(self):
        """Raw translated values of this module's records that other modules own too (the core models it
        extends), as (table, column, id, value): put back after a reload."""
        cr = self.env.cr
        cr.execute("""SELECT DISTINCT d.model, d.res_id FROM ir_model_data d
                        JOIN ir_model_data o ON o.model = d.model AND o.res_id = d.res_id AND o.module <> d.module
                       WHERE d.module = 'woow_ai_contact' ORDER BY d.model, d.res_id""")
        kept = []
        for model_name, res_id in cr.fetchall():
            if model_name not in self.env:
                continue
            model = self.env[model_name]
            for name, field in model._fields.items():
                if not (field.translate and field.store and field.column_type):
                    continue
                cr.execute(SQL('SELECT %s FROM %s WHERE id = %s', SQL.identifier(name),
                               SQL.identifier(model._table), res_id))
                row = cr.fetchone()
                if row:
                    kept.append((model._table, name, res_id, row[0]))
        return kept

    @api.model
    def _reload_module_translations(self):
        """Load woow_ai_contact's .po files over the existing translations of this module's own records, for
        the installed languages other than English: Odoo 18 keeps the old translation of a label, help or
        view text whose English changed, and loads the .po without overwriting. Records other modules own
        too get their translations back; noupdate records are not overwritten by Odoo. Returns the
        language codes."""
        env = self.env
        cr = env.cr
        langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
        if not langs:
            return langs
        kept = self._shared_translations()
        env.flush_all()
        env['ir.module.module'].search([('name', '=', 'woow_ai_contact')])._update_translations(
            filter_lang=langs, overwrite=True)
        for table, column, res_id, value in kept:
            cr.execute(SQL('UPDATE %s SET %s = %s WHERE id = %s', SQL.identifier(table), SQL.identifier(column),
                           None if value is None else json.dumps(value), res_id))
        env.invalidate_all()
        return langs
