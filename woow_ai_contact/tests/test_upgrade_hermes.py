# -*- coding: utf-8 -*-
"""18.0.2.0.0 -> 18.0.2.1.0 (migrations/18.0.2.1.0/post-migrate.py): Hermes
is not supported any more. A connection 18.0.2.0.0 marked as a Hermes agent
is kept unchanged as an ordinary LiteLLM (OpenAI compatible) connection and
logged; Odoo drops the two columns at the end of -u.

post_install: these tests also run right after an upgrade with --test-enable,
once Odoo has dropped the columns (at_install tests of a -u run before that).
The 18.0.2.0.0 columns are added back in the test transaction."""
import importlib.util
import logging
import os
from unittest.mock import patch

from odoo.tests.common import tagged

from .common import BACKEND_POST, TEST_KEY, AiContactCase, openai_ok


def load_post_migrate():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'migrations', '18.0.2.1.0', 'post-migrate.py')
    spec = importlib.util.spec_from_file_location('odoo.addons.woow_ai_contact.migrate_18_0_2_1_0', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'woow_ai_contact')
class TestUpgradeHermes(AiContactCase):

    def add_hermes_columns(self, marked):
        """The two 18.0.2.0.0 columns, with `marked` flagged as a Hermes agent (confirmed)."""
        cr = self.env.cr
        self.env.flush_all()
        cr.execute("ALTER TABLE woow_ai_connection ADD COLUMN IF NOT EXISTS is_hermes BOOLEAN, "
                   "ADD COLUMN IF NOT EXISTS hermes_locked_confirmed BOOLEAN")
        cr.execute("UPDATE woow_ai_connection SET is_hermes = TRUE, hermes_locked_confirmed = TRUE WHERE id = %s",
                   (marked.id,))

    def state(self, connection):
        self.env.cr.execute("SELECT active, backend_type, endpoint_url, api_key_secret = %s FROM woow_ai_connection "
                            "WHERE id = %s", (TEST_KEY, connection.id))
        return self.env.cr.fetchone()

    def test_marked_connection_kept_and_logged(self):
        marked = self.connection
        marked.write({'endpoint_url': 'http://hermes.ai.svc.cluster.local:8642/v1', 'api_key': TEST_KEY})
        self.add_hermes_columns(marked)
        before = self.state(marked), self.state(self.n8n_connection)
        script = load_post_migrate()
        # logging.INFO, not 'INFO': Odoo names its RUNBOT level (25) "INFO" too
        with self.assertLogs('odoo.addons.woow_ai_contact', logging.INFO) as logs:
            script.migrate(self.env.cr, '18.0.2.0.0')
        self.assertEqual((self.state(marked), self.state(self.n8n_connection)), before, 'nothing is changed')
        hermes_lines = [line for line in logs.output if 'Hermes' in line]
        self.assertEqual(len(hermes_lines), 1)
        self.assertIn('Hermes is not supported any more. 1 AI connection(s)', hermes_lines[0])
        self.assertIn("(id, backend): [(%s, 'openai')]" % marked.id, hermes_lines[0])
        self.assertTrue(hermes_lines[0].startswith('INFO:'))
        # it is an ordinary LiteLLM connection: ready, and its assistant answers as on 18.0.2.0.0
        self.env.invalidate_all()
        self.assertEqual(marked.readiness, 'ok')
        chat = self.chat(self.internal)
        self.post(chat, self.internal, '還能回嗎？')
        job = self.jobs(chat)
        with patch(BACKEND_POST, return_value=openai_ok('可以')) as post:
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(post.call_args.args[0], 'http://hermes.ai.svc.cluster.local:8642/v1/chat/completions')

    def test_nothing_to_report(self):
        script = load_post_migrate()
        # 18.0.1.x and 18.0.2.1.0 databases have no such column; a new install runs nothing
        def hermes_calls(info):
            return [call for call in info.call_args_list if 'Hermes' in call.args[0]]

        with patch.object(script._logger, 'info') as info:
            self.assertEqual(script.hermes_connections(self.env.cr), [])
            script.migrate(self.env.cr, '18.0.1.8.1')
        self.assertFalse(hermes_calls(info))
        with patch.object(script._logger, 'info') as info, \
                patch.object(script, 'reload_translations') as reload_translations:
            self.assertIsNone(script.migrate(self.env.cr, None))
        info.assert_not_called()
        reload_translations.assert_not_called()
        # 18.0.2.0.0 without any marked connection: no Hermes line either
        self.env.flush_all()
        self.env.cr.execute("ALTER TABLE woow_ai_connection ADD COLUMN IF NOT EXISTS is_hermes BOOLEAN")
        with patch.object(script._logger, 'info') as info:
            script.migrate(self.env.cr, '18.0.2.0.0')
        self.assertFalse(hermes_calls(info))

    def test_translations_reloaded(self):
        # Odoo 18 keeps the old translation of a label or help whose English changed and loads the .po without
        # overwriting it: the script loads this module's shipped translations over the old ones
        self.env['res.lang']._activate_lang('zh_TW')
        selection = self.env.ref('woow_ai_contact.selection__woow_ai_connection__backend_type__openai')
        field = self.env['ir.model.fields']._get('woow.ai.connection', 'has_data_tools')
        selection.update_field_translations('name', {'zh_TW': 'OpenAI 相容（Hermes、LiteLLM）'})
        field.update_field_translations('help', {'zh_TW': '例如接了 Odoo MCP 的 Hermes'})
        load_post_migrate().migrate(self.env.cr, '18.0.2.0.0')
        self.env.invalidate_all()
        self.assertEqual(selection.with_context(lang='zh_TW').name, 'LiteLLM（OpenAI 相容）')
        self.assertNotIn('Hermes', field.with_context(lang='zh_TW').help)
        self.assertIn('n8n', field.with_context(lang='zh_TW').help)

    def test_hermes_columns_and_fields_gone(self):
        # after an install or the end of an upgrade (Odoo's _process_end drops the removed fields' columns)
        self.assertFalse(self.env['ir.model.fields'].search([('model', '=', 'woow.ai.connection'),
                                                             ('name', 'ilike', 'hermes')]))
        self.env.cr.execute("""SELECT column_name FROM information_schema.columns
                                WHERE table_name = 'woow_ai_connection' AND column_name ILIKE '%hermes%'""")
        self.assertFalse(self.env.cr.fetchall())
