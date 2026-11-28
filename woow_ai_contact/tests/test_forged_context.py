# -*- coding: utf-8 -*-
"""Rows the module creates with sudo get explicit values only (18.0.2.2.0). Odoo's /mail/message/post
applies the client's ``context`` to the request, and ``create`` fills every field it is not given from
``default_<field>`` context keys, so a person posting in a chat could forge the reply job (a running
job with a future start pins the conversation; a used-up run count makes every message fail without a
call). The job, the call log, reply files and the AI chat itself drop those keys.

Odoo 18's sudo() drops ``default_*`` keys when it switches into superuser mode
(api.Environment.__call__), so a post from the poster's own environment is safe even without this
module's cleaning; a caller already in superuser mode keeps them. The tests cover both."""

import base64
import json

from odoo import SUPERUSER_ID
from odoo.tests.common import HttpCase, new_test_user, tagged

from .common import TINY_PNG, AiContactCase

FORGED = {
    'default_state': 'running',
    'default_run_count': 3,
    'default_started_at': '2099-01-01 00:00:00',
    'default_error': 'forged',
    'default_kind': 'handoff',
    'default_context_message_id': 1,
}


@tagged('woow_ai_contact')
class TestForgedContext(AiContactCase):

    def assert_clean_job(self, job):
        self.assertEqual(len(job), 1)
        self.assertEqual((job.state, job.run_count, job.started_at, job.error, job.kind),
                         ('pending', 0, False, False, 'reply'))
        self.assertFalse(job.context_message_id)
        self.assertTrue(job.run_after)

    def test_post_with_forged_defaults(self):
        chat = self.chat(self.portal)
        chat.with_user(self.portal).with_context(**FORGED).message_post(
            body='請問營業時間？', message_type='comment', subtype_xmlid='mail.mt_comment')
        self.assert_clean_job(self.jobs(chat))

    def test_post_in_superuser_mode_with_forged_defaults(self):
        # the keys survive Odoo's own sudo(): only the module's cleaning drops them
        chat = self.chat(self.portal)
        chat.with_user(self.portal).sudo().with_context(**FORGED).message_post(
            body='請問營業時間？', author_id=self.portal.partner_id.id, message_type='comment',
            subtype_xmlid='mail.mt_comment')
        self.assert_clean_job(self.jobs(chat))

    def test_ir_default_rows_fill_no_job_field(self):
        # contract v1.3 (3.5): create() also fills a field it is not given from ir.default rows, a global one or
        # the poster's own (an internal user may set defaults for themselves); cleaning the context does not
        # stop that, so the job is created with every field given
        chat = self.chat(self.internal)
        earlier = self.post(chat, self.internal, 'earlier')
        self.jobs(chat).unlink()
        forged = dict({key[len('default_'):]: value for key, value in FORGED.items()},
                      finished_at='2099-01-01 00:00:00', link_only_attachments='1,2,3', reply_message_id=earlier.id,
                      run_after='2099-01-01 00:00:00')
        Default = self.env['ir.default'].sudo()
        for field, value in forged.items():
            Default.set('woow.ai.job', field, value)
            Default.set('woow.ai.job', field, value, user_id=self.internal.id)
        self.assertEqual(self.env['woow.ai.job'].with_user(self.internal).sudo().default_get(['state'])['state'],
                         'running',
                         'the rows are in force')
        self.post(chat, self.internal, '請問營業時間？')
        job = self.jobs(chat)
        self.assert_clean_job(job)
        self.assertEqual((job.finished_at, job.link_only_attachments, job.reply_message_id),
                         (False, False, self.env['mail.message']))
        self.assertLess(job.run_after.year, 2099)
        # and through a superuser environment with the forged context as well
        self.jobs(chat).unlink()
        chat.with_user(self.internal).sudo().with_context(**FORGED).message_post(
            body='再問一次', author_id=self.internal.partner_id.id, message_type='comment',
            subtype_xmlid='mail.mt_comment')
        self.assert_clean_job(self.jobs(chat))

    def test_every_job_field_is_given(self):
        # a field added to the job later must be given by _create_for_message too (ir.default would fill it)
        chat = self.chat(self.internal)
        message = self.post(chat, self.internal, 'hi')
        Job = self.env['woow.ai.job']
        values = Job._new_job_values(chat, self.contact, message)
        automatic = {'id', 'create_uid', 'create_date', 'write_uid', 'write_date'}
        stored = {name for name, field in Job._fields.items() if field.store and name not in automatic}
        self.assertEqual(set(values), stored)

    def test_chat_created_with_forged_defaults(self):
        # a normal user over channel_get: the sudo() after with_user() already drops the keys in Odoo 18, so
        # this one documents the behaviour; the next test fails without the module's clean_context
        user = new_test_user(self.env, 'forged_chat_user', groups='base.group_user', name='Forged Chat User')
        Channel = self.env['discuss.channel'].with_user(user).with_context(default_description='forged')
        chat = Channel.channel_get([self.contact.partner_id.id])
        self.assertEqual(chat.channel_type, 'chat')
        self.assertTrue(self.contact._find_chat(user.partner_id), 'created now')
        self.assertFalse(chat.sudo().description)

    def test_chat_created_for_the_superuser_with_forged_defaults(self):
        # with_user(superuser) is already in superuser mode (api.Environment), so the sudo() after it keeps the
        # keys: only the clean_context in _get_or_create_chat drops them
        root = self.env['res.users'].browse(SUPERUSER_ID)
        self.assertFalse(self.contact._find_chat(root.partner_id))
        chat, created = self.contact.with_context(default_description='forged')._get_or_create_chat(root)
        self.assertTrue(created)
        self.assertEqual(chat.channel_type, 'chat')
        self.assertFalse(chat.description)

    def test_call_log_and_reply_files_with_forged_defaults(self):
        chat = self.chat(self.internal)
        contact = self.contact.with_context(default_request_payload='forged', default_response_payload='forged',
                                            default_public=True, default_description='forged')
        log = contact._create_call_log(chat, self.Job, {'status': 'error', 'http_status': None, 'error': 'HTTP 500',
                                                        'request': None, 'response': None, 'usage': None}, 5)
        self.assertEqual((log.status, log.error, log.request_payload, log.response_payload),
                         ('error', 'HTTP 500', False, False))
        message = contact._post_prepared(chat, {'html': 'files', 'files': [
            {'name': 'a.png', 'raw': TINY_PNG, 'mimetype': 'image/png'}]})
        attachment = message.attachment_ids
        self.assertEqual((attachment.res_model, attachment.res_id, attachment.public, attachment.description),
                         ('discuss.channel', chat.id, False, False))
        self.assertEqual(base64.b64decode(attachment.datas), TINY_PNG)


@tagged('post_install', '-at_install', 'woow_ai_contact')
class TestForgedContextRoute(HttpCase):
    """The same through the real route: /mail/message/post with a forged ``context``."""

    def test_message_post_route(self):
        user = new_test_user(self.env, 'forged_poster', groups='base.group_portal', name='Forged Poster',
                             email='forged@example.com')
        connection = self.env['woow.ai.connection'].create({
            'name': 'Forged', 'backend_type': 'openai', 'endpoint_url': 'https://llm.example.com/v1',
            'api_key': 'forged-test-key', 'model': 'test-model'})
        contact = self.env['woow.ai.contact'].create({
            'name': 'Forged Advisor', 'connection_id': connection.id,
            'allowed_group_ids': [(6, 0, [self.env.ref('base.group_portal').id])]})
        chat, _created = contact._get_or_create_chat(user)
        self.authenticate('forged_poster', 'forged_poster')
        self.make_jsonrpc_request('/mail/message/post', {
            'thread_model': 'discuss.channel', 'thread_id': chat.id,
            'post_data': {'body': '請問營業時間？', 'message_type': 'comment', 'subtype_xmlid': 'mail.mt_comment'},
            'context': FORGED,
        })
        job = self.env['woow.ai.job'].search([('channel_id', '=', chat.id)])
        self.assertEqual(len(job), 1, json.dumps(job.read(['state', 'run_count']), default=str))
        self.assertEqual((job.state, job.run_count, job.started_at, job.error, job.kind),
                         ('pending', 0, False, False, 'reply'))
