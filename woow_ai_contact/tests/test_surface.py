# -*- coding: utf-8 -*-
"""Generic hooks for surfaces other than direct chats (18.0.2.0.0): channels
with several people (requester = author, author names in the history, the
supersede policies), the surface sent to the backend, the monthly usage, and
an assistant without direct chats answering in a channel a surface binds it
to. A surface is simulated by patching the discuss.channel hooks for one
group channel, as a bridge module overrides them."""
import json
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests.common import new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.mail.tools.discuss import Store
from odoo.addons.woow_ai_contact.models import ai_contact_backend

from .common import BACKEND_POST, TEST_KEY, AiContactCase, http_response, make_contact, openai_ok

PROJECT_SURFACE = {'type': 'project_task', 'project_id': 7, 'task_id': 42, 'tab': 'customer',
                   'customer_visible': True, 'note': None, 'nested': {'skipped': 1}}


def run(job):
    job._run_job(commit=False)
    return job


class SurfaceCase(AiContactCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bob = new_test_user(cls.env, 'ai_bob', groups='base.group_user', name='Bob [Ops]',
                                email='bob@example.com')
        cls.team = cls.env['discuss.channel'].create({
            'name': 'Task chat', 'channel_type': 'group',
            'channel_member_ids': [Command.create({'partner_id': cls.internal.partner_id.id}),
                                   Command.create({'partner_id': cls.bob.partner_id.id})],
        })

    @contextmanager
    def surface(self, channel, contact, names=True, policy='author', info=None, scope=(False, False)):
        """Bind `contact` to `channel` the way a bridge module would (other channels unchanged)."""
        Channel = type(self.env['discuss.channel'])
        values = {
            '_woow_ai_channel_contact': contact.sudo(),
            '_woow_ai_history_names': names,
            '_woow_ai_supersede_policy': policy,
            '_woow_ai_surface_info': info if info is not None else {'type': 'test_surface', 'model': 'x.y',
                                                                     'res_id': channel.id},
            '_woow_ai_usage_scope': scope,
        }

        def bound(name):
            original = getattr(Channel, name)

            def method(ch, *args, **kwargs):
                return values[name] if ch.id == channel.id else original(ch, *args, **kwargs)
            return patch.object(Channel, name, autospec=True, side_effect=method)

        with ExitStack() as stack:
            for name in values:
                stack.enter_context(bound(name))
            yield

    def ask(self, channel, user, text):
        return channel.with_user(user).message_post(body=text, message_type='comment',
                                                    subtype_xmlid='mail.mt_comment')

    def due_all(self, channel):
        self.jobs(channel).write({'run_after': fields.Datetime.now() - timedelta(seconds=5)})
        self.env.flush_all()


@tagged('woow_ai_contact')
class TestSeveralPeople(SurfaceCase):

    def test_requester_is_the_author(self):
        with self.surface(self.team, self.contact, names=False, policy='channel'):
            self.ask(self.team, self.bob, '我是 Bob 的問題')
            job = self.jobs(self.team)
            self.assertEqual(len(job), 1)
            with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
                run(job)
        self.assertEqual(job.state, 'done', job.error)
        body = json.loads(post.call_args.kwargs['data'])
        # Iris is the member with the lowest id; the requester is Bob, who asked
        self.assertEqual(body['metadata']['odoo_user_id'], str(self.bob.id))
        self.assertIn('- name: Bob (Ops)', body['messages'][0]['content'])  # one line, no brackets
        self.assertNotIn('Internal Iris', body['messages'][0]['content'])
        # n8n: the same person in "user"
        with self.surface(self.team, self.n8n, names=False, policy='channel'):
            self.ask(self.team, self.internal, 'Iris now')
            with patch(BACKEND_POST, return_value=http_response(200, {'reply': 'ok'})) as post:
                run(self.jobs(self.team)[-1])
        self.assertEqual(json.loads(post.call_args.kwargs['data'])['user']['partner_id'], self.internal.partner_id.id)

    def test_default_messages_in_the_requesters_language(self):
        self.env['res.lang']._activate_lang('zh_TW')
        self.env['ir.module.module']._load_module_terms(['woow_ai_contact'], ['zh_TW'], overwrite=True)
        self.bob.lang = 'zh_TW'
        self.internal.lang = 'en_US'
        with self.surface(self.team, self.contact):
            self.ask(self.team, self.bob, 'q')
            job = self.jobs(self.team)
            with patch(BACKEND_POST, return_value=http_response(500)):
                run(job)
        self.assertEqual(job.state, 'failed')
        self.assertIn('抱歉', job.reply_message_id.body)

    def test_author_names_in_the_history(self):
        with self.surface(self.team, self.contact, names=True, policy='channel'):
            self.ask(self.team, self.internal, 'q1')
            with patch(BACKEND_POST, return_value=openai_ok('a1')):
                run(self.jobs(self.team))
            self.ask(self.team, self.bob, 'q2')
            with patch(BACKEND_POST, return_value=openai_ok('a2')) as post:
                run(self.jobs(self.team)[-1])
        messages = json.loads(post.call_args.kwargs['data'])['messages']
        # stable format "[<name>] <text>", brackets in names become parentheses; the AI's turns unprefixed
        self.assertEqual([(m['role'], m['content']) for m in messages[1:]], [
            ('user', '[Internal Iris] q1'), ('assistant', 'a1'), ('user', '[Bob (Ops)] q2')])
        # n8n: history, message, chatInput
        with self.surface(self.team, self.n8n, names=True, policy='channel'):
            self.ask(self.team, self.internal, 'q3')
            with patch(BACKEND_POST, return_value=http_response(200, {'reply': 'ok'})) as post:
                run(self.jobs(self.team)[-1])
        payload = json.loads(post.call_args.kwargs['data'])
        self.assertEqual(payload['message']['text'], '[Internal Iris] q3')
        self.assertEqual(payload['chatInput'], '[Internal Iris] q3')
        self.assertIn(('user', '[Bob (Ops)] q2'), [(h['role'], h['text']) for h in payload['history']])

    def test_names_off_by_default(self):
        self.assertFalse(self.team._woow_ai_history_names())
        self.assertEqual(self.team._woow_ai_supersede_policy(), 'channel')
        self.assertEqual(self.team._woow_ai_surface_info(), {'type': 'discuss'})
        self.assertEqual(self.team._woow_ai_usage_scope(), (False, False))
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'hello')
        with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
            run(self.jobs(chat))
        self.assertEqual(json.loads(post.call_args.kwargs['data'])['messages'][-1]['content'], 'hello')

    def test_channel_policy_newest_answers(self):
        with self.surface(self.team, self.contact, policy='channel'):
            self.ask(self.team, self.internal, 'Iris asks')
            self.ask(self.team, self.bob, 'Bob asks')
            iris_job, bob_job = self.jobs(self.team)
            self.due_all(self.team)
            self.assertEqual(self.Job._due_job_id(self.team.id), bob_job.id, 'the newest answers')
            with patch(BACKEND_POST, return_value=openai_ok('one answer')) as post:
                run(bob_job)
                run(iris_job)
        self.assertEqual(post.call_count, 1)
        self.assertEqual((bob_job.state, iris_job.state), ('done', 'skipped'))
        self.assertEqual(len(self.bot_messages(self.team)), 1)

    def test_author_policy_both_answered_oldest_first(self):
        with self.surface(self.team, self.contact, policy='author'):
            q1 = self.ask(self.team, self.internal, 'Iris asks')
            q2 = self.ask(self.team, self.bob, 'Bob asks')
            iris_job, bob_job = self.jobs(self.team)
            self.due_all(self.team)
            # oldest first; the channel's advisory lock still allows one at a time
            self.assertEqual(self.Job._due_job_id(self.team.id), iris_job.id)
            with patch(BACKEND_POST, return_value=openai_ok('answer for Iris')) as post:
                run(iris_job)
            self.assertEqual(iris_job.state, 'done', iris_job.error)
            first = json.loads(post.call_args.kwargs['data'])
            self.assertEqual(first['messages'][-1]['content'], '[Internal Iris] Iris asks')
            self.assertNotIn('Bob asks', json.dumps(first, ensure_ascii=False))
            self.assertEqual(first['metadata']['odoo_user_id'], str(self.internal.id))
            self.assertEqual(iris_job.context_message_id, q1.id)
            self.assertEqual(bob_job.state, 'pending', 'not superseded by another author')
            self.assertEqual(self.Job._due_job_id(self.team.id), bob_job.id)
            with patch(BACKEND_POST, return_value=openai_ok('answer for Bob')) as post:
                run(bob_job)
        self.assertEqual(bob_job.state, 'done', bob_job.error)
        second = json.loads(post.call_args.kwargs['data'])
        # up to Bob's question, with the answer Iris already got moved before it
        self.assertEqual([(m['role'], m['content']) for m in second['messages'][1:]], [
            ('user', '[Internal Iris] Iris asks'), ('assistant', 'answer for Iris'), ('user', '[Bob (Ops)] Bob asks')])
        self.assertEqual(second['metadata']['odoo_user_id'], str(self.bob.id))
        self.assertEqual(len(self.bot_messages(self.team)), 2)
        self.assertEqual(bob_job.context_message_id, q2.id, 'covered up to its question, not the later answer')
        self.assertFalse(self.Job._due_job_id(self.team.id))

    def test_author_policy_supersedes_the_same_author(self):
        with self.surface(self.team, self.contact, policy='author'):
            self.ask(self.team, self.internal, 'first')
            self.ask(self.team, self.internal, 'second')
            self.ask(self.team, self.bob, 'Bob')
            iris1, iris2, bob = self.jobs(self.team)
            self.due_all(self.team)
            with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
                for _i in range(4):
                    job_id = self.Job._due_job_id(self.team.id)
                    if not job_id:
                        break
                    run(self.Job.browse(job_id))
        self.assertEqual((iris1.state, iris2.state, bob.state), ('skipped', 'done', 'done'))
        self.assertEqual(post.call_count, 2)
        # Iris' quick messages: one answer with both of them
        first = json.loads(post.call_args_list[0].kwargs['data'])
        self.assertEqual([m['content'] for m in first['messages'][1:]],
                         ['[Internal Iris] first', '[Internal Iris] second'])
        # a newer message of the same author while the backend answers drops the answer
        with self.surface(self.team, self.contact, policy='author'):
            self.ask(self.team, self.bob, 'Bob again')
            job = self.jobs(self.team)[-1]

            def bob_writes_meanwhile(*args, **kwargs):
                self.ask(self.team, self.bob, 'Bob once more')
                return openai_ok('late')

            def iris_writes_meanwhile(*args, **kwargs):
                self.ask(self.team, self.internal, 'Iris meanwhile')
                return openai_ok('kept')

            with patch(BACKEND_POST, side_effect=bob_writes_meanwhile):
                run(job)
            self.assertEqual(job.state, 'skipped')
            job = self.jobs(self.team)[-1]
            with patch(BACKEND_POST, side_effect=iris_writes_meanwhile):
                run(job)
            self.assertEqual(job.state, 'done', 'another author does not supersede')

    def test_already_answered_by_the_same_author_only(self):
        with self.surface(self.team, self.contact, policy='author'):
            q1 = self.ask(self.team, self.internal, 'Iris')
            q2 = self.ask(self.team, self.bob, 'Bob')
            iris_job, bob_job = self.jobs(self.team)
            # Bob's job runs first (e.g. thread mode): Iris' question is in its context, but not answered for her
            with patch(BACKEND_POST, return_value=openai_ok('for Bob')):
                run(bob_job)
            self.assertEqual(bob_job.state, 'done')
            self.assertEqual(bob_job.context_message_id, q2.id)
            with patch(BACKEND_POST, return_value=openai_ok('for Iris')) as post:
                run(iris_job)
            self.assertEqual(iris_job.state, 'done')
            post.assert_called_once()
            # a duplicate job of Bob's question is answered already
            duplicate = self.Job._create_for_message(self.team, self.contact, q2)
            with patch(BACKEND_POST) as post:
                run(duplicate)
            post.assert_not_called()
            self.assertEqual(duplicate.state, 'done')

    def test_author_policy_keeps_the_question_in_a_short_history(self):
        self.contact.max_history = 3
        with self.surface(self.team, self.contact, names=False, policy='author'):
            self.ask(self.team, self.internal, 'a')
            self.ask(self.team, self.bob, 'b')
            iris_job, bob_job = self.jobs(self.team)
            with patch(BACKEND_POST, return_value=openai_ok('A1')):
                run(iris_job)
            for i in range(4):  # more answers to others than the history holds
                self.contact._post_text(self.team, 'push %s' % i)
            with patch(BACKEND_POST, return_value=openai_ok('B1')) as post:
                run(bob_job)
        turns = [(m['role'], m['content']) for m in json.loads(post.call_args.kwargs['data'])['messages'][1:]]
        # at most 3 messages: the 2 up to Bob's question, 1 later answer (moved before it)
        self.assertEqual(turns, [('user', 'a'), ('assistant', 'push 3'), ('user', 'b')])

    def test_late_question_not_taken_for_answered(self):
        """Policy "author": a reply covers its own question, not the later messages of others
        (its context only adds the assistant's later answers)."""
        with self.surface(self.team, self.contact, policy='author'):
            self.ask(self.team, self.internal, 'Iris q1')
            self.ask(self.team, self.bob, 'Bob q2')
            iris_job, bob_job = self.jobs(self.team)
            # a message of Bob that got no job (e.g. posted while a bridge paused the AI)
            late = self.env['mail.message'].create({
                'model': 'discuss.channel', 'res_id': self.team.id, 'message_type': 'comment',
                'subtype_id': self.env.ref('mail.mt_comment').id, 'body': 'Bob later',
                'author_id': self.bob.partner_id.id})
            with patch(BACKEND_POST, return_value=openai_ok('for Iris')):
                run(iris_job)
            with patch(BACKEND_POST, return_value=openai_ok('for Bob')) as post:
                run(bob_job)
            self.assertNotIn('Bob later', json.dumps(json.loads(post.call_args.kwargs['data']), ensure_ascii=False))
            # its job comes later (e.g. a resume): answered, not "already answered"
            job = self.Job._create_for_message(self.team, self.contact, late)
            with patch(BACKEND_POST, return_value=openai_ok('late answer')) as post:
                run(job)
            post.assert_called_once()
            self.assertEqual(job.state, 'done', job.error)
            self.assertIn('late answer', job.reply_message_id.body)

    def test_dispatcher_does_not_wait_for_another_authors_debounce(self):
        with self.surface(self.team, self.contact, policy='author'):
            self.ask(self.team, self.internal, 'Iris asks')
            self.ask(self.team, self.bob, 'Bob asks')
            iris_job, bob_job = self.jobs(self.team)
            # Iris' question is due, Bob's (newer) is still in its debounce or deferred
            iris_job.write({'run_after': fields.Datetime.now() - timedelta(seconds=5)})
            bob_job.write({'run_after': fields.Datetime.now() + timedelta(seconds=60)})
            self.env.flush_all()
            channels, _next_due = self.Job._dispatch_candidates(limit=10)
            self.assertIn(self.team.id, channels)
            self.assertEqual(self.Job._due_job_id(self.team.id), iris_job.id)
        with self.surface(self.team, self.contact, policy='channel'):
            # the default policy waits for the newest message (it answers both)
            channels, next_due = self.Job._dispatch_candidates(limit=10)
            self.assertNotIn(self.team.id, channels)
            self.assertTrue(50 < next_due <= 60)

    def test_names_never_carry_an_email_address(self):
        Message = self.env['mail.message']
        common = {'model': 'discuss.channel', 'res_id': self.team.id, 'message_type': 'email', 'author_id': False,
                  'subtype_id': self.env.ref('mail.mt_comment').id}
        Message.create(dict(common, body='from a known sender', email_from='"Jane Doe" <jane@example.com>'))
        Message.create(dict(common, body='from an address only', email_from='bare@example.com'))
        Message.create(dict(common, body='from an address as name', email_from='"x@example.com" <x@example.com>'))
        with self.surface(self.team, self.contact, names=True, policy='channel'):
            self.ask(self.team, self.bob, 'q')
            with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
                run(self.jobs(self.team))
        body = json.loads(post.call_args.kwargs['data'])
        turns = [m['content'] for m in body['messages'][1:]]
        self.assertEqual(turns[:3], ['[Jane Doe] from a known sender', 'from an address only',
                                     'from an address as name'])
        self.assertNotIn('@example.com', json.dumps(body['messages'], ensure_ascii=False))

    def test_next_pending_job_follows_the_policy(self):
        with self.surface(self.team, self.contact, policy='author'):
            self.ask(self.team, self.internal, 'a')
            self.ask(self.team, self.bob, 'b')
            first, second = self.jobs(self.team)
            self.assertEqual(self.Job._next_pending_job_id(self.team.id), first.id)
        with self.surface(self.team, self.contact, policy='channel'):
            self.assertEqual(self.Job._next_pending_job_id(self.team.id), second.id)


@tagged('woow_ai_contact')
class TestSurfaceInfo(SurfaceCase):

    def test_discuss_direct_chat_surface(self):
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'hi')
        with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
            run(self.jobs(chat))
        metadata = json.loads(post.call_args.kwargs['data'])['metadata']
        self.assertEqual(metadata['surface_type'], 'discuss')
        self.assertTrue(all(isinstance(k, str) and isinstance(v, str) for k, v in metadata.items()))
        self.assertEqual(list(metadata)[:2], ['session_id', 'surface_type'])
        chat2 = self.chat(self.portal, self.n8n)
        self.post(chat2, self.portal, 'hi')
        with patch(BACKEND_POST, return_value=http_response(200, {'reply': 'ok'})) as post:
            run(self.jobs(chat2))
        self.assertEqual(json.loads(post.call_args.kwargs['data'])['surface'], {'type': 'discuss'})
        log = self.env['woow.ai.call.log'].search([('channel_id', '=', chat2.id)])
        self.assertEqual((log.surface_type, log.connection_id), ('discuss', self.n8n_connection))

    def test_project_like_surface(self):
        with self.surface(self.team, self.contact, info=PROJECT_SURFACE, scope=('res.partner', self.bob.partner_id.id)):
            self.ask(self.team, self.bob, 'q')
            with patch(BACKEND_POST, return_value=openai_ok('ok')) as post:
                run(self.jobs(self.team))
        metadata = json.loads(post.call_args.kwargs['data'])['metadata']
        expected = {'surface_type': 'project_task', 'surface_project_id': '7', 'surface_task_id': '42',
                    'surface_tab': 'customer', 'surface_customer_visible': 'true'}
        self.assertEqual({k: v for k, v in metadata.items() if k.startswith('surface_')}, expected)
        self.assertTrue(all(isinstance(v, str) for v in metadata.values()))
        log = self.env['woow.ai.call.log'].search([('channel_id', '=', self.team.id)])
        self.assertEqual((log.surface_type, log.scope_model, log.scope_res_id),
                         ('project_task', 'res.partner', self.bob.partner_id.id))
        with self.surface(self.team, self.n8n, info=PROJECT_SURFACE):
            self.ask(self.team, self.bob, 'q2')
            with patch(BACKEND_POST, return_value=http_response(200, {'reply': 'ok'})) as post:
                run(self.jobs(self.team)[-1])
        self.assertEqual(json.loads(post.call_args.kwargs['data'])['surface'], PROJECT_SURFACE)

    def test_metadata_limits_keep_the_surface(self):
        identity = {'k%02d' % i: 'v%s' % i for i in range(30)}
        surface = {'type': 'big', 'long': 'x' * 600, 'flag': False, 'none': None, 'empty': ''}
        metadata = self.env['woow.ai.contact']._openai_metadata('sid', identity, surface=surface)
        self.assertEqual(len(metadata), ai_contact_backend.METADATA_MAX_KEYS)
        self.assertEqual(metadata['surface_type'], 'big')
        self.assertEqual(len(metadata['surface_long']), ai_contact_backend.METADATA_MAX_VALUE)
        self.assertEqual(metadata['surface_flag'], 'false')
        self.assertNotIn('surface_none', metadata)
        self.assertNotIn('surface_empty', metadata)
        self.assertEqual(list(metadata)[:4], ['session_id', 'surface_type', 'surface_long', 'surface_flag'])


@tagged('woow_ai_contact')
class TestUsageMonth(SurfaceCase):

    def rows(self, contact=None):
        return self.env['woow.ai.usage.month'].search([('contact_id', '=', (contact or self.contact).id)])

    def answer(self, contact, response, user=None, text='q'):
        user = user or self.internal
        chat = self.chat(user, contact)
        self.post(chat, user, text)
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=response) as post:
            run(job)
        return job, post

    def test_replies_counted_in_the_month(self):
        usage = {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120}
        self.answer(self.contact, openai_ok('a', usage=usage))
        self.answer(self.contact, openai_ok('b', usage=usage), user=self.portal)
        row = self.rows()
        self.assertEqual(len(row), 1, 'same assistant, connection, surface and month: one row')
        self.assertEqual((row.replies_ok, row.replies_failed, row.prompt_tokens, row.completion_tokens,
                          row.total_tokens), (2, 0, 200, 40, 240))
        self.assertEqual(row.connection_id, self.connection)
        self.assertEqual(row.surface_type, 'discuss')
        self.assertEqual(row.month, fields.Datetime.now().date().replace(day=1))  # UTC month
        self.assertFalse(row.scope_model)
        # n8n reports no tokens: 0, never an estimate
        self.answer(self.n8n, http_response(200, {'reply': 'ok'}))
        n8n_row = self.rows(self.n8n)
        self.assertEqual((n8n_row.replies_ok, n8n_row.prompt_tokens, n8n_row.completion_tokens), (1, 0, 0))

    def test_failed_skipped_and_superseded(self):
        job, _post = self.answer(self.contact, http_response(500))
        self.assertEqual(job.state, 'failed')
        self.assertEqual((self.rows().replies_ok, self.rows().replies_failed), (0, 1))
        # n8n "skip": no reply, not counted
        job, _post = self.answer(self.n8n, http_response(200, {'skip': True}))
        self.assertEqual(job.state, 'done')
        self.assertFalse(self.rows(self.n8n))
        # superseded (a newer message): not counted
        chat = self.chat(self.portal)
        self.post(chat, self.portal, '1')
        self.post(chat, self.portal, '2')
        first, second = self.jobs(chat)
        with patch(BACKEND_POST, return_value=openai_ok('one')):
            run(first)
            run(second)
        self.assertEqual((first.state, second.state), ('skipped', 'done'))
        self.assertEqual((self.rows().replies_ok, self.rows().replies_failed), (1, 1))

    def test_scope_and_surface_from_the_surface(self):
        with self.surface(self.team, self.contact, info=PROJECT_SURFACE, scope=('res.partner', self.bob.partner_id.id)):
            self.ask(self.team, self.bob, 'q')
            with patch(BACKEND_POST, return_value=openai_ok('ok')):
                run(self.jobs(self.team))
        row = self.rows().filtered(lambda r: r.scope_model)
        self.assertEqual((row.surface_type, row.scope_model, row.scope_res_id, row.replies_ok),
                         ('project_task', 'res.partner', self.bob.partner_id.id, 1))
        self.assertEqual(row.scope_name, self.bob.partner_id.display_name)

    def test_kept_when_logs_are_cleaned(self):
        self.answer(self.contact, openai_ok('a'))
        row = self.rows()
        old = fields.Datetime.now() - timedelta(days=400)
        self.env.cr.execute("UPDATE woow_ai_call_log SET create_date = %s", (old,))
        self.env.cr.execute("UPDATE woow_ai_usage_month SET create_date = %s, write_date = %s", (old, old))
        self.env.invalidate_all()
        self.env['woow.ai.call.log']._cleanup_old_logs()
        self.assertFalse(self.env['woow.ai.call.log'].search([('contact_id', '=', self.contact.id)]))
        self.assertTrue(row.exists())
        # an assistant with usage is archived, not deleted
        with mute_logger('odoo.sql_db'), self.assertRaises(Exception), self.env.cr.savepoint():
            self.contact.unlink()

    def test_administrators_read_only(self):
        self.answer(self.contact, openai_ok('a'))
        row = self.rows()
        admin = new_test_user(self.env, 'ai_usage_admin', groups='base.group_user,base.group_system')
        self.assertEqual(row.with_user(admin).read(['replies_ok'])[0]['replies_ok'], 1)
        for operation in (lambda r: r.write({'replies_ok': 99}), lambda r: r.unlink(),
                          lambda r: r.create({'contact_id': self.contact.id, 'connection_id': self.connection.id,
                                              'month': fields.Date.today()})):
            with self.assertRaises(AccessError):
                operation(row.with_user(admin))
        with self.assertRaises(AccessError):
            row.with_user(self.internal).read(['replies_ok'])

    def test_usage_counts_the_connection_that_was_called(self):
        job, _post = self.answer(self.contact, openai_ok('a'))
        call_log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
        self.assertEqual(call_log.connection_id, self.connection)
        other = self.env['woow.ai.connection'].create({'name': 'Other', 'endpoint_url': 'https://other.example.com/v1'})
        self.contact.connection_id = other  # changed after the call
        job._record_usage(True, call_log)
        rows = self.rows()
        self.assertEqual(rows.connection_id, self.connection)
        self.assertEqual(rows.replies_ok, 2)

    def test_usage_failure_never_undoes_the_reply(self):
        with patch.object(type(self.env['woow.ai.usage.month']), '_add', side_effect=RuntimeError('boom')), \
                mute_logger('odoo.addons.woow_ai_contact.models.ai_job'):
            job, _post = self.answer(self.contact, openai_ok('still posted'))
        self.assertEqual(job.state, 'done', job.error)
        self.assertIn('still posted', job.reply_message_id.body)


@tagged('woow_ai_contact')
class TestAssistantWithoutDirectChats(SurfaceCase):
    """A project-only assistant: no direct chats, archived bot partner, still
    answering in a channel a surface binds it to (members read its messages)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = [cls.env.ref('base.group_user').id, cls.env.ref('base.group_portal').id]
        cls.project_ai = make_contact(cls.env, cls.connection, name='Project AI', discuss_direct_chat=False,
                                      allowed_group_ids=[Command.set(groups)])
        cls.bot = cls.project_ai.partner_id
        cls.customer = new_test_user(cls.env, 'ai_customer', groups='base.group_portal', name='Customer Carl')
        cls.portal_room = cls.env['discuss.channel'].create({'name': 'Customer tab', 'channel_type': 'group'})
        cls.portal_room.add_members(partner_ids=(cls.internal.partner_id | cls.customer.partner_id | cls.bot).ids,
                                    post_joined_message=False)

    def test_archived_bot_posts_and_is_read(self):
        self.assertFalse(self.bot.with_context(active_test=False).active)
        self.assertIn(self.bot, self.portal_room.channel_member_ids.partner_id)
        Member = type(self.env['discuss.channel.member'])
        with self.surface(self.portal_room, self.project_ai, names=True, policy='author'), \
                patch.object(Member, '_notify_typing', autospec=True) as typing:
            self.ask(self.portal_room, self.customer, '請問進度？')
            job = self.jobs(self.portal_room)
            self.assertEqual(len(job), 1)
            with patch(BACKEND_POST, return_value=openai_ok('本週完成。')) as post:
                run(job)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer %s' % TEST_KEY)
        reply = job.reply_message_id
        self.assertEqual(reply.author_id, self.bot)
        self.assertEqual([c.args[0].partner_id for c in typing.call_args_list], [self.bot, self.bot])
        # every member reads the reply and its author (Odoo reads authors with sudo), the portal customer too
        for user in (self.internal, self.customer):
            messages = self.env['mail.message'].with_user(user).search(
                [('model', '=', 'discuss.channel'), ('res_id', '=', self.portal_room.id)])
            self.assertIn(reply, messages)
            data = Store(messages.with_user(user)).get_result()
            message = next(m for m in data['mail.message'] if m['id'] == reply.id)
            self.assertEqual(message['author'], {'id': self.bot.id, 'type': 'partner'})
            partner = next(p for p in data['res.partner'] if p['id'] == self.bot.id)
            self.assertEqual(partner['name'], 'Project AI')
            self.assertTrue(partner.get('avatar_128_access_token'), 'the avatar is readable by members')
        # an archived bot is no recipient and no mention suggestion: nothing else changes for people
        found = self.env['res.partner'].with_user(self.internal).get_mention_suggestions_from_channel(
            self.portal_room.id, 'Project')
        self.assertNotIn(self.bot.id, [p['id'] for p in found.get('res.partner', [])])

    def test_no_reply_without_a_surface(self):
        # without a bridge binding it, a group channel never triggers the AI
        self.ask(self.portal_room, self.customer, 'hello?')
        self.assertFalse(self.jobs(self.portal_room))
