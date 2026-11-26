# -*- coding: utf-8 -*-
"""18.0.1.8.1 -> 18.0.2.0.0 (models/ai_connection_migration.py): every AI
contact gets its own AI connection, keys copied SQL to SQL.

The 18.0.1.8.1 state is rebuilt in the test transaction: the old backend
columns of woow_ai_contact are added back and filled, connection_id is
emptied and the connections are deleted. The real upgrade (-u on a database
installed with 18.0.1.8.1) is run in the sandbox (see the PR)."""
import hashlib
import hmac
import importlib.util
import json
import os
from unittest.mock import patch

from odoo import Command
from odoo.tests.common import tagged

from .common import BACKEND_POST, AiContactCase, add_legacy_contact_columns, http_response, make_contact, openai_ok

SECRETS = {  # placeholders, not real keys
    'advisor': 'hmac-placeholder-secret',
    'contact': 'sk-placeholder-key',
    'hermes': 'hermes-placeholder-key',
}


def load_post_migrate(version='18.0.2.0.0'):
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'migrations', version, 'post-migrate.py')
    # a module under odoo.addons.woow_ai_contact, so its log lines reach the tests' assertLogs
    spec = importlib.util.spec_from_file_location(
        'odoo.addons.woow_ai_contact.migrate_%s_post_migrate' % version.replace('.', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(job):
    job._run_job(commit=False)
    return job


@tagged('woow_ai_contact')
class TestUpgradeSplit(AiContactCase):

    def legacy(self, contact, **values):
        assignments = ', '.join('%s = %%s' % column for column in values)
        self.env.cr.execute('UPDATE woow_ai_contact SET %s WHERE id = %%s' % assignments,  # noqa: S608
                            (*values.values(), contact.id))

    def setUp(self):
        super().setUp()
        cr = self.env.cr
        groups = [self.env.ref('base.group_user').id]
        # woow_prod's one contact: n8n, internal only, HMAC secret, push key, welcome message
        self.advisor = make_contact(self.env, self.connection, name='智居顧問', welcome_message='您好',
                                    allowed_group_ids=[Command.set(groups)])
        self.push_key = self.advisor.action_generate_push_key()['context']['default_push_key']
        self.hermes = make_contact(self.env, self.connection, name='Hermes Helper')
        self.n8n.active = False  # an archived one too
        add_legacy_contact_columns(cr)
        self.env.flush_all()
        self.legacy(self.advisor, backend_type='n8n', endpoint_url='https://n8n.example.com/webhook/advisor/chat',
                    api_key_secret=SECRETS['advisor'], model=None, timeout_seconds=300, max_retries=1,
                    openai_stream=True, document_mode='file', log_payload=False, download_domains=None,
                    max_download_mb=20)
        self.legacy(self.contact, backend_type='openai', endpoint_url='https://llm.example.com/v1',
                    api_key_secret=SECRETS['contact'], model='test-model', timeout_seconds=120, max_retries=2,
                    openai_stream=False, document_mode='file', log_payload=True,
                    download_domains='files.example.com', max_download_mb=5)
        self.legacy(self.hermes, backend_type='openai', endpoint_url='http://hermes.ai.svc.cluster.local:8642/v1',
                    api_key_secret=SECRETS['hermes'], model=None, timeout_seconds=99999, max_retries=7,
                    openai_stream=True, document_mode='link', log_payload=False, download_domains=None,
                    max_download_mb=None)
        self.legacy(self.n8n, backend_type='n8n', endpoint_url='https://n8n.example.com/webhook/abc',
                    api_key_secret=None, model=None, timeout_seconds=90, max_retries=0, openai_stream=True,
                    document_mode='text', log_payload=False, download_domains='files.example.com',
                    max_download_mb=20)
        # a call log of before the upgrade
        self.old_log = self.env['woow.ai.call.log'].create({'contact_id': self.advisor.id, 'status': 'ok'})
        # 18.0.1.8.1: no connections, no connection_id
        cr.execute("ALTER TABLE woow_ai_contact ALTER COLUMN connection_id DROP NOT NULL")
        cr.execute("UPDATE woow_ai_contact SET connection_id = NULL")
        cr.execute("UPDATE woow_ai_call_log SET connection_id = NULL")
        cr.execute("DELETE FROM woow_ai_connection")
        self.env.invalidate_all()
        self.contacts = self.advisor | self.contact | self.hermes | self.n8n

    def migrate(self):
        created = self.env['woow.ai.connection']._migrate_legacy_contacts()
        self.env.invalidate_all()
        return created

    def same_key(self, contact):
        """The connection's key equals the 18.0.1.8.1 one: compared in SQL, never read."""
        self.env.cr.execute("""
            SELECT c.api_key_secret IS NOT DISTINCT FROM n.api_key_secret
              FROM woow_ai_contact c JOIN woow_ai_connection n ON n.id = c.connection_id
             WHERE c.id = %s""", (contact.id,))
        return self.env.cr.fetchone()[0]

    def key_is(self, connection, value):
        self.env.cr.execute("SELECT api_key_secret = %s FROM woow_ai_connection WHERE id = %s", (value, connection.id))
        return self.env.cr.fetchone()[0]

    def test_one_connection_per_contact(self):
        created = self.migrate()
        Contact = self.env['woow.ai.contact'].with_context(active_test=False)
        self.assertEqual(set(created), set(Contact.search([]).ids))
        for contact in self.contacts:
            connection = contact.connection_id
            self.assertEqual(connection.id, created[contact.id])
            self.assertEqual(connection.name, '%s (AI Connection)' % contact.name)
            self.assertTrue(connection.active, 'an archived assistant keeps an active connection')
            self.assertTrue(self.same_key(contact), contact.name)
            self.assertEqual(connection.contact_ids, contact)
        advisor = self.advisor.connection_id
        self.assertEqual((advisor.backend_type, advisor.endpoint_url, advisor.timeout_seconds, advisor.max_retries,
                          advisor.openai_stream, advisor.document_mode, advisor.max_download_mb),
                         ('n8n', 'https://n8n.example.com/webhook/advisor/chat', 300, 1, True, 'file', 20))
        self.assertTrue(advisor.api_key_set)
        self.assertTrue(self.key_is(advisor, SECRETS['advisor']))
        self.assertEqual(advisor.readiness, 'ok')
        openai = self.contact.connection_id
        self.assertEqual((openai.backend_type, openai.model, openai.timeout_seconds, openai.max_retries,
                          openai.openai_stream, openai.log_payload, openai.download_domains, openai.max_download_mb),
                         ('openai', 'test-model', 120, 2, False, True, 'files.example.com', 5))
        self.assertTrue(self.key_is(openai, SECRETS['contact']))
        hermes = self.hermes.connection_id
        self.assertEqual((hermes.endpoint_url, hermes.document_mode, hermes.timeout_seconds, hermes.max_retries,
                          hermes.max_download_mb), ('http://hermes.ai.svc.cluster.local:8642/v1', 'link', 3600, 2, 20))
        # 18.0.2.1.0: a contact of a Hermes host gets an ordinary LiteLLM (OpenAI compatible) connection: no
        # Hermes flag, nothing to confirm; it shows blocked until it gets a model (Hermes needed none), and it
        # still answers as on 18.0.1.8.1 (direct chats do not check readiness)
        self.assertEqual(hermes.readiness, 'blocked')
        self.assertEqual(hermes.readiness_reason, 'Set the model: LiteLLM picks the deployment by its name.')
        self.assertNotIn('is_hermes', hermes._fields)
        archived = self.n8n.connection_id
        self.assertEqual((archived.document_mode, archived.api_key_set), ('link', False))
        # 18.0.2.2.0 (contract v1, F4): LiteLLM connections are safe for customers, n8n ones only once an
        # administrator ticked them
        self.assertEqual({contact.name: contact.connection_id.customer_safe for contact in self.contacts},
                         {'智居顧問': False, 'Product Advisor': True, 'Hermes Helper': True, 'Workflow Bot': False})
        # the old columns stay for a rollback, keys included
        self.env.cr.execute("SELECT count(*) FROM woow_ai_contact WHERE api_key_secret IS NOT NULL AND id IN %s",
                            (tuple(self.contacts.ids),))
        self.assertEqual(self.env.cr.fetchone()[0], 3)
        self.env.cr.execute("SELECT count(*) FROM woow_ai_contact WHERE connection_id IS NULL")
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        # call logs of before the upgrade belong to the new connection
        self.assertEqual(self.old_log.connection_id, advisor)

    def test_idempotent(self):
        first = self.migrate()
        self.assertTrue(first)
        count = self.env['woow.ai.connection'].with_context(active_test=False).search_count([])
        self.assertEqual(self.migrate(), {})
        load_post_migrate().migrate(self.env.cr, '18.0.1.8.1')  # the script itself, run again
        self.env.invalidate_all()
        self.assertEqual(self.env['woow.ai.connection'].with_context(active_test=False).search_count([]), count)
        self.assertEqual(self.advisor.connection_id.id, first[self.advisor.id])

    def test_post_migrate_script(self):
        load_post_migrate().migrate(self.env.cr, '18.0.1.8.1')
        self.env.invalidate_all()
        self.assertTrue(all(self.contacts.mapped('connection_id')))
        # nothing to do on a new install
        self.assertIsNone(load_post_migrate().migrate(self.env.cr, None))

    def test_replies_still_work(self):
        self.migrate()
        # straight from 18.0.1.8.1 to 18.0.2.2.0: the later post-migrate runs too (n8n timeouts above 90 s
        # become 90 s, the wait 18.0.1.8.1 applied)
        load_post_migrate('18.0.2.2.0').migrate(self.env.cr, '18.0.2.1.0')
        self.env.invalidate_all()
        # 智居顧問: n8n, signed with its secret; push key unchanged
        chat = self.chat(self.internal, self.advisor)
        self.post(chat, self.internal, '客廳燈光自動化？')
        job = self.jobs(chat)
        with patch(BACKEND_POST, return_value=http_response(200, [{'output': '可以，建議先…'}])) as post:
            run(job)
        self.assertEqual(job.state, 'done', job.error)
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://n8n.example.com/webhook/advisor/chat')
        headers = kwargs['headers']
        expected = hmac.new(SECRETS['advisor'].encode(), headers['X-Woow-Timestamp'].encode() + b'.' + kwargs['data'],
                            hashlib.sha256).hexdigest()
        self.assertEqual(headers['X-Woow-Signature'], 'sha256=%s' % expected)
        payload = json.loads(kwargs['data'])
        self.assertEqual(payload['contact'], {'id': self.advisor.id, 'name': '智居顧問'})
        self.assertEqual(payload['chatInput'], '客廳燈光自動化？')
        self.assertEqual(kwargs['timeout'], (10, 90))
        self.assertEqual(self.env['woow.ai.contact']._find_by_push_key(self.push_key), self.advisor)
        # openai: Bearer key, model, no stream
        chat = self.chat(self.portal, self.contact)
        self.post(chat, self.portal, 'hi')
        with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
            run(self.jobs(chat))
        self.assertEqual(self.jobs(chat).state, 'done')
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer %s' % SECRETS['contact'])
        body = json.loads(kwargs['data'])
        self.assertEqual(body['model'], 'test-model')
        self.assertNotIn('stream', body)
        self.assertEqual(kwargs['timeout'], (10, 120))

    def test_reflections_kept_and_records_renamed(self):
        cr = self.env.cr
        IMD = self.env['ir.model.data']
        field = self.env['ir.model.fields']._get('woow.ai.contact', 'name')
        # as in a database installed with 18.0.1.8.1: the old fields' reflections belong to the module
        # (a copy of an upgraded database already has them, kept: made "to clean up" again here)
        kept = IMD.browse()
        for name, model in (('field_woow_ai_contact__endpoint_url', 'ir.model.fields'),
                            ('selection__woow_ai_contact__backend_type__n8n', 'ir.model.fields.selection')):
            existing = IMD.search([('module', '=', 'woow_ai_contact'), ('name', '=', name)])
            if existing:
                existing.noupdate = False
                kept |= existing
            else:
                kept |= IMD.create({'module': 'woow_ai_contact', 'name': name, 'model': model,
                                    'res_id': field.id, 'noupdate': False})
        other = IMD.create({'module': 'woow_ai_contact', 'name': 'field_woow_ai_contact__something_else',
                            'model': 'ir.model.fields', 'res_id': field.id, 'noupdate': False})
        self.env['res.lang']._activate_lang('zh_TW')
        cron = self.env.ref('woow_ai_contact.ir_cron_run_ai_jobs')
        cron.ir_actions_server_id.with_context(lang='en_US').name = 'AI Contacts: Run AI Replies'
        cleanup = self.env.ref('woow_ai_contact.ir_cron_cleanup_ai_logs')
        cleanup.ir_actions_server_id.with_context(lang='en_US').name = 'My cleanup'  # renamed by an administrator
        category = self.env.ref('woow_ai_contact.partner_category_ai_contact')
        category.with_context(lang='en_US').name = 'AI Contact'
        self.migrate()
        cr.execute("SELECT name, noupdate FROM ir_model_data WHERE id IN %s", (tuple((kept | other).ids),))
        self.assertEqual(dict(cr.fetchall()), {
            'field_woow_ai_contact__endpoint_url': True,
            'selection__woow_ai_contact__backend_type__n8n': True,
            'field_woow_ai_contact__something_else': False,
        })
        self.assertEqual(cron.with_context(lang='en_US').name, 'AI Assistants: Run AI Replies')
        self.assertEqual(cron.with_context(lang='zh_TW').name, 'AI 助理：執行 AI 回覆')
        self.assertEqual(cleanup.with_context(lang='en_US').name, 'My cleanup')
        self.assertEqual(category.with_context(lang='en_US').name, 'AI Assistant')

    def test_database_older_than_18_0_1_2_0(self):
        # no document_mode column yet: the 18.0.1.2.0 rule (openai without a model: link), and the old
        # scripts do not fail on the missing column
        cr = self.env.cr
        cr.execute("ALTER TABLE woow_ai_contact DROP COLUMN document_mode")
        for version in ('18.0.1.2.0', '18.0.1.4.0'):
            path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'migrations', version, 'post-migrate.py')
            spec = importlib.util.spec_from_file_location('woow_ai_contact_migrate_%s' % version.replace('.', '_'), path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.migrate(cr, '18.0.1.1.0')
        self.migrate()
        self.assertEqual((self.hermes.connection_id.document_mode, self.contact.connection_id.document_mode,
                          self.advisor.connection_id.document_mode), ('link', 'file', 'file'))

    def test_missing_endpoint_and_key_columns(self):
        cr = self.env.cr
        cr.execute("ALTER TABLE woow_ai_contact DROP COLUMN api_key_secret, DROP COLUMN endpoint_url")
        created = self.migrate()
        self.assertEqual(set(created), set(self.contacts.ids) | set(created))
        self.assertFalse(self.advisor.connection_id.endpoint_url)
        self.assertFalse(self.advisor.connection_id.api_key_set)
        self.assertEqual(self.advisor.connection_id.backend_type, 'n8n')

    def test_moving_an_assistant_removes_its_old_key_copy(self):
        self.migrate()
        cr = self.env.cr

        def old_key_kept(contact):
            cr.execute("SELECT api_key_secret IS NOT NULL FROM woow_ai_contact WHERE id = %s", (contact.id,))
            return cr.fetchone()[0]

        self.assertTrue(old_key_kept(self.contact) and old_key_kept(self.hermes))
        self.contact.write({'connection_id': self.contact.connection_id.id, 'name': 'Renamed'})  # same connection
        self.assertTrue(old_key_kept(self.contact))
        self.contact.connection_id = self.hermes.connection_id
        self.assertFalse(old_key_kept(self.contact), 'it no longer belongs to its connection')
        self.assertTrue(old_key_kept(self.hermes))

    def test_nothing_to_migrate_without_old_columns(self):
        # a database installed on 18.0.2.0.0 has no old columns: the method does nothing
        with patch.object(type(self.env['woow.ai.connection']), '_legacy_contact_columns', return_value=[]):
            self.assertEqual(self.env['woow.ai.connection']._migrate_legacy_contacts(), {})
