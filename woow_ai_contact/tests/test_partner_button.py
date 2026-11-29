# -*- coding: utf-8 -*-
"""Partner smart button uses the same access boundaries as the assistant form."""

from lxml import etree
from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import make_contact


@tagged('post_install', '-at_install', 'woow_ai_partner_button')
class TestPartnerAiAssistantButton(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(cls.env, 'ai_button_admin', groups='base.group_user,base.group_system')
        cls.user = new_test_user(cls.env, 'ai_button_user', groups='base.group_user')
        cls.portal = new_test_user(cls.env, 'ai_button_portal', groups='base.group_portal')
        cls.contact = make_contact(cls.env, name='Button assistant')
        cls.partner = cls.contact.partner_id
        cls.ordinary = cls.env['res.partner'].create({'name': 'Ordinary contact'})

    def test_active_and_ordinary_partner(self):
        partners = (self.partner | self.ordinary).with_user(self.admin)
        values = {row['id']: row['woow_ai_assistant_available']
                  for row in partners.read(['woow_ai_assistant_available'])}
        self.assertTrue(values[self.partner.id])
        self.assertFalse(values[self.ordinary.id])
        action = self.partner.with_user(self.admin).action_open_woow_ai_assistant()
        self.assertEqual(action['res_model'], 'woow.ai.contact')
        self.assertEqual(action['res_id'], self.contact.id)
        self.assertEqual(action['view_mode'], 'form')
        self.assertEqual(self.contact.with_user(self.admin).web_read({'name': {}})[0]['id'], self.contact.id)
        self.assertFalse(self.ordinary.with_user(self.admin).action_open_woow_ai_assistant())

    def test_archived_assistant_and_archived_bot(self):
        self.contact.active = False
        self.assertFalse(self.partner.with_context(active_test=False).active)
        partner = self.partner.with_user(self.admin).with_context(active_test=True)
        self.assertTrue(partner.woow_ai_assistant_available)
        action = partner.action_open_woow_ai_assistant()
        self.assertEqual(action['res_id'], self.contact.id)
        self.assertFalse(action['context']['active_test'])
        self.assertEqual(self.contact.with_user(self.admin).with_context(**action['context']).web_read(
            {'name': {}})[0]['id'], self.contact.id)
        # A live assistant with direct chats disabled also has an archived bot.
        self.contact.write({'active': True, 'discuss_direct_chat': False})
        partner.invalidate_recordset(['woow_ai_assistant_available'])
        self.assertFalse(self.partner.with_context(active_test=False).active)
        self.assertTrue(partner.woow_ai_assistant_available)
        self.assertEqual(partner.action_open_woow_ai_assistant()['res_id'], self.contact.id)

    def test_partner_cannot_be_linked_to_multiple_assistants(self):
        other = make_contact(self.env, self.contact.connection_id, name='Second assistant')
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            other.write({'partner_id': self.partner.id})
        self.assertEqual(self.partner.with_user(self.admin).action_open_woow_ai_assistant()['res_id'],
                         self.contact.id)

    def test_non_admin_cannot_read_field_or_call_action(self):
        # Even users allowed to chat cannot open the assistant administration UI.
        self.contact.shared_user_ids = [Command.link(self.portal.id)]
        for user in (self.user, self.portal, self.env.ref('base.public_user')):
            with self.subTest(user=user.login):
                Partner = self.env['res.partner'].with_user(user)
                self.assertNotIn('woow_ai_assistant_available', Partner.fields_get())
                with self.assertRaises(AccessError):
                    self.partner.with_user(user).read(['woow_ai_assistant_available'])
                for partner in (self.partner, self.ordinary):
                    with self.assertRaises(AccessError):
                        partner.with_user(user).action_open_woow_ai_assistant()

    def test_assistant_record_rule_hides_indicator_and_action(self):
        self.env['ir.rule'].create({
            'name': 'Test: hide assistant even from administrators',
            'model_id': self.env['ir.model']._get_id('woow.ai.contact'),
            'domain_force': "[('id', '!=', %s)]" % self.contact.id,
        })
        partner = self.partner.with_user(self.admin)
        partner.invalidate_recordset(['woow_ai_assistant_available'])
        self.assertFalse(partner.woow_ai_assistant_available)
        self.assertFalse(partner.action_open_woow_ai_assistant())
        with self.assertRaises(AccessError):
            self.contact.with_user(self.admin).read(['name'])

    def test_partner_record_rule_blocks_direct_action(self):
        self.env['ir.rule'].create({
            'name': 'Test: hide bot partner',
            'model_id': self.env['ir.model']._get_id('res.partner'),
            'domain_force': "[('id', '!=', %s)]" % self.partner.id,
        })
        with self.assertRaises(AccessError):
            self.partner.with_user(self.admin).action_open_woow_ai_assistant()

    def test_missing_assistant_read_acl_hides_link(self):
        self.env.ref('woow_ai_contact.access_woow_ai_contact_system').active = False
        self.env.ref('woow_ai_contact.access_woow_ai_contact_user').active = False
        partner = self.partner.with_user(self.admin)
        partner.invalidate_recordset(['woow_ai_assistant_available'])
        self.assertFalse(self.env['woow.ai.contact'].with_user(self.admin).has_access('read'))
        self.assertFalse(partner.woow_ai_assistant_available)
        self.assertFalse(partner.action_open_woow_ai_assistant())

    def test_view_is_restricted_to_administrators(self):
        for user, expected in ((self.admin, True), (self.user, False)):
            arch = self.env['res.partner'].with_user(user).get_view(view_type='form')['arch']
            root = etree.fromstring(arch)
            buttons = root.xpath("//button[@name='action_open_woow_ai_assistant']")
            self.assertEqual(bool(buttons), expected)
            if buttons:
                self.assertEqual(buttons[0].get('invisible'), 'not woow_ai_assistant_available')
