# -*- coding: utf-8 -*-
"""Owner answer N3 (A), 18.0.2.2.0: portal customers get answers (and pushes) only through AI connections
safe for customers. LiteLLM connections always are; an n8n connection once an administrator ticked it. A
portal customer writing to an assistant on an unsafe connection gets one notice and no answer; the upgrade
ticks the n8n connections already shared with customers, so nothing in use stops."""

import json
from unittest.mock import patch

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests.common import HttpCase, new_test_user, tagged

from odoo.addons.woow_ai_contact.hooks import UPGRADE_2_2_0_PARAM

from .common import BACKEND_POST, TEST_KEY, AiContactCase, http_response, make_contact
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
        self.assertTrue(by_user.connection_id.customer_safe_by_upgrade, 'marked as ticked by the upgrade')

    # --- checked again when the reply runs, and before the answer is posted ---

    def queued_portal_job(self):
        self.n8n_connection.customer_safe = True
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, '請問價格')
        job = self.jobs(chat)
        self.assertEqual(len(job), 1)
        return chat, job

    def notices(self, chat):
        return self.bot_messages(chat, self.n8n).filtered(lambda message: message.message_type == 'notification')

    def test_unticked_before_the_job_runs(self):
        chat, job = self.queued_portal_job()
        self.n8n_connection.customer_safe = False  # an administrator found the workflow reads company data
        with patch(BACKEND_POST) as post:
            job._run_job(commit=False)
        post.assert_not_called()
        self.assertEqual((job.state, job.error), ('skipped', 'the AI cannot answer now (not_customer_safe)'))
        self.assertEqual(len(self.notices(chat)), 1)
        self.assertIn('not available to customers', self.notices(chat).body)

    def test_url_changed_before_the_job_runs(self):
        chat, job = self.queued_portal_job()
        self.n8n_connection.endpoint_url = 'https://n8n.example.com/webhook/other'  # clears the tick
        self.assertFalse(self.n8n_connection.customer_safe)
        with patch(BACKEND_POST) as post:
            job._run_job(commit=False)
        post.assert_not_called()
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(len(self.notices(chat)), 1)

    def test_unticked_while_the_workflow_answers(self):
        chat, job = self.queued_portal_job()

        def answer(*args, **kwargs):
            self.n8n_connection.customer_safe = False
            return http_response(200, {'output': '價格是 100 元'})

        with patch(BACKEND_POST, side_effect=answer):
            job._run_job(commit=False)
        self.assertEqual(job.state, 'skipped')
        self.assertFalse(self.bot_messages(chat, self.n8n).filtered(lambda message: '價格是' in (message.body or '')),
                         'the workflow\'s answer is not posted to the customer')
        self.assertEqual(len(self.notices(chat)), 1)

    def test_employee_job_runs_on_an_unticked_connection(self):
        chat = self.chat(self.internal, self.n8n)
        self.post(chat, self.internal, '內部問題')
        job = self.jobs(chat)
        with patch(BACKEND_POST, return_value=http_response(200, {'output': '好'})) as post:
            job._run_job(commit=False)
        post.assert_called_once()
        self.assertEqual(job.state, 'done', job.error)

    # --- who is a customer: the active accounts decide ---

    def test_customer_decided_by_active_accounts(self):
        for archived_groups, active_groups, blocked in (('base.group_user', 'base.group_portal', True),
                                                        ('base.group_portal', 'base.group_user', False)):
            with self.subTest(archived=archived_groups):
                partner = self.env['res.partner'].create({'name': 'Two Accounts %s' % blocked})
                # the archived account sorts first (same name, login order): it must not decide
                archived = new_test_user(self.env, 'a_gate_%s' % blocked, groups=archived_groups,
                                         partner_id=partner.id)
                active = new_test_user(self.env, 'b_gate_%s' % blocked, groups=active_groups, partner_id=partner.id)
                archived.active = False
                chat = self.chat(active, self.n8n)
                with patch(BACKEND_POST):
                    self.post(chat, active, '你好')
                self.assertEqual(bool(self.notices(chat)), blocked)
                self.assertEqual(len(self.jobs(chat)), 0 if blocked else 1)

    # --- the upgrade's tick is marked until an administrator checks the workflow ---

    def test_upgrade_tick_is_marked_until_confirmed(self):
        script = load_post_migrate('18.0.2.2.0')
        self.assertEqual(script.tick_portal_shared_n8n(self.env), self.n8n_connection.ids)
        connection = self.n8n_connection
        self.assertTrue(connection.customer_safe and connection.customer_safe_by_upgrade)
        Connection = self.env['woow.ai.connection']
        self.assertEqual(Connection.search([('customer_safe', '=', True), ('customer_safe_by_upgrade', '=', True)]),
                         connection, 'the list filter "Ticked by the Upgrade"')
        with self.assertRaises(AccessError):
            connection.with_user(self.internal).action_confirm_customer_safe()
        connection.action_confirm_customer_safe()
        self.assertEqual((connection.customer_safe, connection.customer_safe_by_upgrade), (True, False))
        # unticking (or a new URL, which unticks) also ends the note
        connection.write({'customer_safe_by_upgrade': True})
        connection.customer_safe = False
        self.assertFalse(connection.customer_safe_by_upgrade)

    def test_upgrade_tick_is_visible(self):
        """The note shows without opening the Capabilities tab: a ribbon on the form (not over the Archived
        one) and a column the list shows by default."""
        views = self.env['woow.ai.connection'].get_views([(False, 'list'), (False, 'form')])['views']
        columns = etree.fromstring(views['list']['arch']).xpath("//field[@name='customer_safe_by_upgrade']")
        self.assertEqual([column.get('optional') for column in columns], ['show'])
        ribbons = etree.fromstring(views['form']['arch']).xpath(
            "//widget[@name='web_ribbon'][contains(@invisible, 'customer_safe_by_upgrade')]")
        self.assertEqual([ribbon.get('title') for ribbon in ribbons], ['Ticked by the Upgrade'])
        self.assertIn('not active', ribbons[0].get('invisible'))

    def test_upgrade_again_keeps_an_untick(self):
        script = load_post_migrate('18.0.2.2.0')
        portal = self.env.ref('base.group_portal')
        self.assertTrue(self.env['ir.config_parameter'].sudo().get_param(UPGRADE_2_2_0_PARAM))
        # connections of before this upgrade (a test runs in one transaction: date them back)
        self.env.flush_all()
        self.env.cr.execute("UPDATE woow_ai_connection SET create_date = create_date - interval '1 day'")
        self.assertEqual(script.tick_portal_shared_n8n(self.env), [], 'an administrator\'s untick stays')
        self.assertFalse(self.n8n_connection.customer_safe)
        # a connection this upgrade creates (from 18.0.1.x) is ticked as on the first upgrade
        new = make_contact(self.env, name='New Shared Flow', backend_type='n8n',
                           endpoint_url='https://n8n.example.com/webhook/new', allowed_group_ids=[Command.set([portal.id])])
        self.env.flush_all()
        self.assertEqual(script.tick_portal_shared_n8n(self.env), new.connection_id.ids)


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
