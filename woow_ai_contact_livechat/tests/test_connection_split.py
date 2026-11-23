# -*- coding: utf-8 -*-
"""woow_ai_contact 18.0.2.0.0 seen from Live Chat: the surface sent to the
backend, the usage scope, the requester, and the upgrade of an AI assistant a
Live Chat channel is bound to (its AI connection is created, the channel keeps
its assistant and is answered with the same key)."""
from unittest.mock import patch

from odoo.tests.common import tagged

from odoo.addons.woow_ai_contact.tests.common import add_legacy_contact_columns

from .common import BACKEND_POST, LivechatCase, http_response, make_contact, openai_ok

LEGACY_KEY = 'sk-livechat-placeholder'  # placeholder, not a real key


@tagged('woow_ai_contact_livechat', 'post_install', '-at_install')
class TestLivechatSurface(LivechatCase):

    def test_surface_and_usage(self):
        guest = self.new_guest()
        session = self.new_session(guest=guest)
        self.assertEqual(session._woow_ai_surface_info(),
                         {'type': 'livechat', 'model': 'im_livechat.channel', 'res_id': self.livechat.id})
        self.assertEqual(session._woow_ai_usage_scope(), ('im_livechat.channel', self.livechat.id))
        self.post_guest(session, guest, '請問營業時間？')
        usage = {'prompt_tokens': 50, 'completion_tokens': 5}
        with patch(BACKEND_POST, return_value=openai_ok('九點到六點', usage=usage)) as post:
            self.run_job(self.jobs(session))
        metadata = self.request_body(post)['metadata']
        self.assertEqual((metadata['surface_type'], metadata['surface_model'], metadata['surface_res_id']),
                         ('livechat', 'im_livechat.channel', str(self.livechat.id)))
        self.assertTrue(all(isinstance(value, str) for value in metadata.values()))
        row = self.env['woow.ai.usage.month'].search([('contact_id', '=', self.contact.id)])
        self.assertEqual((row.surface_type, row.scope_model, row.scope_res_id, row.replies_ok, row.prompt_tokens),
                         ('livechat', 'im_livechat.channel', self.livechat.id, 1, 50))
        self.assertEqual(row.scope_name, self.livechat.display_name)
        log = self.env['woow.ai.call.log'].search([('channel_id', '=', session.id)])
        self.assertEqual((log.connection_id, log.surface_type), (self.connection, 'livechat'))
        # n8n gets the same object
        n8n = make_contact(self.env, name='LC Flow', backend_type='n8n', endpoint_url='https://n8n.example.com/webhook/lc',
                           allowed_group_ids=[(5, 0, 0)])
        self.livechat.woow_ai_contact_id = n8n
        session = self.new_session(guest=self.new_guest(name='Ben'))
        self.post_guest(session, session.channel_member_ids.guest_id, 'hi')
        with patch(BACKEND_POST, return_value=http_response(200, {'reply': 'ok'})) as post:
            self.run_job(self.jobs(session))
        self.assertEqual(self.request_body(post)['surface'],
                         {'type': 'livechat', 'model': 'im_livechat.channel', 'res_id': self.livechat.id})

    def test_requester_stays_the_visitor(self):
        # the trigger message may be anyone's (e.g. the resumed visitor message): the identity is the visitor's
        session = self.new_session(visitor=self.portal)
        message = self.post(session, self.operator, '請稍等')
        identity = session._woow_ai_identity(self.contact, message)
        self.assertEqual(identity['partner_id'], self.portal.id)
        self.assertEqual(session._woow_ai_requester(self.contact, message), self.portal)

    def test_direct_chat_flag_does_not_matter_for_live_chat(self):
        # Live Chat binds its assistant itself: an assistant without direct chats answers visitors
        self.contact.discuss_direct_chat = False
        guest = self.new_guest()
        session = self.new_session(guest=guest)
        self.post_guest(session, guest, 'hello')
        with patch(BACKEND_POST, return_value=openai_ok('hi there')):
            job = self.run_job(self.jobs(session))
        self.assertEqual(job.state, 'done', job.error)


@tagged('woow_ai_contact_livechat', 'post_install', '-at_install')
class TestLivechatUpgradeSplit(LivechatCase):
    """18.0.1.8.1 -> 18.0.2.0.0 with a Live Chat channel bound to the AI contact."""

    def setUp(self):
        super().setUp()
        cr = self.env.cr
        add_legacy_contact_columns(cr)
        self.env.flush_all()
        cr.execute("""UPDATE woow_ai_contact
                         SET backend_type = 'openai', endpoint_url = 'https://llm.example.com/v1', api_key_secret = %s,
                             model = 'legacy-model', timeout_seconds = 120, max_retries = 1, openai_stream = FALSE,
                             document_mode = 'file', log_payload = FALSE, max_download_mb = 20
                       WHERE id = %s""", (LEGACY_KEY, self.contact.id))
        cr.execute("ALTER TABLE woow_ai_contact ALTER COLUMN connection_id DROP NOT NULL")
        cr.execute("UPDATE woow_ai_contact SET connection_id = NULL")
        cr.execute("UPDATE woow_ai_call_log SET connection_id = NULL")
        cr.execute("DELETE FROM woow_ai_connection")
        self.env.invalidate_all()

    def test_bound_channel_answered_after_the_upgrade(self):
        created = self.env['woow.ai.connection']._migrate_legacy_contacts()
        self.env.invalidate_all()
        self.assertIn(self.contact.id, created)
        self.assertEqual(self.livechat.woow_ai_contact_id, self.contact, 'the channel keeps its assistant')
        connection = self.contact.connection_id
        self.assertEqual((connection.backend_type, connection.model, connection.timeout_seconds),
                         ('openai', 'legacy-model', 120))
        self.env.cr.execute("SELECT api_key_secret = %s FROM woow_ai_connection WHERE id = %s",
                            (LEGACY_KEY, connection.id))
        self.assertTrue(self.env.cr.fetchone()[0])
        guest = self.new_guest()
        session = self.new_session(guest=guest)
        self.post_guest(session, guest, '請問營業時間？')
        with patch(BACKEND_POST, return_value=openai_ok('九點到六點')) as post:
            job = self.run_job(self.jobs(session))
        self.assertEqual(job.state, 'done', job.error)
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer %s' % LEGACY_KEY)
        self.assertEqual(self.request_body(post)['model'], 'legacy-model')
        self.assertEqual(self.bot_messages(session)[-1:].author_id, self.bot)
