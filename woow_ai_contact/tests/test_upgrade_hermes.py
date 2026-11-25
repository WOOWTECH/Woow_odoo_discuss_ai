# -*- coding: utf-8 -*-
"""Upgrade to 18.0.2.1.0 (migrations/18.0.2.1.0): Hermes is not supported any
more. A connection 18.0.2.0.0 marked as a Hermes agent is kept unchanged as an
ordinary LiteLLM (OpenAI compatible) connection and logged; Odoo drops the
two columns at the end of -u. Connections of a Hermes host, and possibly
Hermes ones (no model, or documents as links), are logged too. The upgrade
stops while the removed Live Chat bridge is installed (pre-migrate).

post_install: these tests also run right after an upgrade with --test-enable,
once Odoo has dropped the columns (at_install tests of a -u run before that).
The 18.0.2.0.0 columns are added back in the test transaction."""
import importlib.util
import logging
import os
from unittest.mock import patch

import polib

from odoo.exceptions import UserError
from odoo.tests.common import tagged
from odoo.tools.misc import file_path

from .common import BACKEND_POST, TEST_KEY, AiContactCase, openai_ok


def load_post_migrate(name='post-migrate'):
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'migrations', '18.0.2.1.0', name + '.py')
    spec = importlib.util.spec_from_file_location(
        'odoo.addons.woow_ai_contact.migrate_18_0_2_1_0_%s' % name.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lines(logs, marker):
    return [line for line in logs.output if marker in line]


NOT_SUPPORTED = 'Hermes is not supported any more'
POSSIBLY = 'possibly Hermes'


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
        # (scoped to this test's records: an upgraded database may hold other connections of Hermes hosts)
        hermes_lines = lines(logs, NOT_SUPPORTED)
        self.assertEqual(len(hermes_lines), 1)
        self.assertIn("(%s, 'openai')" % marked.id, hermes_lines[0])
        self.assertFalse(any("(%s, 'openai')" % marked.id in line for line in lines(logs, POSSIBLY)))
        self.assertNotIn("(%s, 'n8n')" % self.n8n_connection.id, hermes_lines[0])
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
        # 18.0.1.x and 18.0.2.1.0 databases have no such column; a new install runs nothing. Only connections
        # of a Hermes host, and possibly Hermes ones, are reported then (none among this test's records; an
        # upgraded database may have some)
        def check(info, expected, marker=NOT_SUPPORTED):
            calls = [call for call in info.call_args_list if marker in call.args[0]]
            if expected:
                self.assertEqual([call.args[2] for call in calls], [expected])
            else:
                self.assertFalse(calls)

        expected = script.hermes_host_connections(self.env.cr)
        possible = [c for c in script.possibly_hermes_connections(self.env.cr) if c not in expected]
        mine = (self.connection | self.n8n_connection).ids
        self.assertFalse([c for c in expected + possible if c[0] in mine])
        with patch.object(script._logger, 'info') as info:
            self.assertEqual(script.hermes_connections(self.env.cr), [])
            script.migrate(self.env.cr, '18.0.1.8.1')
        check(info, expected)
        check(info, possible, POSSIBLY)
        with patch.object(script._logger, 'info') as info, \
                patch.object(script, 'reload_translations') as reload_translations:
            self.assertIsNone(script.migrate(self.env.cr, None))
        info.assert_not_called()
        reload_translations.assert_not_called()
        # 18.0.2.0.0 without any marked connection: no more than the Hermes hosts either
        self.env.flush_all()
        self.env.cr.execute("ALTER TABLE woow_ai_connection ADD COLUMN IF NOT EXISTS is_hermes BOOLEAN")
        with patch.object(script._logger, 'info') as info:
            script.migrate(self.env.cr, '18.0.2.0.0')
        check(info, expected)
        check(info, possible, POSSIBLY)

    def test_possibly_hermes_reported(self):
        # a Hermes behind a host not named like Hermes: the 18.0.1.2.0 rule (no model, or documents as links)
        Connection = self.env['woow.ai.connection']
        no_model = Connection.create({'name': 'No model', 'endpoint_url': 'https://agent.example.com/v1',
                                      'api_key': TEST_KEY})
        links = Connection.create({'name': 'Links', 'endpoint_url': 'https://agent2.example.com/v1',
                                   'api_key': TEST_KEY, 'model': 'm', 'document_mode': 'link'})
        n8n = Connection.create({'name': 'Flow', 'backend_type': 'n8n', 'endpoint_url': 'https://n8n.example.com/w'})
        script = load_post_migrate()
        found = script.possibly_hermes_connections(self.env.cr)
        self.assertIn((no_model.id, 'openai'), found)
        self.assertIn((links.id, 'openai'), found)
        self.assertFalse([c for c in found if c[0] in (n8n | self.connection).ids])
        with self.assertLogs('odoo.addons.woow_ai_contact', logging.INFO) as logs:
            script.migrate(self.env.cr, '18.0.1.8.1')
        possibly = lines(logs, POSSIBLY)
        self.assertEqual(len(possibly), 1)
        self.assertIn("(%s, 'openai')" % no_model.id, possibly[0])
        self.assertIn("(%s, 'openai')" % links.id, possibly[0])
        self.assertFalse(any("(%s, " % no_model.id in line for line in lines(logs, NOT_SUPPORTED)))

    def test_bridge_installed_stops_the_upgrade(self):
        # pre-migrate: the removed Live Chat bridge must be uninstalled with the previous image first
        script = load_post_migrate('pre-migrate')
        Module = self.env['ir.module.module']
        bridge = Module.search([('name', '=', script.BRIDGE)]) or Module.create({'name': script.BRIDGE})
        for state in ('installed', 'to upgrade', 'to remove'):
            bridge.state = state
            self.env.flush_all()
            with self.subTest(state=state), self.assertRaises(UserError) as caught:
                script.migrate(self.env.cr, '18.0.2.0.0')
            self.assertIn('Uninstall woow_ai_contact_livechat with the previous image first', str(caught.exception))
        for state in ('uninstalled', 'uninstallable'):
            bridge.state = state
            self.env.flush_all()
            self.assertIsNone(script.migrate(self.env.cr, '18.0.2.0.0'))
        bridge.state = 'installed'
        self.env.flush_all()
        self.assertIsNone(script.migrate(self.env.cr, None), 'a new install checks nothing')

    def test_hermes_host_reported_from_18_0_1(self):
        # 18.0.1.x knew no flag: a connection whose host name contains "hermes" is reported too (its MEDIA:
        # lines are no longer filtered); "hermes" elsewhere in the URL does not count
        self.connection.write({'endpoint_url': 'http://hermes.ai.svc.cluster.local:8642/v1', 'api_key': TEST_KEY})
        self.n8n_connection.endpoint_url = 'https://n8n.example.com/webhook/hermes-like'
        script = load_post_migrate()
        found = script.hermes_host_connections(self.env.cr)
        self.assertIn((self.connection.id, 'openai'), found)
        self.assertNotIn((self.n8n_connection.id, 'n8n'), found)
        with self.assertLogs('odoo.addons.woow_ai_contact', logging.INFO) as logs:
            script.migrate(self.env.cr, '18.0.1.8.1')
        hermes_lines = lines(logs, NOT_SUPPORTED)
        self.assertEqual(len(hermes_lines), 1)
        self.assertIn("(%s, 'openai')" % self.connection.id, hermes_lines[0])

    def test_translations_reloaded(self):
        # Odoo 18 (18.0-20250807) keeps the old translation of a label, help or view text whose English changed
        # and loads the .po without overwriting it: the script loads this module's shipped translations over them
        self.env['res.lang']._activate_lang('zh_TW')
        selection = self.env.ref('woow_ai_contact.selection__woow_ai_connection__backend_type__openai')
        # (a help that names n8n in this version: has_data_tools' help no longer does since 18.0.2.2.0)
        field = self.env['ir.model.fields']._get('woow.ai.connection', 'customer_safe')
        selection.update_field_translations('name', {'zh_TW': 'OpenAI 相容（Hermes、LiteLLM）'})
        field.update_field_translations('help', {'zh_TW': '例如接了 Odoo MCP 的 Hermes'})
        view = self.env.ref('woow_ai_contact.view_woow_ai_connection_form')
        source = next(t['source'] for t in view.get_field_translations('arch_db')[0]
                      if t['source'].startswith('Images always go inline.'))
        view.update_field_translations('arch_db', {'zh_TW': {source: 'Hermes 請選「只給下載連結」'}})
        self.assertIn('Hermes', view.with_context(lang='zh_TW').arch_db)
        with self.assertLogs('odoo.addons.woow_ai_contact', logging.INFO) as logs:
            load_post_migrate().migrate(self.env.cr, '18.0.2.0.0')
        self.assertTrue(any('reloaded over the old ones (zh_TW)' in line for line in logs.output), logs.output)
        self.env.invalidate_all()
        self.assertEqual(selection.with_context(lang='zh_TW').name, 'LiteLLM（OpenAI 相容）')
        self.assertNotIn('Hermes', field.with_context(lang='zh_TW').help)
        self.assertIn('n8n', field.with_context(lang='zh_TW').help)
        arch_zh = view.with_context(lang='zh_TW').arch_db
        self.assertNotIn('Hermes', arch_zh)
        self.assertIn('模型不收檔案時只給簽名連結', arch_zh)

    def test_reload_keeps_shared_core_names(self):
        # the core models this module extends (their ir.model rows carry an xmlid of this module too) keep
        # their names, an administrator's own included; this module's own texts get the shipped ones
        self.env['res.lang']._activate_lang('zh_TW')
        channel_model = self.env['ir.model']._get('discuss.channel')
        partner_model = self.env['ir.model']._get('res.partner')
        channel_model.update_field_translations('name', {'zh_TW': '自訂頻道名稱'})
        partner_model.update_field_translations('name', {'zh_TW': '客戶'})
        selection = self.env.ref('woow_ai_contact.selection__woow_ai_connection__backend_type__openai')
        selection.update_field_translations('name', {'zh_TW': 'OpenAI 相容（Hermes、LiteLLM）'})
        menu = self.env.ref('woow_ai_contact.menu_woow_ai_connection')
        menu.update_field_translations('name', {'zh_TW': '舊選單名稱'})
        load_post_migrate().migrate(self.env.cr, '18.0.2.0.0')
        self.env.invalidate_all()
        self.assertEqual(channel_model.with_context(lang='zh_TW').name, '自訂頻道名稱')
        self.assertEqual(partner_model.with_context(lang='zh_TW').name, '客戶')
        self.assertEqual(selection.with_context(lang='zh_TW').name, 'LiteLLM（OpenAI 相容）')
        self.assertEqual(menu.with_context(lang='zh_TW').name, 'AI 連線')

    def test_shared_core_model_names_match_odoo(self):
        # an overwrite load of this module's .po (--i18n-overwrite; the 18.0.2.1.0 reload puts them back) writes
        # the zh_TW name of the core models this module extends (their ir.model records carry an xmlid of this
        # module too): it must be Odoo's own term, so nothing is renamed
        ours = polib.pofile(file_path('woow_ai_contact/i18n/zh_TW.po'))
        for model, core_po in (('res.partner', 'base/i18n/zh_TW.po'), ('res.users', 'base/i18n/zh_TW.po'),
                               ('discuss.channel', 'mail/i18n/zh_TW.po')):
            xml_name = 'model_' + model.replace('.', '_')

            def term(pofile, module):
                ref = 'model:ir.model,name:%s.%s' % (module, xml_name)  # polib keeps such a reference whole
                return next((entry.msgstr for entry in pofile
                             if any(occurrence[0] == ref for occurrence in entry.occurrences)), None)

            with self.subTest(model=model):
                core = term(polib.pofile(file_path(core_po)), core_po.split('/')[0])
                self.assertTrue(core)
                self.assertEqual(term(ours, 'woow_ai_contact'), core)

    def test_hermes_columns_and_fields_gone(self):
        # after an install or the end of an upgrade (Odoo's _process_end drops the removed fields' columns)
        self.assertFalse(self.env['ir.model.fields'].search([('model', '=', 'woow.ai.connection'),
                                                             ('name', 'ilike', 'hermes')]))
        self.env.cr.execute("""SELECT column_name FROM information_schema.columns
                                WHERE table_name = 'woow_ai_connection' AND column_name ILIKE '%hermes%'""")
        self.assertFalse(self.env.cr.fetchall())
