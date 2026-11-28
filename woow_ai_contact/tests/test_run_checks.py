# -*- coding: utf-8 -*-
"""18.0.2.2.0: a queued reply checks again when it runs, and once more before it posts the answer.

The trigger's conditions (``discuss.channel._woow_ai_blocked_reason``) can change while a job waits for
a free slot or for the backend: an administrator makes the connection not ready, moves the assistant to
another connection, or stops sharing the assistant with the person who asked. Then there is no backend
call (or no answer): the person gets the blocked notice once, or nothing when no longer allowed."""

from unittest.mock import patch

from odoo import Command
from odoo.tests.common import tagged

from .common import BACKEND_POST, BACKEND_SLEEP, TEST_KEY, AiContactCase, http_response, make_contact, openai_ok


def run(job):
    job._run_job(commit=False)
    return job


@tagged('woow_ai_contact')
class TestRunChecks(AiContactCase):

    def queued(self, user=None, contact=None, text='請問營業時間？'):
        user = user or self.internal
        chat = self.chat(user, contact)
        self.post(chat, user, text)
        job = self.jobs(chat)[-1:]
        self.assertEqual(job.state, 'pending')
        return chat, job

    def notices(self, chat, contact=None):
        return self.bot_messages(chat, contact).filtered(lambda message: message.message_type == 'notification')

    def answers(self, chat, contact=None, text='答案'):
        return self.bot_messages(chat, contact).filtered(
            lambda message: message.message_type == 'comment' and text in (message.body or ''))

    def test_connection_not_ready_when_the_job_runs(self):
        chat, job = self.queued()
        self.connection.model = False  # an administrator emptied the model meanwhile: not ready
        with patch(BACKEND_POST) as post:
            run(job)
        post.assert_not_called()
        self.assertEqual((job.state, job.error), ('skipped', 'the AI cannot answer now (not_ready)'))
        self.assertEqual(len(self.notices(chat)), 1)
        self.assertIn('cannot answer right now', self.notices(chat).body)
        # the same blocked period: a new message gets no job and no second notice
        self.post(chat, self.internal, '還在嗎？')
        self.assertEqual(len(self.jobs(chat)), 1)
        self.assertEqual(len(self.notices(chat)), 1)

    def test_assistant_moved_to_a_connection_that_is_not_ready(self):
        chat, job = self.queued()
        without_key = self.env['woow.ai.connection'].create({
            'name': 'Without key', 'backend_type': 'openai', 'endpoint_url': 'https://llm.example.com/v1',
            'model': 'test-model'})
        self.assertEqual(without_key.readiness, 'blocked')
        self.contact.connection_id = without_key
        with patch(BACKEND_POST) as post:
            run(job)
        post.assert_not_called()
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(len(self.notices(chat)), 1)

    def test_person_no_longer_allowed_when_the_job_runs(self):
        advisor = make_contact(self.env, name='Shared Advisor', backend_type='openai',
                               endpoint_url='https://llm.example.com/v1', api_key=TEST_KEY, model='test-model',
                               shared_user_ids=[Command.link(self.portal.id)])
        chat, job = self.queued(self.portal, advisor)
        advisor.shared_user_ids = [Command.unlink(self.portal.id)]
        with patch(BACKEND_POST) as post:
            run(job)
        post.assert_not_called()
        self.assertEqual((job.state, job.error),
                         ('skipped', 'the person who asked may no longer use this AI assistant'))
        self.assertFalse(self.notices(chat, advisor), 'no notice for a person who may not use the assistant')

    def test_blocked_while_the_backend_answers(self):
        chat, job = self.queued()

        def answer(*args, **kwargs):
            self.connection.model = False  # an administrator changed the connection during the call
            return openai_ok('答案')

        with patch(BACKEND_POST, side_effect=answer) as post:
            run(job)
        post.assert_called_once()
        self.assertEqual(job.state, 'skipped')
        self.assertFalse(self.answers(chat), 'the answer is not posted')
        self.assertEqual(len(self.notices(chat)), 1)

    def test_blocked_while_the_request_is_built(self):
        chat, job = self.queued()
        Contact = type(self.contact)
        build = Contact._build_request

        def build_then_change(contact, *args, **kwargs):
            request = build(contact, *args, **kwargs)
            self.connection.model = False  # saved by an administrator between the job's check and the send
            return request

        with patch.object(Contact, '_build_request', build_then_change), patch(BACKEND_POST) as post:
            run(job)
        post.assert_not_called()
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(len(self.notices(chat)), 1)

    def test_blocked_before_a_retry(self):
        chat, job = self.queued()

        def busy_then_change(*args, **kwargs):
            self.connection.model = False  # saved by an administrator while the call waits for its retry
            return http_response(503, {'error': 'busy'})

        with patch(BACKEND_POST, side_effect=busy_then_change) as post, patch(BACKEND_SLEEP):
            run(job)
        self.assertEqual(post.call_count, 1, 'not sent again')
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(len(self.notices(chat)), 1)

    def busy_then(self, change):
        """The first answer is HTTP 503; ``change()`` happens during the wait before the retry."""
        chat, job = self.queued()

        def wait(seconds):
            change(chat)

        with patch(BACKEND_POST, return_value=http_response(503, {'error': 'busy'})) as post, \
                patch(BACKEND_SLEEP, side_effect=wait):
            run(job)
        return chat, job, post

    def test_person_no_longer_allowed_before_a_retry(self):
        # the checks before a retry are those before a fallback request (contract v1.3, 3.7 "as before a retry")
        def unshare(chat):
            self.contact.allowed_group_ids = self.env.ref('base.group_portal')
        chat, job, post = self.busy_then(unshare)
        self.assertEqual(post.call_count, 1, 'not sent again')
        self.assertEqual(job.state, 'skipped')
        self.assertFalse(self.notices(chat), 'no notice for a person who may not use the assistant')

    def test_newer_message_before_a_retry(self):
        chat, job, post = self.busy_then(lambda chat: self.post(chat, self.internal, '還有一個問題'))
        self.assertEqual(post.call_count, 1, 'not sent again: the newest job answers')
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(self.jobs(chat)[-1].state, 'pending')

    def test_ready_connection_still_answers(self):
        chat, job = self.queued()
        with patch(BACKEND_POST, return_value=openai_ok('答案')):
            run(job)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(len(self.answers(chat)), 1)
        self.assertFalse(self.notices(chat))
