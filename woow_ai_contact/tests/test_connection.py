# -*- coding: utf-8 -*-
"""AI connections (18.0.2.0.0): where the brain is, separate from the AI assistant."""
import json
from unittest.mock import patch

from odoo.addons.base.controllers.rpc import dumps as xmlrpc_dumps
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.modules import neutralize
from odoo.tests import Form
from odoo.tests.common import new_test_user, tagged
from odoo.tools import mute_logger

from .common import (BACKEND_GET, BACKEND_POST, TEST_KEY, AiContactCase, add_legacy_contact_columns,
                     http_response, make_contact, openai_ok)


def run(job):
    job._run_job(commit=False)
    return job


@tagged('woow_ai_contact')
class TestAiConnection(AiContactCase):

    def key_of(self, connection):
        self.env.cr.execute("SELECT api_key_secret FROM woow_ai_connection WHERE id = %s", (connection.id,))
        return self.env.cr.fetchone()[0]

    # --- key and endpoint ---

    def test_api_key_write_only(self):
        connection = self.connection
        self.assertEqual(connection._get_api_key(), TEST_KEY)
        data = connection.read(['api_key', 'api_key_set'])[0]
        self.assertFalse(data['api_key'])
        self.assertTrue(data['api_key_set'])
        self.assertNotIn('api_key_secret', self.env['woow.ai.connection']._fields)
        # web_save read-back does not echo the key
        result = connection.web_save({'api_key': 'new-key'}, {'api_key': {}, 'api_key_set': {}})
        self.assertFalse(result[0]['api_key'])
        self.assertEqual(connection._get_api_key(), 'new-key')
        # empty keeps the key
        connection.write({'api_key': ''})
        self.assertEqual(connection._get_api_key(), 'new-key')
        self.assertIs(connection.action_clear_api_key(), True)
        self.assertFalse(connection._get_api_key())
        self.assertFalse(connection.api_key_set)
        # never in an export either
        export = connection.export_data(['api_key'])['datas']
        self.assertFalse(export[0][0])
        # the assistant has no key field any more
        self.assertNotIn('api_key', self.env['woow.ai.contact']._fields)
        self.assertNotIn('endpoint_url', self.env['woow.ai.contact']._fields)

    def test_api_key_removed_when_the_server_changes(self):
        connection = self.connection
        # same server, other path: kept
        connection.endpoint_url = 'https://llm.example.com/v2'
        self.assertEqual(connection._get_api_key(), TEST_KEY)
        connection.endpoint_url = 'HTTPS://LLM.example.com:443/v1'
        self.assertEqual(connection._get_api_key(), TEST_KEY)
        # other host without a new key: removed before anything is sent there
        connection.endpoint_url = 'https://openrouter.example.org/api/v1'
        self.assertFalse(connection.api_key_set)
        self.assertEqual(connection._get_api_key(), '')
        with patch(BACKEND_GET) as get:
            result = connection.action_test_connection()
        get.assert_not_called()
        self.assertEqual(result['params']['type'], 'danger')
        # other host with a new key in the same write: the new key is kept
        connection.write({'endpoint_url': 'https://llm2.example.com/v1', 'api_key': 'second-placeholder'})
        self.assertEqual(connection._get_api_key(), 'second-placeholder')
        # other port / scheme counts as another server
        connection.endpoint_url = 'https://llm2.example.com:8443/v1'
        self.assertFalse(connection.api_key_set)
        # a key set while the URL was empty survives filling the URL in (migration)
        connection.write({'endpoint_url': False, 'api_key': 'third-placeholder'})
        connection.endpoint_url = 'https://llm.example.com/v1'
        self.assertEqual(connection._get_api_key(), 'third-placeholder')
        # n8n signing secret -> openai: never becomes a Bearer token
        self.n8n_connection.backend_type = 'openai'
        self.assertFalse(self.n8n_connection.api_key_set)
        self.n8n_connection.write({'backend_type': 'n8n', 'api_key': 'n8n-placeholder'})
        self.n8n_connection.write({'name': 'Renamed', 'backend_type': 'n8n'})  # unchanged type: kept
        self.assertEqual(self.n8n_connection._get_api_key(), 'n8n-placeholder')

    def test_endpoint_and_limits(self):
        with self.assertRaises(ValidationError):
            self.connection.endpoint_url = 'http://llm.example.com/v1'
        self.connection.endpoint_url = 'http://litellm.ai.svc.cluster.local:4000/v1'
        for field, value in (('timeout_seconds', 4), ('timeout_seconds', 3601), ('max_retries', 3),
                             ('max_retries', -1), ('max_download_mb', 0), ('max_download_mb', 101)):
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                self.connection.write({field: value})
        connection = self.env['woow.ai.connection'].create({'name': 'Defaults'})
        self.assertEqual((connection.backend_type, connection.timeout_seconds, connection.max_retries,
                          connection.openai_stream, connection.document_mode, connection.max_download_mb,
                          connection.log_payload), ('openai', 300, 1, True, 'file', 20, False))

    def test_copy_has_no_key(self):
        copy = self.connection.copy()
        self.assertEqual(copy.name, '%s (copy)' % self.connection.name)
        self.assertEqual(copy.endpoint_url, self.connection.endpoint_url)
        self.assertFalse(copy.api_key_set)
        self.assertIsNone(self.key_of(copy))

    def test_one_connection_for_several_assistants(self):
        second = make_contact(self.env, self.connection, name='Second Advisor')
        self.assertEqual(self.connection.contact_ids, self.contact | second)
        self.assertEqual(self.connection.contact_count, 2)
        for contact in (self.contact, second):
            chat = self.chat(self.internal, contact)
            self.post(chat, self.internal, 'hi')
            with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
                run(self.jobs(chat)[-1])
            self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer %s' % TEST_KEY)
            self.assertEqual(post.call_args.args[0], 'https://llm.example.com/v1/chat/completions')
        # a connection in use cannot be deleted
        with mute_logger('odoo.sql_db'), self.assertRaises(Exception), self.env.cr.savepoint():
            self.connection.unlink()

    # --- capabilities and readiness ---

    def test_customer_safe(self):
        # 18.0.2.2.0 (contract v1, F4): LiteLLM is always safe for customers; n8n only once an administrator
        # ticked it, cleared when the workflow URL or the backend type changes. The 18.0.2.0.0 capability
        # boxes decide nothing any more (kept one version, hidden, for a rollback)
        Connection = self.env['woow.ai.connection']
        connection = Connection.create({'name': 'Plain LiteLLM'})
        self.assertTrue(connection.customer_safe)
        self.assertTrue(connection.has_data_tools)
        with self.assertRaises(ValidationError):
            connection.customer_safe = False
        n8n = Connection.create({'name': 'Flow', 'backend_type': 'n8n',
                                 'endpoint_url': 'https://n8n.example.com/webhook/a'})
        self.assertFalse(n8n.customer_safe)
        n8n.write({'has_data_tools': False, 'has_memory': False})
        self.assertFalse(n8n.customer_safe, 'the old boxes decide nothing')
        n8n.customer_safe = True
        n8n.write({'endpoint_url': 'https://n8n.example.com/webhook/a  '})  # same URL
        self.assertTrue(n8n.customer_safe)
        n8n.endpoint_url = 'https://n8n.example.com/webhook/b'  # another workflow, same host
        self.assertFalse(n8n.customer_safe)
        n8n.write({'endpoint_url': 'https://n8n2.example.com/webhook/a', 'customer_safe': True})
        self.assertTrue(n8n.customer_safe, 'ticked in the same save as the new URL: kept')
        n8n.endpoint_url = False
        self.assertFalse(n8n.customer_safe)
        n8n.write({'backend_type': 'openai'})
        self.assertTrue(n8n.customer_safe)
        mine = [('id', 'in', (connection | n8n | self.connection | self.n8n_connection).ids)]
        # (the shared n8n fixture is ticked: it answers portal users too, owner answer N3)
        self.assertEqual(Connection.search(mine + [('customer_safe', '=', True)]),
                         connection | n8n | self.connection | self.n8n_connection)

    def test_two_backends_no_hermes(self):
        # 18.0.2.1.0: n8n and LiteLLM only; the stored key of LiteLLM stays 'openai'
        Connection = self.env['woow.ai.connection']
        self.assertEqual(Connection._fields['backend_type'].selection,
                         [('openai', 'LiteLLM (OpenAI compatible)'), ('n8n', 'n8n webhook')])
        for name in ('is_hermes', 'hermes_locked_confirmed'):
            self.assertNotIn(name, Connection._fields)
        # (their columns and field records: TestUpgradeHermes, after the end of -u)
        # a host named like Hermes is an ordinary connection: ready with its URL, key and model, nothing to confirm
        named = Connection.create({'name': 'Named', 'endpoint_url': 'https://hermes.example.com/v1',
                                   'api_key': TEST_KEY, 'model': 'test-model'})
        self.assertEqual(named.readiness, 'ok')
        self.assertEqual(Connection.search([('id', '=', named.id), ('readiness', '=', 'ok')]), named)
        view = self.env.ref('woow_ai_contact.view_woow_ai_connection_form')
        self.assertNotIn('hermes', view.arch_db.lower())

    def test_readiness(self):
        Connection = self.env['woow.ai.connection']
        self.assertEqual(self.connection.readiness, 'ok')
        self.assertEqual(self.n8n_connection.readiness, 'ok')
        cases = {
            'no URL': (Connection.create({'name': 'a', 'api_key': TEST_KEY, 'model': 'm'}), 'Set the endpoint URL.'),
            'no key': (Connection.create({'name': 'b', 'endpoint_url': 'https://llm.example.com/v1', 'model': 'm'}),
                       'Set the API key'),
            'no model': (Connection.create({'name': 'c', 'endpoint_url': 'https://llm.example.com/v1',
                                            'api_key': TEST_KEY}), 'Set the model'),
        }
        for label, (connection, reason) in cases.items():
            with self.subTest(label):
                self.assertEqual(connection.readiness, 'blocked')
                self.assertIn(reason, connection.readiness_reason)
        # n8n needs no key
        n8n = Connection.create({'name': 'd', 'backend_type': 'n8n', 'endpoint_url': 'https://n8n.example.com/w'})
        self.assertEqual(n8n.readiness, 'ok')
        # a key given later makes it ready; removing it blocks again
        cases['no key'][0].api_key = TEST_KEY
        self.assertEqual(cases['no key'][0].readiness, 'ok')
        cases['no key'][0].action_clear_api_key()
        self.assertEqual(cases['no key'][0].readiness, 'blocked')
        # LiteLLM picks the deployment by the model name: a blank one blocks too
        cases['no model'][0].model = ' '
        self.assertEqual(cases['no model'][0].readiness, 'blocked')
        self.connection.active = False
        self.assertEqual(self.connection.readiness, 'blocked')
        self.assertIn('archived', self.connection.readiness_reason)
        self.connection.active = True
        # searchable (a surface may restrict its choice to ready connections)
        mine = [('id', 'in', (self.connection | self.n8n_connection | n8n).ids
                 + [connection.id for connection, _reason in cases.values()])]
        ready = Connection.search(mine + [('readiness', '=', 'ok')])
        self.assertEqual(ready, self.connection | self.n8n_connection | n8n)
        blocked = Connection.search(mine + [('readiness', '!=', 'ok')])
        self.assertEqual(blocked, cases['no URL'][0] | cases['no key'][0] | cases['no model'][0])
        self.assertEqual(Connection.search(mine + [('readiness', '=', 'blocked')]), blocked)
        with self.assertRaises(UserError):
            Connection.search([('readiness', 'in', ['ok'])])
        # the form shows it while editing, typed key and model included
        with Form(Connection) as form:
            form.name = 'typed'
            form.endpoint_url = 'https://llm.example.com/v1'
            self.assertEqual(form.readiness, 'blocked')
            form.api_key = 'typed-placeholder'
            self.assertEqual(form.readiness, 'blocked')
            form.model = 'typed-model'
            self.assertEqual(form.readiness, 'ok')

    def test_litellm_without_model(self):
        # not ready, and Test Connection does not pass: LiteLLM picks the deployment by the model name
        connection = self.connection
        connection.model = False
        self.assertEqual(connection.readiness, 'blocked')
        self.assertIn('Set the model', connection.readiness_reason)
        self.assertNotIn(connection, self.env['woow.ai.connection'].search([('readiness', '=', 'ok')]))
        with patch(BACKEND_GET, return_value=http_response(200, {'data': []})) as get:
            params = connection.action_test_connection()['params']
            assistant_params = self.contact.action_test_connection()['params']
        get.assert_not_called()
        self.assertEqual((params['type'], assistant_params['type']), ('danger', 'danger'))
        self.assertIn('model', params['message'])
        connection.model = 'test-model'
        self.assertEqual(connection.readiness, 'ok')
        with patch(BACKEND_GET, return_value=http_response(200, {'data': []})) as get:
            params = connection.action_test_connection()['params']
        get.assert_called_once()
        self.assertEqual(params['type'], 'success')
        # n8n has no model
        self.assertFalse(self.n8n_connection.model)
        self.assertEqual(self.n8n_connection.readiness, 'ok')

    # --- access ---

    def test_only_administrators_read_connections(self):
        for user in (self.internal, self.portal):
            Connection = self.env['woow.ai.connection'].with_user(user)
            with self.assertRaises(AccessError):
                Connection.search([])
            with self.assertRaises(AccessError):
                self.connection.with_user(user).read(['name'])
            with self.assertRaises(AccessError):
                Connection.create({'name': 'x'})
            with self.assertRaises(AccessError):
                self.connection.with_user(user).write({'name': 'x'})
            with self.assertRaises(AccessError):
                self.contact.with_user(user).read(['connection_id'])
            with self.assertRaises(AccessError):
                self.connection.with_user(user).action_test_connection()
        admin = new_test_user(self.env, 'ai_conn_admin', groups='base.group_user,base.group_system')
        self.assertEqual(self.env['woow.ai.connection'].with_user(admin).search([('id', '=', self.connection.id)]),
                         self.connection)
        self.assertEqual(self.contact.with_user(admin).connection_id, self.connection)
        # nobody else has an access right on the model
        rights = self.env['ir.model.access'].search([('model_id.model', '=', 'woow.ai.connection')])
        self.assertEqual(rights.group_id, self.env.ref('base.group_system'))

    def test_assistant_still_works_for_allowed_users(self):
        # the user never reads the connection: the reply job reads it with sudo
        chat = self.chat(self.internal)
        self.post(chat, self.internal, '請問營業時間？')
        job = self.jobs(chat)
        self.assertEqual(len(job), 1)
        with patch(BACKEND_POST, return_value=openai_ok('九點到六點')) as post:
            run(job)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer %s' % TEST_KEY)
        self.assertIn('九點到六點', chat.with_user(self.internal).message_ids[0].body)

    def test_archived_connection_answers_nothing(self):
        # 18.0.2.2.0 (contract v1): a connection that is not ready gets no job and no backend call; the
        # person gets one notice per blocked period, a notification the history never reads
        self.connection.active = False
        chat = self.chat(self.internal)
        with patch(BACKEND_POST) as post:
            self.post(chat, self.internal, 'hi')
            self.post(chat, self.internal, 'hi again')
        post.assert_not_called()
        self.assertFalse(self.jobs(chat))
        notices = self.bot_messages(chat)
        self.assertEqual(notices.mapped('message_type'), ['notification'])
        self.assertIn('cannot answer right now', notices.body)

    # --- test connection ---

    def test_test_connection_from_the_connection(self):
        with patch(BACKEND_POST, return_value=http_response(200, {'skip': True})) as post:
            params = self.n8n_connection.action_test_connection()['params']
        self.assertEqual(params['type'], 'success')
        self.assertEqual(json.loads(post.call_args.kwargs['data']), {
            'event': 'ping', 'connection': {'id': self.n8n_connection.id, 'name': 'Workflow Bot connection'},
            'action': 'loadPreviousSession', 'sessionId': 'woow-ai-ping-connection-%s' % self.n8n_connection.id,
        })
        with patch(BACKEND_GET, return_value=http_response(200, {'data': []})) as get, patch(BACKEND_POST) as post:
            params = self.connection.action_test_connection()['params']
        post.assert_not_called()
        self.assertEqual(get.call_args.args[0], 'https://llm.example.com/v1/models')
        self.assertEqual(params['type'], 'success')

    def test_public_actions_xmlrpc_marshallable(self):
        Connection = type(self.env['woow.ai.connection'])
        names = sorted(name for name in dir(Connection)
                       if name.startswith('action_') and callable(getattr(Connection, name))
                       and getattr(Connection, name).__module__.startswith('odoo.addons.woow_ai_contact.'))
        self.assertTrue({'action_clear_api_key', 'action_test_connection', 'action_view_contacts',
                         'action_view_call_logs'} <= set(names), names)
        for name in names:
            connection = self.connection.copy({'api_key': TEST_KEY})
            with self.subTest(action=name), \
                    patch(BACKEND_GET, return_value=http_response(200)), \
                    patch(BACKEND_POST, return_value=http_response(200)):
                result = getattr(connection, name)()
                self.assertIsNotNone(result)
                xmlrpc_dumps((result,))

    # --- the rollback copy of the key (upgraded databases) ---

    def test_key_change_removes_the_rollback_copy(self):
        add_legacy_contact_columns(self.env.cr)
        self.env.cr.execute("UPDATE woow_ai_contact SET api_key_secret = 'old-placeholder' WHERE id IN %s",
                            (tuple((self.contact | self.n8n).ids),))
        self.connection.api_key = 'rotated-placeholder'
        self.env.cr.execute("SELECT id, api_key_secret IS NULL FROM woow_ai_contact WHERE id IN %s",
                            (tuple((self.contact | self.n8n).ids),))
        self.assertEqual(dict(self.env.cr.fetchall()), {self.contact.id: True, self.n8n.id: False})
        self.n8n_connection.action_clear_api_key()
        self.env.cr.execute("SELECT api_key_secret IS NULL FROM woow_ai_contact WHERE id = %s", (self.n8n.id,))
        self.assertTrue(self.env.cr.fetchone()[0])

    # --- neutralize ---

    def test_neutralize(self):
        add_legacy_contact_columns(self.env.cr)
        self.env.cr.execute("UPDATE woow_ai_contact SET api_key_secret = 'old-placeholder', "
                            "endpoint_url = 'https://old.example.com/v1'")
        self.env.flush_all()
        queries = list(neutralize.get_neutralization_queries(['woow_ai_contact']))
        self.assertEqual(len(queries), 1)
        for query in queries:
            self.env.cr.execute(query)
        self.env.invalidate_all()
        Connection = self.env['woow.ai.connection'].with_context(active_test=False)
        for connection in Connection.search([]):
            self.assertFalse(connection.active)
            self.assertFalse(connection.endpoint_url)
            self.assertFalse(connection.api_key_set)
            self.assertEqual(connection.readiness, 'blocked')
        self.env.cr.execute("SELECT count(*) FROM woow_ai_contact WHERE api_key_secret IS NOT NULL "
                            "OR endpoint_url IS NOT NULL")
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        for connection in Connection.search([]):
            self.assertEqual(connection.customer_safe, connection.backend_type == 'openai')
        # a neutralized copy never calls a backend: no job (no connection is ready), one notice
        chat = self.chat(self.internal)
        with patch(BACKEND_POST) as post, patch(BACKEND_GET) as get:
            self.post(chat, self.internal, 'hi')
        post.assert_not_called()
        get.assert_not_called()
        self.assertFalse(self.jobs(chat))
        self.assertTrue(chat.woow_ai_inactive_notice_sent)

    def test_neutralize_before_the_connections_exist(self):
        # odoo neutralize runs every installed module's file in one cursor and stops at the first error:
        # a database still on 18.0.1.x (no woow_ai_connection table yet, e.g. a production copy
        # neutralized with a newer image before -u) must pass
        self.env.flush_all()
        queries = list(neutralize.get_neutralization_queries(['woow_ai_contact']))
        self.env.cr.execute('SAVEPOINT woow_ai_neutralize_18_0_1')
        try:
            self.env.cr.execute('ALTER TABLE woow_ai_connection RENAME TO woow_ai_connection_hidden')
            self.env.cr.execute("SELECT to_regclass('woow_ai_connection')")
            self.assertIsNone(self.env.cr.fetchone()[0])
            for query in queries:
                self.env.cr.execute(query)  # no "relation does not exist"
        finally:
            self.env.cr.execute('ROLLBACK TO SAVEPOINT woow_ai_neutralize_18_0_1')
            self.env.invalidate_all()
        self.assertTrue(self.connection.exists())

    def test_neutralize_without_legacy_columns(self):
        # a database installed on 18.0.2.0.0 has no 18.0.1.8.1 columns: the queries still run
        self.env.cr.execute("""SELECT 1 FROM information_schema.columns
                                WHERE table_name = 'woow_ai_contact' AND column_name = 'api_key_secret'""")
        if self.env.cr.fetchone():
            self.skipTest('upgraded database: the legacy columns exist')
        for query in neutralize.get_neutralization_queries(['woow_ai_contact']):
            self.env.cr.execute(query)
        self.assertFalse(self.env['woow.ai.connection'].search([]))
