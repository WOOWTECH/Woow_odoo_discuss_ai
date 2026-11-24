# -*- coding: utf-8 -*-
"""18.0.2.0.0 -> 18.0.2.1.0 (migrations/18.0.2.1.0/post-migrate.py): Hermes
is not supported any more. A connection 18.0.2.0.0 marked as a Hermes agent
is kept unchanged as an ordinary LiteLLM (OpenAI compatible) connection and
logged; Odoo drops the two columns at the end of -u (checked by the real
upgrade in the sandbox, see the PR).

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


@tagged('woow_ai_contact')
class TestUpgradeHermes(AiContactCase):

    def add_hermes_columns(self, marked):
        """The two 18.0.2.0.0 columns, with `marked` flagged as a Hermes agent (confirmed)."""
        cr = self.env.cr
        self.env.flush_all()
        cr.execute("ALTER TABLE woow_ai_connection ADD COLUMN is_hermes BOOLEAN, "
                   "ADD COLUMN hermes_locked_confirmed BOOLEAN")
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
        self.assertEqual(len(logs.output), 1)
        self.assertIn('Hermes is not supported any more. 1 AI connection(s)', logs.output[0])
        self.assertIn('ids [%s]' % marked.id, logs.output[0])
        self.assertTrue(logs.output[0].startswith('INFO:'))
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
        with patch.object(script._logger, 'info') as info:
            self.assertEqual(script.hermes_connection_ids(self.env.cr), [])
            script.migrate(self.env.cr, '18.0.1.8.1')
            self.assertIsNone(script.migrate(self.env.cr, None))
        info.assert_not_called()
        # 18.0.2.0.0 without any marked connection: no log either
        self.env.flush_all()
        self.env.cr.execute("ALTER TABLE woow_ai_connection ADD COLUMN is_hermes BOOLEAN")
        with patch.object(script._logger, 'info') as info:
            script.migrate(self.env.cr, '18.0.2.0.0')
        info.assert_not_called()
