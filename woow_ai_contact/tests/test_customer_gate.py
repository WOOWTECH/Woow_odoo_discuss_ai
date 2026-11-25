# -*- coding: utf-8 -*-
"""Owner answer N3 (A), 18.0.2.2.0: portal customers get answers (and pushes) only through AI connections
safe for customers. LiteLLM connections always are; an n8n connection once an administrator ticked it. A
portal customer writing to an assistant on an unsafe connection gets one notice and no answer; the upgrade
ticks the n8n connections already shared with customers, so nothing in use stops."""

import json
from unittest.mock import patch

from odoo import Command
from odoo.tests.common import HttpCase, new_test_user, tagged

from .common import BACKEND_POST, TEST_KEY, AiContactCase, make_contact
from .test_upgrade_split import load_post_migrate


@tagged('woow_ai_contact')
class TestCustomerGate(AiContactCase):

    def setUp(self):
        super().setUp()
        self.n8n_connection.customer_safe = False  # as a new n8n connection is

    def test_portal_customer_blocked_on_unsafe_connection(self):
        chat = self.chat(self.portal, self.n8n)
        with patch(BACKEND_POST) as post:
            self.post(chat, self.portal, '請問價格')
            self.post(chat, self.portal, '還在嗎？')
        post.assert_not_called()
        self.assertFalse(self.jobs(chat))
        notices = self.bot_messages(chat, self.n8n)
        self.assertEqual(notices.mapped('message_type'), ['notification'], 'one notice per blocked period')
        self.assertIn('not available to customers', notices.body)
        # ticked by an administrator: answered again
        self.n8n_connection.customer_safe = True
        self.post(chat, self.portal, '價格？')
        self.assertEqual(len(self.jobs(chat)), 1)
        self.assertFalse(chat.woow_ai_inactive_notice_sent)

    def test_internal_users_and_litellm_unaffected(self):
        chat = self.chat(self.internal, self.n8n)
        self.post(chat, self.internal, 'hi')
        self.assertEqual(len(self.jobs(chat)), 1, 'employees use any ready connection')
        # LiteLLM connections are always safe for customers
        chat = self.chat(self.portal, self.contact)
        self.post(chat, self.portal, 'hi')
        self.assertEqual(len(self.jobs(chat)), 1)

    def test_notice_in_the_customer_language(self):
        self.env['res.lang']._activate_lang('zh_TW')
        self.env['ir.module.module']._load_module_terms(['woow_ai_contact'], ['zh_TW'], overwrite=True)
        self.portal.lang = 'zh_TW'
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, '你好')
        self.assertIn('這個 AI 助理目前沒有開放給客戶使用。', self.bot_messages(chat, self.n8n).body)

    def test_upgrade_ticks_connections_in_use_with_customers(self):
        script = load_post_migrate('18.0.2.2.0')
        portal = self.env.ref('base.group_portal')
        by_user = make_contact(self.env, name='Shared Flow', backend_type='n8n',
                               endpoint_url='https://n8n.example.com/webhook/shared',
                               shared_user_ids=[Command.link(self.portal.id)])
        no_chats = make_contact(self.env, name='No Chats', backend_type='n8n',
                                endpoint_url='https://n8n.example.com/webhook/no-chats', discuss_direct_chat=False,
                                allowed_group_ids=[Command.set([portal.id])])
        archived = make_contact(self.env, name='Archived Flow', backend_type='n8n',
                                endpoint_url='https://n8n.example.com/webhook/archived',
                                allowed_group_ids=[Command.set([portal.id])])
        archived.active = False
        internal = make_contact(self.env, name='Internal Flow', backend_type='n8n',
                                endpoint_url='https://n8n.example.com/webhook/internal')
        ticked = script.tick_portal_shared_n8n(self.env)
        self.assertEqual(ticked, sorted((self.n8n_connection | by_user.connection_id).ids))
        for contact, safe in ((self.n8n, True), (by_user, True), (no_chats, False), (archived, False),
                              (internal, False)):
            self.assertEqual(contact.connection_id.customer_safe, safe, contact.name)
        self.assertEqual(script.tick_portal_shared_n8n(self.env), [], 'a second run changes nothing')


@tagged('post_install', '-at_install', 'woow_ai_contact')
class TestCustomerGatePush(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portal = new_test_user(cls.env, 'aig_portal', groups='base.group_portal', name='Portal Gail',
                                   email='gail@example.com')
        cls.internal = new_test_user(cls.env, 'aig_internal', groups='base.group_user', name='Internal Gus',
                                     email='gus@example.com')
        cls.flow = make_contact(cls.env, name='Gate Flow', backend_type='n8n',
                                endpoint_url='https://n8n.example.com/webhook/gate', api_key=TEST_KEY,
                                allowed_group_ids=[Command.set([cls.env.ref('base.group_user').id,
                                                                cls.env.ref('base.group_portal').id])])

    def push(self, body, key):
        return self.url_open('/woow_ai/v1/push', data=json.dumps(body),
                             headers={'Content-Type': 'application/json', 'Authorization': 'Bearer %s' % key})

    def test_push_refused_to_customers_on_unsafe_connection(self):
        key = self.flow.action_generate_push_key()['context']['default_push_key']
        response = self.push({'to': {'user_id': self.portal.id}, 'text': '新優惠'}, key)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['error'], 'not_customer_safe')
        self.assertFalse(self.flow._find_chat(self.portal.partner_id), 'no chat opened')
        log = self.env['woow.ai.call.log'].search([('contact_id', '=', self.flow.id)], limit=1)
        self.assertEqual(log.error, 'push: not_customer_safe')
        # an employee still gets it; a ticked connection reaches customers again
        self.assertEqual(self.push({'to': {'user_id': self.internal.id}, 'text': '內部通知'}, key).status_code, 200)
        self.flow.connection_id.customer_safe = True
        self.assertEqual(self.push({'to': {'user_id': self.portal.id}, 'text': '新優惠'}, key).status_code, 200)
