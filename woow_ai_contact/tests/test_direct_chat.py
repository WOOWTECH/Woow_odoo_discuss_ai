# -*- coding: utf-8 -*-
"""discuss_direct_chat (18.0.2.0.0): an AI assistant without Discuss direct chats
(e.g. used by project chats only) gets no direct chat at all."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from odoo.addons.mail.tools.discuss import Store

from .common import BACKEND_POST, AiContactCase, make_contact, openai_ok


@tagged('woow_ai_contact')
class TestNoDirectChats(AiContactCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = [cls.env.ref('base.group_user').id, cls.env.ref('base.group_portal').id]
        cls.project_ai = make_contact(cls.env, cls.connection, name='Project Only AI', discuss_direct_chat=False,
                                      allowed_group_ids=[Command.set(groups)], welcome_message='never shown')

    def member(self, chat, user):
        return chat.channel_member_ids.filtered(lambda m: m.partner_id == user.partner_id)

    def test_never_offered(self):
        contact = self.project_ai
        self.assertFalse(contact.partner_id.with_context(active_test=False).active, 'bot partner archived')
        for user in (self.internal, self.portal):
            self.assertTrue(contact._user_allowed(user), 'who may use it is unchanged')
            self.assertFalse(contact._direct_chat_allowed(user))
            # no automatic chat (OdooBot-like onboarding)
            self.assertNotIn(contact, self.env['woow.ai.contact']._contacts_to_onboard(user))
            self.env['woow.ai.contact']._onboard_user(user)
            self.assertFalse(contact._find_chat(user.partner_id))
            # not in the portal list
            self.assertNotIn(contact, self.env['woow.ai.contact']._contacts_for_user(user))
            # not in "Start a conversation"
            found = self.env['res.partner'].with_user(user).im_search('Project Only', 10, [])
            self.assertNotIn(contact.partner_id.id, [p['id'] for p in found.get('res.partner', [])])
            # opening a chat with its bot is refused
            with self.assertRaises(AccessError):
                self.env['discuss.channel'].with_user(user).channel_get([contact.partner_id.id])
            self.assertFalse(contact._find_chat(user.partner_id))
            # sharing does not open a chat either
            contact.shared_user_ids = [Command.link(user.id)]
            self.assertFalse(contact._find_chat(user.partner_id))
        # the other assistants are unchanged: the onboarding above created their chats
        self.assertTrue(self.contact._find_chat(self.internal.partner_id))
        self.assertTrue(self.n8n._find_chat(self.portal.partner_id))

    def test_turned_off_for_an_assistant_in_use(self):
        self.env['res.lang']._activate_lang('zh_TW')
        self.env['ir.module.module']._load_module_terms(['woow_ai_contact'], ['zh_TW'], overwrite=True)
        self.internal.lang = 'zh_TW'
        self.contact.shared_user_ids = [Command.link(self.portal.id)]
        chat = self.chat(self.internal)
        portal_chat = self.chat(self.portal)
        self.assertTrue(self.member(chat, self.internal).is_pinned)
        self.contact.discuss_direct_chat = False
        # the chats leave the users' lists, the bot partner is archived
        self.assertFalse(self.member(chat, self.internal).is_pinned)
        self.assertFalse(self.member(portal_chat, self.portal).is_pinned)
        self.assertFalse(self.contact.partner_id.with_context(active_test=False).active)
        self.assertFalse(chat._woow_ai_channel_contact())
        # a message there: one note, no job, no backend call
        before = len(self.bot_messages(chat))
        with patch(BACKEND_POST) as post:
            self.post(chat, self.internal, 'still there?')
            self.post(chat, self.internal, 'hello?')
        post.assert_not_called()
        self.assertFalse(self.jobs(chat))
        notes = self.bot_messages(chat)[before:]
        self.assertEqual(len(notes), 1)
        self.assertIn('這個 AI 助理不提供私訊。', notes.body)
        # turned on again: answered again, shared chats come back, the note may come once more later
        self.contact.discuss_direct_chat = True
        self.assertTrue(self.contact.partner_id.active)
        self.assertTrue(self.member(portal_chat, self.portal).is_pinned)
        self.assertFalse(chat.woow_ai_inactive_notice_sent)
        self.post(chat, self.internal, 'back?')
        job = self.jobs(chat)
        self.assertEqual(len(job), 1)
        with patch(BACKEND_POST, return_value=openai_ok('back')):
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', job.error)

    def test_pending_reply_skipped_when_turned_off(self):
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'q')
        job = self.jobs(chat)
        self.contact.discuss_direct_chat = False
        with patch(BACKEND_POST) as post:
            job._run_job(commit=False)
        post.assert_not_called()
        self.assertEqual(job.state, 'skipped')

    def test_bot_partner_still_a_bot(self):
        # archived like an assistant used by bridges only: still shown as a bot
        partner = self.project_ai.partner_id.with_context(active_test=False)
        self.assertEqual(partner.im_status, 'bot')
        data = Store(partner).get_result()
        self.assertEqual(data['res.partner'][0]['name'], 'Project Only AI')
