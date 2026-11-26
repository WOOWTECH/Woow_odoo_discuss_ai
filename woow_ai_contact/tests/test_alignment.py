# -*- coding: utf-8 -*-
"""18.0.2.2.0: the alignment with the cross-product contract v1 (docs/CONTRACT.md) beyond the shared checks
of test_contract.py: n8n timeouts, too-old jobs, the AI dispatchers of both products, downloads bounded by a
deadline and one budget per answer, the renderer's fallback, pushes counted after commit, stored total
tokens, the forms' customer warnings, the menus, and the 18.0.2.2.0 upgrade."""

import itertools
import json
import logging
import time
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

from odoo import Command
from odoo.tests import Form
from odoo.tests.common import BaseCase, _super_send, new_test_user, tagged
from odoo.tools import config, mute_logger

from odoo.addons.woow_ai_contact.models import ai_contact_reply as reply_module
from odoo.addons.woow_ai_contact.hooks import UPGRADE_2_2_0_PARAM, post_init_hook
from odoo.addons.woow_ai_contact.models import ai_job
from odoo.addons.woow_ai_contact.models.ai_job import JOB_MAX_AGE_MINUTES
from odoo.addons.woow_ai_contact.models.discuss_channel import account_user, one_line_name
from odoo.addons.woow_ai_contact.tools import media

from .common import (BACKEND_POST, MEDIA_GET, TEST_KEY, TINY_PNG, AiContactCase, LocalServer, http_response,
                     make_contact, openai_ok)
from .test_upgrade_split import load_post_migrate

CRON_INFO = {'mode': 'cron', 'reason': 'cron_runner', 'forced': False, 'server': 'prefork', 'cron_limit': 900,
             'required': 430, 'max_timeout': 300, 'cron_runner': 'local'}


def run(job):
    job._run_job(commit=False)
    return job


def _send_slowly(conn, data, interval):
    for index in range(len(data)):
        conn.sendall(data[index:index + 1])
        time.sleep(interval)


@tagged('woow_ai_contact')
class TestAlignment(AiContactCase):

    def run_n8n(self, response_json, text='hi', user=None):
        user = user or self.internal
        chat = self.chat(user, self.n8n)
        self.post(chat, user, text)
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(200, response_json)) as post:
            run(job)
        return chat, job, post

    # --- n8n timeouts (contract 3.3) ---

    def test_n8n_timeout_defaults(self):
        Connection = self.env['woow.ai.connection']
        self.assertEqual(Connection.create({'name': 'L'}).timeout_seconds, 300)
        self.assertEqual(Connection.create({'name': 'N', 'backend_type': 'n8n'}).timeout_seconds, 120)
        self.assertEqual(Connection.create({'name': 'N2', 'backend_type': 'n8n',
                                            'timeout_seconds': 200}).timeout_seconds, 200)
        with Form(Connection) as form:
            form.name = 'Typed'
            self.assertEqual(form.timeout_seconds, 300)
            form.backend_type = 'n8n'
            self.assertEqual(form.timeout_seconds, 120)
            form.backend_type = 'openai'
            self.assertEqual(form.timeout_seconds, 300)
            form.timeout_seconds = 200
            form.backend_type = 'n8n'
            self.assertEqual(form.timeout_seconds, 200, 'a value of its own stays')

    # --- too-old jobs (contract 3.5, step 3) ---

    def test_too_old_job_that_no_longer_needs_an_answer(self):
        # a newer message supersedes it: skipped without the error message (Project AI's rule)
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'first')
        self.post(chat, self.internal, 'second')
        old, newer = self.jobs(chat)
        self.env.cr.execute("UPDATE woow_ai_job SET create_date = create_date - %s WHERE id = %s",
                            (timedelta(minutes=JOB_MAX_AGE_MINUTES + 1), old.id))
        old.invalidate_recordset()
        with patch(BACKEND_POST) as post:
            run(old)
        post.assert_not_called()
        self.assertEqual(old.state, 'skipped')
        self.assertFalse(old.reply_message_id)
        self.assertEqual(newer.state, 'pending')

    # --- the AI dispatchers of both products (contract 3.5, step 5) ---

    def test_ai_dispatchers_share_the_cron_threads(self):
        Job = self.Job
        info = dict(CRON_INFO, max_timeout=300)
        # this module's, and project AI's when it is installed (the coexistence database; its cron can be
        # there while its model is not loaded yet, e.g. in this module's at_install tests during -u)
        before = ai_job._active_dispatchers(self.env.cr)
        self.assertGreaterEqual(before, 1)
        cron = self.env.ref(ai_job.DISPATCH_CRON_XMLID)
        cron.copy({'name': 'Another AI dispatcher'})
        self.assertEqual(ai_job._active_dispatchers(self.env.cr), before + 1)
        options = {'db_name': self.env.cr.dbname, 'max_cron_threads': 2, 'workers': 2, 'limit_time_real': 120,
                   'limit_time_real_cron': 0}
        with patch.dict(config.options, options), patch.object(ai_job, '_pool_free_connections', return_value=60):
            with patch.object(ai_job, '_active_dispatchers', return_value=1):
                settings = Job._dispatch_settings(info)
                self.assertEqual((settings['shared'], settings['budget']), (False, ai_job.MAX_DISPATCH_SECONDS))
            # as many AI dispatchers as cron threads: short passes, so the other crons get a turn
            with patch.object(ai_job, '_active_dispatchers', return_value=2):
                settings = Job._dispatch_settings(info)
                self.assertEqual((settings['shared'], settings['budget'], settings['idle_wait']),
                                 (True, ai_job.SHARED_DISPATCH_SECONDS, ai_job.SHARED_IDLE_WAIT_SECONDS))

    def test_single_cron_thread_counts_the_other_dispatcher(self):
        from odoo.modules import module as odoo_module  # noqa: PLC0415
        Job = self.Job
        self.connection.timeout_seconds = 300
        self.n8n_connection.timeout_seconds = 200
        base = {'workers': 2, 'max_cron_threads': 1, 'stop_after_init': False, 'limit_time_real': 120,
                'limit_time_real_cron': 800}
        with patch.object(odoo_module, 'current_test', None), patch.dict(config.options, base):
            with patch.object(ai_job, '_active_dispatchers', return_value=1):
                self.assertEqual(Job._compute_job_runner()['required'], 300 + 60 + 70)
            with patch.object(ai_job, '_active_dispatchers', return_value=2):
                info = Job._compute_job_runner()
                # project AI's pass first in the same cron worker: its window, a reply, the margin
                self.assertEqual(info['required'], 300 + 60 + 70 + ai_job.SHARED_DISPATCH_SECONDS + 300 + 60)
                self.assertEqual((info['mode'], info['reason'], info['dispatchers']),
                                 ('thread', 'cron_limit_too_low', 2))
                with patch.dict(config.options, {'limit_time_real_cron': 1800}):
                    self.assertEqual(Job._compute_job_runner()['mode'], 'cron')

    # --- files of an answer: one budget, deadline downloads ---

    def test_files_of_an_answer_share_one_budget(self):
        payload = {'replies': [{'text': '![a](https://files.example.com/a.png)'},
                               {'text': '![b](https://files.example.com/b.png)'}]}
        responses = [http_response(200, chunks=[TINY_PNG]), http_response(200, chunks=[TINY_PNG])]
        with patch(MEDIA_GET, side_effect=responses), patch.object(reply_module, 'MAX_REPLY_BYTES', len(TINY_PNG) + 10):
            chat, job, _post = self.run_n8n(payload)
        self.assertEqual(job.state, 'done', job.error)
        files = self.bot_messages(chat, self.n8n).attachment_ids
        self.assertEqual(files.mapped('name'), ['a.png'], 'the second reply finds the budget used up')
        self.assertIn('href="https://files.example.com/b.png"', job.reply_message_id.body)

    def test_reply_downloads_end_in_time(self):
        # once the answer's download time is over nothing more is fetched: a trickling host cannot hold it
        payload = {'reply': {'text': '![c](https://files.example.com/c.png)'}}
        with patch(MEDIA_GET) as get, patch.object(media, '_now', return_value=float('inf')):
            _chat, job, _post = self.run_n8n(payload)
        self.assertEqual(job.state, 'done', job.error)
        get.assert_not_called()
        self.assertFalse(job.reply_message_id.attachment_ids)
        self.assertIn('href="https://files.example.com/c.png"', job.reply_message_id.body)

    def test_a_failing_download_keeps_the_answer(self):
        payload = {'reply': {'text': 'see ![c](https://files.example.com/c.png)', 'attachments': [
            {'name': 'd.pdf', 'url': 'https://files.example.com/d.pdf'}]}}
        with patch.object(type(self.n8n), '_fetch_file', side_effect=RuntimeError('socket gone')), \
                mute_logger('odoo.addons.woow_ai_contact.models.ai_contact_reply'):
            _chat, job, _post = self.run_n8n(payload)
        self.assertEqual(job.state, 'done', job.error)
        body = job.reply_message_id.body
        self.assertIn('href="https://files.example.com/c.png"', body)
        self.assertIn('href="https://files.example.com/d.pdf"', body)

    def test_download_deadline(self):
        domains = media.parse_domains('files.example.com')
        with patch(MEDIA_GET) as get, patch.object(media, '_now', return_value=100.0):
            with self.assertRaises(media.DownloadRefused) as error:
                media.download('https://files.example.com/a.png', domains, 1000, deadline=99.0)
        get.assert_not_called()
        self.assertIn('too slow', str(error.exception))
        slow = http_response(200, chunks=[b'x' * 10, b'x' * 10, b'x' * 10])
        # the socket cutter's timer, the hop's timeout, then one check per chunk
        clock = itertools.chain([0.0, 0.0, 1.0, 50.0], itertools.repeat(100.0))
        with patch(MEDIA_GET, return_value=slow) as get, patch.object(media, '_now', lambda: next(clock)):
            with self.assertRaises(media.DownloadRefused) as error:
                media.download('https://files.example.com/a.png', domains, 1000, deadline=40.0)
        self.assertIn('too slow', str(error.exception))
        self.assertEqual(get.call_args.kwargs['timeout'], (10, 40.0), 'no read may wait past the deadline')

    def test_download_link_with_backslash_or_userinfo_refused(self):
        domains = media.parse_domains('files.example.com')
        self.assertTrue(media.url_allowed('https://files.example.com/a.png', domains))
        for url in ('https://evil.example\\@files.example.com/a.png', 'https://files.example.com@evil.example/a.png',
                    'https://user@files.example.com/a.png'):
            self.assertFalse(media.url_allowed(url, domains), url)

    # --- the renderer never loses a reply ---

    def test_renderer_failure_keeps_the_reply(self):
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'hi')
        job = self.jobs(chat)
        with patch(BACKEND_POST, return_value=openai_ok('**粗體** <b>x</b>')), \
                patch.object(reply_module, 'markdown_to_html', side_effect=RecursionError('deep')), \
                mute_logger('odoo.addons.woow_ai_contact.models.ai_contact_reply'):
            run(job)
        self.assertEqual(job.state, 'done', job.error)
        self.assertIn('**粗體** &lt;b&gt;x&lt;/b&gt;', job.reply_message_id.body)
        log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
        self.assertIn('reply shown as plain text', log.error)

    # --- usage: stored totals, pushes counted after commit ---

    def test_total_tokens_stored(self):
        Usage = self.env['woow.ai.usage.month']
        Usage._add(self.contact, self.connection, surface_type='alignment', prompt_tokens=7, completion_tokens=3)
        row = Usage.search([('surface_type', '=', 'alignment')])
        self.assertEqual((row.prompt_tokens, row.completion_tokens, row.total_tokens), (7, 3, 10))
        self.env.cr.execute("UPDATE woow_ai_usage_month SET total_tokens = NULL WHERE id = %s", (row.id,))
        Usage._add(self.contact, self.connection, surface_type='alignment', prompt_tokens=1, completion_tokens=1)
        row.invalidate_recordset()
        self.assertEqual((row.replies_ok, row.total_tokens), (2, 2), 'a row of before the upgrade counts on')
        self.assertTrue(Usage._fields['total_tokens'].store)

    def test_post_migrate_recomputes_totals_and_flags(self):
        cr = self.env.cr
        script = load_post_migrate('18.0.2.2.0')
        Usage = self.env['woow.ai.usage.month']
        Usage._add(self.contact, self.connection, surface_type='stale', prompt_tokens=4, completion_tokens=1)
        self.env.flush_all()
        # counted on by 18.0.2.1.0 after a rollback: that code does not keep the stored total
        cr.execute("UPDATE woow_ai_usage_month SET prompt_tokens = 9 WHERE surface_type = 'stale'")
        self.assertEqual(script.fill_total_tokens(cr), 1)
        Usage.invalidate_model()
        self.assertEqual(Usage.search([('surface_type', '=', 'stale')]).total_tokens, 10)
        # an n8n connection created without a value (the 18.0.2.0.0 step on the path from 18.0.1.x)
        flow = self.env['woow.ai.connection'].create({'name': 'Flow', 'backend_type': 'n8n'})
        cr.execute("SELECT customer_safe FROM woow_ai_connection WHERE id = %s", (flow.id,))
        self.assertIs(cr.fetchone()[0], False, 'stored as False, never NULL')
        cr.execute("UPDATE woow_ai_connection SET customer_safe = NULL WHERE id = %s", (flow.id,))
        script.set_litellm_customer_safe(cr)
        cr.execute("SELECT customer_safe FROM woow_ai_connection WHERE id = %s", (flow.id,))
        self.assertIs(cr.fetchone()[0], False)

    def test_push_counted_after_commit(self):
        chat = self.chat(self.internal)
        Usage = self.env['woow.ai.usage.month']
        Callbacks = type(self.env.cr.postcommit)
        added, original = [], Callbacks.add

        def capture(callbacks, func):
            if getattr(func, 'woow_ai_usage', None):
                added.append(func)
            return original(callbacks, func)

        with patch.object(Callbacks, 'add', capture):
            Usage._add_after_commit(chat, self.contact, self.connection)
        self.assertEqual([func.woow_ai_usage for func in added], [(chat.id, self.contact.id, self.connection.id)])
        self.assertFalse(Usage.search([('contact_id', '=', self.contact.id)]), 'nothing before the commit')
        # the commit runs it on its own cursor (here: the test cursor)
        with patch.object(ai_job, '_job_cursor', lambda db_name: nullcontext(self.env.cr)):
            added[0]()
        Usage.invalidate_model()
        row = Usage.search([('contact_id', '=', self.contact.id)])
        self.assertEqual((row.surface_type, row.replies_ok, row.replies_failed, row.connection_id),
                         ('discuss', 1, 0, self.connection))

    # --- forms: customers and connections (contract 3.3, owner answer N3) ---

    def test_assistants_shared_with_customers_are_listed(self):
        n8n = self.n8n_connection
        n8n.customer_safe = False
        # Workflow Bot allows the Portal group: shared with customers
        self.assertTrue(self.n8n.portal_shared)
        self.assertEqual(n8n.portal_contact_ids, self.n8n)
        self.assertFalse(self.n8n.connection_customer_safe)
        self.n8n.allowed_group_ids = [Command.set([self.env.ref('base.group_user').id])]
        self.assertFalse(self.n8n.portal_shared)
        n8n.invalidate_recordset(['portal_contact_ids'])
        self.assertFalse(n8n.portal_contact_ids)
        self.n8n.shared_user_ids = [Command.link(self.portal.id)]
        self.assertTrue(self.n8n.portal_shared, 'a portal user under Shared With')
        self.n8n.discuss_direct_chat = False
        self.assertFalse(self.n8n.portal_shared, 'no direct chats: nobody chats with it')
        n8n.customer_safe = True
        self.assertTrue(self.n8n.connection_customer_safe)

    def test_menus_in_contract_order(self):
        names = [self.env.ref('woow_ai_contact.%s' % xmlid) for xmlid in (
            'menu_woow_ai_connection', 'menu_woow_ai_contact', 'menu_woow_ai_job', 'menu_woow_ai_call_log',
            'menu_woow_ai_usage_month')]
        self.assertEqual([menu.sequence for menu in names], sorted(menu.sequence for menu in names))
        self.assertEqual(len({menu.sequence for menu in names}), 5)

    # --- notices: every blocked notice is a notification (contract 3.5, step 2) ---

    def test_archived_assistant_note_is_a_notification(self):
        chat = self.chat(self.internal)
        self.contact.active = False
        self.post(chat, self.internal, 'hello?')
        self.post(chat, self.internal, 'anyone?')
        notes = self.bot_messages(chat)
        self.assertEqual(notes.mapped('message_type'), ['notification'])
        self.assertIn('no longer available', notes.body)
        # not in the history the AI reads
        self.contact.active = True
        history = chat._woow_ai_history(self.contact, chat._woow_ai_context_messages(self.contact))
        self.assertEqual([entry['text'] for entry in history], ['hello?', 'anyone?'])

    # --- the 18.0.2.2.0 upgrade ---

    def test_post_migrate(self):
        cr = self.env.cr
        self.env['res.lang']._activate_lang('zh_TW')
        blocked = make_contact(self.env, name='No Model', backend_type='openai',
                               endpoint_url='https://llm.example.com/v1', api_key=TEST_KEY)
        long_n8n = make_contact(self.env, name='Long Flow', backend_type='n8n',
                                endpoint_url='https://n8n.example.com/webhook/long', timeout_seconds=300)
        self.env['woow.ai.usage.month']._add(self.contact, self.connection, surface_type='before',
                                             prompt_tokens=5, completion_tokens=2)
        self.env.flush_all()
        # as 18.0.2.1.0 left them: LiteLLM not customer-safe (computed from the boxes), totals not stored
        cr.execute("UPDATE woow_ai_connection SET customer_safe = FALSE WHERE id IN %s",
                   (tuple((self.connection | blocked.connection_id).ids),))
        cr.execute("UPDATE woow_ai_usage_month SET total_tokens = NULL WHERE surface_type = 'before'")
        self.n8n_connection.write({'timeout_seconds': 60, 'customer_safe': False})
        internal_n8n = make_contact(self.env, name='Internal Flow', backend_type='n8n',
                                    endpoint_url='https://n8n.example.com/webhook/internal', timeout_seconds=60)
        self.env.flush_all()
        self.env.invalidate_all()
        with self.assertLogs('odoo.addons.woow_ai_contact', logging.INFO) as logs:
            load_post_migrate('18.0.2.2.0').migrate(cr, '18.0.2.1.0')
        self.env.invalidate_all()
        self.assertTrue(self.connection.customer_safe)
        self.assertTrue(blocked.connection_id.customer_safe)
        # owner answer N3: the n8n connection of an assistant shared with portal customers is ticked, so it
        # keeps answering them; an internal-only one keeps its stored value
        self.assertTrue(self.n8n_connection.customer_safe)
        self.assertFalse(internal_n8n.connection_id.customer_safe)
        self.assertEqual((long_n8n.connection_id.timeout_seconds, self.n8n_connection.timeout_seconds), (90, 60))
        row = self.env['woow.ai.usage.month'].search([('surface_type', '=', 'before')])
        self.assertEqual(row.total_tokens, 7)
        output = '\n'.join(logs.output)
        self.assertIn('n8n connection(s) had a timeout above 90 s, set to 90 s', output)
        self.assertIn('[%s]' % long_n8n.connection_id.id, output)
        self.assertIn('were ticked safe for customers so they keep answering. Check these workflows (no company data, '
                      'no tools, no memory across conversations): [%s]' % self.n8n_connection.id, output)
        self.assertIn('(%s, %s)' % (blocked.id, blocked.connection_id.id), output, 'the blocked assistant is logged')
        self.assertIn('translations of this module reloaded over the old ones (zh_TW)', output)
        self.assertIsNone(load_post_migrate('18.0.2.2.0').migrate(cr, None), 'a new install changes nothing')

    def test_post_migrate_again_keeps_administrators_decisions(self):
        """Upgrading again after a rollback below 18.0.2.2.0 settles only the connections that upgrade
        creates itself (the 18.0.2.0.0 step, from 18.0.1.x): administrators' decisions on the kept
        connections stay (here an n8n timeout raised to 200 s)."""
        cr = self.env.cr
        script = load_post_migrate('18.0.2.2.0')
        ICP = self.env['ir.config_parameter'].sudo()
        self.assertTrue(ICP.get_param(UPGRADE_2_2_0_PARAM), 'a new install (or the first upgrade) records it')
        ICP.search([('key', '=', UPGRADE_2_2_0_PARAM)]).unlink()
        post_init_hook(self.env)
        self.assertEqual(ICP.get_param(UPGRADE_2_2_0_PARAM), 'installed')
        ICP.search([('key', '=', UPGRADE_2_2_0_PARAM)]).unlink()  # a database of before 18.0.2.2.0
        long_flow = make_contact(self.env, name='Long Flow', backend_type='n8n',
                                 endpoint_url='https://n8n.example.com/webhook/long', timeout_seconds=300)
        self.env.flush_all()
        self.assertIsNone(script.connections_to_settle(cr), 'the first run settles every connection')
        script.migrate(cr, '18.0.2.1.0')
        self.env.invalidate_all()
        self.assertEqual(long_flow.connection_id.timeout_seconds, 90)
        self.assertTrue(ICP.get_param(UPGRADE_2_2_0_PARAM), 'the first run is recorded')
        # an administrator allows 200 s; after a rollback to 18.0.2.1.0 the same connections are upgraded again
        long_flow.connection_id.timeout_seconds = 200
        self.env.flush_all()
        # (a test runs in one transaction: the connections of before get an earlier creation time)
        cr.execute("UPDATE woow_ai_connection SET create_date = create_date - interval '1 day'")
        self.assertEqual(script.connections_to_settle(cr), [])
        # from 18.0.1.x the 18.0.2.0.0 step of that upgrade creates new connections, in its own transaction
        new_flow = make_contact(self.env, name='New Flow', backend_type='n8n',
                                endpoint_url='https://n8n.example.com/webhook/new', timeout_seconds=300)
        self.env.flush_all()
        self.assertEqual(script.connections_to_settle(cr), new_flow.connection_id.ids)
        script.migrate(cr, '18.0.2.1.0')
        self.env.invalidate_all()
        self.assertEqual(long_flow.connection_id.timeout_seconds, 200, 'the administrator\'s value stays')
        self.assertEqual(new_flow.connection_id.timeout_seconds, 90, 'set up as on the first upgrade')

    # --- names and the identity block ---

    def test_a_name_with_an_at_sign_is_no_name(self):
        self.assertEqual(one_line_name('pat@example.com'), '')
        self.assertEqual(one_line_name(' Pat \n Lee '), 'Pat Lee')
        self.portal.partner_id.name = 'pat@example.com'  # a partner named after an incoming email
        for contact in (self.contact, self.n8n):
            chat = self.chat(self.portal, contact)
            self.post(chat, self.portal, '你好')
            with patch(BACKEND_POST, return_value=http_response(200, {'output': 'ok'}) if contact == self.n8n
                       else openai_ok()) as post:
                run(self.jobs(chat))
            body = post.call_args.kwargs['data']
            if contact == self.contact:
                # LiteLLM: neither the identity block nor the metadata carries the address
                self.assertNotIn(b'pat@example.com', body)
                self.assertNotIn(b'example.com', body)
            else:
                payload = json.loads(body)
                self.assertEqual(payload['user']['name'], '', 'n8n: the name is empty, the email stays its own key')
        message = self.env['mail.message'].create({'model': 'res.partner', 'res_id': self.portal.partner_id.id,
                                                   'author_id': self.portal.partner_id.id, 'body': 'x'})
        self.assertEqual(self.env['discuss.channel']._woow_ai_author_name(message), '', 'the history prefix too')

    def test_identity_block_kind_first_name_last(self):
        identity = self.contact._identity(self.portal.partner_id)
        lines = self.contact._identity_system_text(identity).splitlines()[1:]
        self.assertTrue(lines[0].startswith('- account: portal user (customer)'), lines)
        self.assertEqual(lines[-1], '- name: Portal Pat')
        labels = [line.split(':')[0] for line in lines]
        order = ['- account', '- user_id', '- partner_id', '- language', '- timezone', '- name']
        self.assertEqual(labels, [label for label in order if label in labels])

    def test_identity_uses_active_accounts(self):
        partner = self.env['res.partner'].create({'name': 'Two Accounts', 'email': 'two@example.com'})
        employee = new_test_user(self.env, 'two_employee', groups='base.group_user', partner_id=partner.id)
        customer = new_test_user(self.env, 'two_customer', groups='base.group_portal', partner_id=partner.id)
        self.assertEqual(account_user(partner), employee, 'an internal account first')
        employee.active = False
        self.assertEqual(account_user(partner), customer, 'archived accounts never decide')
        self.assertTrue(self.contact._identity(partner)['is_portal'])
        customer.active = False
        self.assertFalse(account_user(partner))
        self.assertIsNone(self.contact._identity(partner)['user_id'])

    # --- the runner: dispatcher-aware warning, n8n counted as applied ---

    def test_runner_warning_counts_the_dispatchers(self):
        def info_text(**info):
            with patch.object(type(self.Job), '_job_runner', return_value=dict(CRON_INFO, shared=True, **info)):
                self.contact.invalidate_recordset(['job_runner_info', 'job_runner_warning'])
                return self.contact.job_runner_info

        text = info_text(cron_threads=2, dbs=1, dispatchers=2)  # project AI next to this module
        self.assertIn('2 cron thread(s) for 1 database(s) and 2 AI reply dispatcher(s)', text)
        self.assertIn('Set max_cron_threads to 3 or more.', text)
        self.assertIn('Set max_cron_threads to 2 or more.', info_text(cron_threads=1, dbs=1, dispatchers=1))
        text = info_text(cron_threads=3, dbs=2, dispatchers=2)
        self.assertNotIn('Set max_cron_threads', text, 'never a value the server already has')
        self.assertIn('One cron process per database with AI assistants is recommended.', text)

    def test_runner_budget_counts_n8n_as_applied(self):
        self.connection.timeout_seconds = 60
        self.n8n_connection.timeout_seconds = 3600  # accepted, but an n8n answer waits at most 300 s
        self.env.flush_all()
        self.assertEqual(self.Job._compute_job_runner()['max_timeout'], 300)
        self.n8n_connection.timeout_seconds = 120
        self.env.flush_all()
        self.assertEqual(self.Job._compute_job_runner()['max_timeout'], 120)

    def test_usage_list_sums_total_tokens(self):
        arch = self.env.ref('woow_ai_contact.view_woow_ai_usage_month_list').arch
        self.assertIn('name="total_tokens" sum="Total"', arch)


@tagged('post_install', '-at_install', 'woow_ai_contact')
class TestDownloadWire(BaseCase):
    """media.download against a real local server: the deadline holds inside one read too (a host that
    trickles its headers or its body), and every failure is a DownloadRefused (the file stays a link)."""

    domains = media.parse_domains('127.0.0.1')

    @classmethod
    def _request_handler(cls, s, r, **kw):
        # Odoo's test guard compares the timeout with an int; the download's is a (connect, read) tuple
        if urlsplit(r.url).hostname == '127.0.0.1':
            return _super_send(s, r, **kw)
        return super()._request_handler(s, r, **kw)

    def fetch(self, handler, deadline_in=None):
        with LocalServer(handler) as server:
            deadline = time.monotonic() + deadline_in if deadline_in is not None else None
            started = time.monotonic()
            try:
                media.download(server.url + '/f.png', self.domains, 100000, deadline=deadline)
            except media.DownloadRefused as e:
                return str(e), time.monotonic() - started
            return None, time.monotonic() - started

    def test_trickled_body_cut_at_the_deadline(self):
        def handler(conn, _request):
            conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100000\r\nConnection: close\r\n\r\n')
            _send_slowly(conn, b'x' * 40, 0.15)
        reason, elapsed = self.fetch(handler, deadline_in=1)
        self.assertEqual(reason, 'too slow')
        self.assertLess(elapsed, 3)

    def test_trickled_headers_cut_at_the_deadline(self):
        def handler(conn, _request):
            _send_slowly(conn, b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\nX-Slow: ' + b'y' * 40, 0.15)
        reason, elapsed = self.fetch(handler, deadline_in=1)
        self.assertEqual(reason, 'too slow')
        self.assertLess(elapsed, 3)

    def test_short_body_refused(self):
        def handler(conn, _request):
            conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\nConnection: close\r\n\r\n0123456789')
        reason, _elapsed = self.fetch(handler, deadline_in=10)
        self.assertIsNotNone(reason)

    def test_healthy_host(self):
        def handler(conn, _request):
            conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s'
                         % (len(TINY_PNG), TINY_PNG))
        reason, _elapsed = self.fetch(handler, deadline_in=10)
        self.assertIsNone(reason)
