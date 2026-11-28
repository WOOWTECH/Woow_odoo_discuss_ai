# -*- coding: utf-8 -*-
"""Contract v1.3 (docs/CONTRACT.md): the shared checks of tests/contract/harness.py, run against this
module's own code. tests/contract/ is copied byte for byte from the contract package: never edit it here.
"""

import base64
import itertools

from odoo import Command
from odoo.tests.common import new_test_user, tagged

from odoo.addons.woow_ai_contact.models.ai_contact_backend import _signature_headers
from odoo.addons.woow_ai_contact.tools.markdown import markdown_to_html

from .common import AiContactCase, add_legacy_contact_columns
from .contract.harness import ContractChecks

_people = itertools.count(1)


@tagged('post_install', '-at_install', 'woow_ai_contract')
class TestContract(ContractChecks, AiContactCase):
    contract_module = 'woow_ai_contact'
    contract_surface_type = 'discuss'
    contract_session_prefix = 'woow-ai'
    contract_models = {'connection': 'woow.ai.connection', 'assistant': 'woow.ai.contact', 'job': 'woow.ai.job'}
    contract_text_only = False
    contract_streams = True
    contract_identity_block = True
    contract_link_policy = 'any_host'
    contract_speaker_label = False  # a direct chat has one person: the text goes as typed
    contract_events = False  # the core records no conversation events
    contract_person_has_email = True

    # --- adapter ---

    def _contract_setup(self, spec, chat=True):
        """A connection and an assistant of `spec`, and (chat) an internal user's direct chat with it."""
        vals = {'name': 'Contract %s connection' % spec['backend'], 'backend_type': spec['backend'],
                'endpoint_url': spec['endpoint'], 'openai_stream': bool(spec['stream']),
                'log_payload': bool(spec['log_payload'])}
        if spec['backend'] == 'openai':
            vals['model'] = spec['model']
        if spec['key']:
            vals['api_key'] = spec['key']
        if spec['timeout'] is not None:
            vals['timeout_seconds'] = spec['timeout']
        if spec['retries'] is not None:
            vals['max_retries'] = spec['retries']
        connection = self.env['woow.ai.connection'].create(vals)
        contact = self.env['woow.ai.contact'].create({
            'name': 'Contract Assistant', 'connection_id': connection.id, 'system_prompt': spec['prompt'],
            'allowed_group_ids': [Command.set([self.env.ref('base.group_user').id])]})
        if not chat:
            return connection, contact, None, None
        user = new_test_user(self.env, 'contract_person_%s' % next(_people), groups='base.group_user',
                             name=spec['person_name'], email=spec['person_email'])
        channel, _created = contact._get_or_create_chat(user)
        return connection, contact, user, channel

    @staticmethod
    def _contract_post(channel, user, text):
        return channel.with_user(user).message_post(body=text, message_type='comment',
                                                    subtype_xmlid='mail.mt_comment')

    def contract_call(self, spec):
        _connection, contact, user, channel = self._contract_setup(spec)
        self._contract_post(channel, user, spec['text'])
        job = self.env['woow.ai.job'].search([('channel_id', '=', channel.id)], order='id desc', limit=1)
        history = channel._woow_ai_history(contact, channel._woow_ai_context_messages(contact))
        result = contact._call_backend(channel, history, job=job or None)
        log = result.get('call_log')
        return dict(result, status=log.status if log else ('error' if result['error'] else 'ok'),
                    tokens=(log.prompt_tokens, log.completion_tokens, log.total_tokens) if log else (0, 0, 0))

    def contract_turn(self, spec):
        _connection, contact, user, channel = self._contract_setup(spec)
        if spec.get('history'):
            earlier = spec['history']
            file = earlier['attachment']
            attachment = self.attachment(channel, user, name=file['name'], raw=base64.b64decode(file['base64']),
                                         mimetype=file['mimetype'])
            channel.with_user(user).message_post(body=earlier['user_text'], message_type='comment',
                                                 subtype_xmlid='mail.mt_comment', attachment_ids=attachment.ids)
            contact._post_text(channel, earlier['assistant_text'])
        self._contract_post(channel, user, spec['text'])
        self._contract_run_jobs(channel)
        if spec.get('twice'):
            # check 15: the person asks again in the same conversation, and that job runs once too
            self._contract_post(channel, user, spec['text'])
            self._contract_run_jobs(channel)
        jobs = self.env['woow.ai.job'].search([('channel_id', '=', channel.id)], order='id')
        logs = self.env['woow.ai.call.log'].search([('channel_id', '=', channel.id)])
        texts = [name for name, field in logs._fields.items() if field.type in ('char', 'text', 'html')]
        messages = self.env['mail.message'].search([('model', '=', 'discuss.channel'), ('res_id', '=', channel.id)])
        return {
            'call_logs': ['\n'.join(str(log[name]) for name in texts if log[name]) for log in logs],
            'job_errors': [job.error for job in jobs if job.error],
            'messages': [str(message.body) for message in messages] + [message.subject for message in messages
                                                                        if message.subject],
        }

    def _contract_run_jobs(self, channel):
        """Run the conversation's pending reply jobs once, oldest first (an older one is superseded by a newer one,
        so one backend call per turn), in the test transaction."""
        for job in self.env['woow.ai.job'].search([('channel_id', '=', channel.id), ('state', '=', 'pending')],
                                                  order='id'):
            job._run_job(commit=False)
        self.env.invalidate_all()

    def contract_sign(self, secret, body, timestamp):
        return _signature_headers(secret, body, timestamp)

    def contract_session_id(self, db_uuid, channel_id):
        self.env['ir.config_parameter'].sudo().set_param('database.uuid', db_uuid)
        return self.env['woow.ai.contact']._session_id(self.env['discuss.channel'].browse(channel_id))

    def contract_test_connection(self, spec):
        connection, contact, _user, _channel = self._contract_setup(spec, chat=False)
        if spec['from_assistant']:
            return contact.action_test_connection()
        return connection.action_test_connection()

    def contract_render(self, text, link_hosts):
        return markdown_to_html(text, link_hosts=link_hosts)

    def contract_identity_text(self, name):
        return self.env['woow.ai.contact']._identity_system_text({
            'user_id': self.internal.id, 'partner_id': self.internal.partner_id.id, 'name': name,
            'email': 'contract.customer@example.com', 'lang': 'en_US', 'tz': 'Asia/Taipei', 'is_portal': False,
            'company_id': self.env.company.id})

    def contract_neutralize_seed(self):
        Connection = self.env['woow.ai.connection']
        litellm = Connection.create({'name': 'Neutralize LiteLLM', 'backend_type': 'openai',
                                     'endpoint_url': 'https://llm.example.com/v1', 'api_key': 'neutralize-key',
                                     'model': 'neutralize-model'})
        n8n = Connection.create({'name': 'Neutralize n8n', 'backend_type': 'n8n',
                                 'endpoint_url': 'https://n8n.example.com/webhook/neutralize',
                                 'api_key': 'neutralize-secret'})
        n8n.customer_safe = True
        self._neutralize_contact = self.env['woow.ai.contact'].create({
            'name': 'Neutralize Assistant', 'connection_id': litellm.id})
        self._neutralize_contact.action_generate_push_key()
        # the 18.0.1.8.1 backend columns an upgraded database keeps on the assistants
        add_legacy_contact_columns(self.env.cr)
        self.env.flush_all()
        self.env.cr.execute("""UPDATE woow_ai_contact SET api_key_secret = 'legacy-key',
                                      endpoint_url = 'https://legacy.example.com/v1' WHERE id = %s""",
                            (self._neutralize_contact.id,))

    def contract_neutralize_extra(self):
        return [
            ('legacy key and URL of the assistants cleared',
             'SELECT count(*) FROM woow_ai_contact WHERE api_key_secret IS NOT NULL OR endpoint_url IS NOT NULL'),
            ('the direct-chats switch is kept',
             'SELECT count(*) FROM woow_ai_contact WHERE id = %d AND NOT discuss_direct_chat'
             % self._neutralize_contact.id),
        ]

    def contract_gate_start(self):
        spec = self.contract_spec(backend='openai')
        connection, contact, user, channel = self._contract_setup(spec)
        self.env['mail.message'].flush_model()
        self.env.cr.execute("SELECT COALESCE(max(id), 0) FROM mail_message")
        return {'connection': connection, 'contact': contact, 'user': user, 'channel': channel,
                'model': spec['model'], 'baseline': self.env.cr.fetchone()[0]}

    def contract_gate_block(self, handle, blocked):
        # a LiteLLM connection without a model is not ready (readiness "blocked")
        handle['connection'].model = False if blocked else handle['model']

    def contract_gate_post(self, handle, text):
        self._contract_post(handle['channel'], handle['user'], text)

    def contract_gate_run(self, handle):
        jobs = self.env['woow.ai.job'].search([('channel_id', '=', handle['channel'].id), ('state', '=', 'pending')])
        for job in jobs:
            job._run_job(commit=False)
        self.env.invalidate_all()

    def contract_post_with_context(self, spec, context):
        _connection, _contact, user, channel = self._contract_setup(spec)
        channel.with_user(user).sudo().with_context(**context).message_post(
            body=spec['text'], author_id=user.partner_id.id, message_type='comment',
            subtype_xmlid='mail.mt_comment')
        return self.env['woow.ai.job'].search([('channel_id', '=', channel.id)])

    def contract_gate_state(self, handle):
        channel = handle['channel']
        notices = self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('res_id', '=', channel.id), ('id', '>', handle['baseline']),
            ('author_id', '=', handle['contact'].partner_id.id)], order='id')
        return {'jobs': self.env['woow.ai.job'].search_count([('channel_id', '=', channel.id)]),
                'notices': notices.mapped('message_type')}

    # --- the fifteen checks (Odoo collects only the test methods a class defines itself) ---

    def test_contract_01_answers(self):
        self.contract_check_01_answers()

    def test_contract_02_requests(self):
        self.contract_check_02_requests()

    def test_contract_03_vectors(self):
        self.contract_check_03_vectors()

    def test_contract_04_render(self):
        self.contract_check_04_render()

    def test_contract_05_glossary(self):
        self.contract_check_05_glossary()

    def test_contract_06_neutralize(self):
        self.contract_check_06_neutralize()

    def test_contract_07_sums(self):
        self.contract_check_07_sums()

    def test_contract_08_secrets(self):
        self.contract_check_08_secrets()

    def test_contract_09_customer_safe(self):
        self.contract_check_09_customer_safe()

    def test_contract_10_retries(self):
        self.contract_check_10_retries()

    def test_contract_11_gate(self):
        self.contract_check_11_gate()

    def test_contract_12_identity_block(self):
        self.contract_check_12_identity_block()

    def test_contract_13_connections(self):
        self.contract_check_13_connections()

    def test_contract_14_job_rows(self):
        self.contract_check_14_job_rows()

    def test_contract_15_file_fallback(self):
        self.contract_check_15_file_fallback()
