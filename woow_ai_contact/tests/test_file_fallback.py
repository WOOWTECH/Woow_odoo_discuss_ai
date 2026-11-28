# -*- coding: utf-8 -*-
"""LiteLLM: a model that cannot read a file (contract v1.3, 3.7; check 15 covers one case). A PDF refused by the
model or the route LiteLLM picks (HTTP 500) used to break the chat: every later turn sent it again (documents of
the last 5 user messages, images of the last 3) and failed too, so the person only got the error message.

When a request with file parts gets HTTP 400, 413, 415, 422 or 500, the turn is sent again at once without the
files of the earlier messages, then without any file; a file left out becomes its [附件] line and the note; every
request has its own call log; the conversation remembers the files left out of the request that succeeded."""

import itertools
import json
import time
from datetime import datetime, timezone
from unittest.mock import patch

from odoo.tests.common import new_test_user, tagged

from odoo.addons.woow_ai_contact.models import ai_contact_backend
from odoo.addons.woow_ai_contact.models.ai_contact_backend import FILE_FALLBACK_NOTE

from .common import (BACKEND_POST, BACKEND_SLEEP, TINY_PDF, TINY_PNG, AiContactCase, clear_company_time_zone,
                     http_response, openai_ok,
                     sse_event, sse_response, delta)

BACKEND = 'odoo.addons.woow_ai_contact.models.ai_contact_backend'
BACKEND_TIME = BACKEND + '.time.time'
CLOCK = BACKEND + '.utc_now'
ANSWER = '看過了，這是答案。'
_people = itertools.count(1)


def file_parts(payload):
    return [part for turn in payload['messages'][1:] if isinstance(turn['content'], list)
            for part in turn['content'] if part.get('type') in ('image_url', 'file')]


def turn_text(turn):
    content = turn['content']
    if isinstance(content, list):
        return '\n'.join(part.get('text') or '' for part in content if part.get('type') == 'text')
    return content


def note(name):
    return '[附件說明] %s：%s' % (name, FILE_FALLBACK_NOTE)


class Backend:
    """A mocked LiteLLM that refuses (``status``) every request carrying one of the ``refused`` file names
    (all file parts when None), and answers the others; it keeps every request body."""

    def __init__(self, status=400, refused=None, stream=False):
        self.status, self.refused, self.stream = status, refused, stream
        self.sent = []

    def names(self, payload):
        names = []
        for part in file_parts(payload):
            if part['type'] == 'file':
                names.append(part['file']['filename'])
            else:
                names.append('image')
        return names

    def __call__(self, *args, **kwargs):
        payload = json.loads(kwargs['data'])
        self.sent.append(payload)
        names = self.names(payload)
        if names and (self.refused is None or set(names) & set(self.refused)):
            return http_response(self.status, {'error': {'message': 'the model cannot read this file'}})
        if self.stream:
            return sse_response([sse_event(delta(ANSWER)), sse_event(delta(None, finish_reason='stop')),
                                 'data: [DONE]\n\n'])
        return openai_ok(ANSWER)


@tagged('woow_ai_contact')
class TestFileFallback(AiContactCase):

    def setUp(self):
        super().setUp()
        self.connection.openai_stream = False

    # --- helpers ---

    def fresh_chat(self):
        """A new internal user's direct chat with the LiteLLM assistant (one chat per person and assistant)."""
        self.person = new_test_user(self.env, 'fallback_person_%s' % next(_people), groups='base.group_user',
                                    name='Fallback Person')
        return self.chat(self.person)

    def earlier_image(self, name='menu.png'):
        """A new chat where the person sent an image, and the assistant answered it."""
        chat = self.fresh_chat()
        image = self.attachment(chat, self.person, name=name, raw=TINY_PNG)
        self.post(chat, self.person, '請看這張圖', attachments=image)
        self.contact._post_text(chat, '收到圖片。')
        return chat, image

    def ask(self, chat, backend, text='請問營業時間？', attachments=None):
        """The person asks; the newest job runs once against ``backend``. Returns the job."""
        self.post(chat, self.person, text, attachments=attachments)
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, side_effect=backend), patch(BACKEND_SLEEP) as sleep:
            job._run_job(commit=False)
        self.assertFalse(sleep.called, 'the fallback never waits')
        return job

    def logs(self, chat):
        return self.env['woow.ai.call.log'].search([('channel_id', '=', chat.id)], order='id')

    def user_texts(self, payload):
        return [turn_text(turn) for turn in payload['messages'][1:] if turn['role'] == 'user']

    def answers(self, chat):
        return self.bot_messages(chat).filtered(lambda message: ANSWER in str(message.body))

    # --- the statuses ---

    def test_each_status_sends_the_turn_again_without_the_earlier_file(self):
        for status in (400, 413, 415, 422, 500):
            with self.subTest(status=status):
                chat, image = self.earlier_image()
                backend = Backend(status)
                job = self.ask(chat, backend)
                self.assertEqual(len(backend.sent), 2, 'with the image, then at once without it')
                self.assertTrue(file_parts(backend.sent[0]))
                self.assertFalse(file_parts(backend.sent[1]))
                earlier = [text for text in self.user_texts(backend.sent[1]) if '請看這張圖' in text][-1]
                self.assertIn('[附件] menu.png（image/png，', earlier)
                self.assertIn('/woow_ai/attachment/%s/' % image.id, earlier, 'its signed link')
                self.assertIn(note('menu.png'), earlier)
                self.assertLess(earlier.index('[附件] menu.png'), earlier.index(note('menu.png')),
                                'the note follows the line')
                self.assertEqual(job.state, 'done', job.error)
                self.assertEqual(len(self.answers(chat)), 1)
                logs = self.logs(chat)
                self.assertEqual([(log.status, log.http_status) for log in logs],
                                 [('http_error', status), ('ok', 200)], 'one call log per request')
                self.assertEqual(job.link_only_attachments, str(image.id))

    def test_other_statuses_do_not_fall_back(self):
        for status in (401, 404, 502, 504):
            with self.subTest(status=status):
                chat, _image = self.earlier_image()
                backend = Backend(status)
                job = self.ask(chat, backend)
                self.assertEqual(len(backend.sent), 1, 'handled as before: no second request')
                self.assertEqual(job.state, 'failed')
                self.assertEqual([(log.status, log.http_status) for log in self.logs(chat)],
                                 [('http_error', status)])
                self.assertFalse(job.link_only_attachments)

    def test_exhausted_429_and_503_do_not_fall_back(self):
        self.connection.max_retries = 1
        for status in (429, 503):
            with self.subTest(status=status):
                chat, _image = self.earlier_image()
                backend = Backend(status)
                self.post(chat, self.person, '請問營業時間？')
                job = self.jobs(chat)[-1]
                with patch(BACKEND_POST, side_effect=backend), patch(BACKEND_SLEEP) as sleep:
                    job._run_job(commit=False)
                self.assertEqual(len(backend.sent), 2, 'the retry of 3.3, then nothing more')
                self.assertEqual([call.args[0] for call in sleep.call_args_list], [3])
                self.assertTrue(all(file_parts(payload) for payload in backend.sent), 'a retry keeps the files')
                self.assertEqual(job.state, 'failed')

    def test_retry_then_refused_falls_back(self):
        # 3.3 first (HTTP 503 is retried after 3 s), then the refusal of the file: the fallback, at once
        chat, _image = self.earlier_image()
        answers = [http_response(503, {'error': 'busy'}), http_response(400, {'error': 'file'}), openai_ok(ANSWER)]
        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, side_effect=answers) as post, patch(BACKEND_SLEEP) as sleep:
            job._run_job(commit=False)
        self.assertEqual(post.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3], 'the 3.3 wait only')
        self.assertFalse(file_parts(json.loads(post.call_args_list[2].kwargs['data'])))
        self.assertEqual(job.state, 'done', job.error)

    def test_request_without_files_never_falls_back(self):
        chat = self.fresh_chat()
        self.post(chat, self.person, '只有文字')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(400, {'error': 'bad'})) as post:
            job._run_job(commit=False)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(job.state, 'failed')
        # link mode: documents are links already, nothing to leave out
        self.connection.document_mode = 'link'
        chat = self.fresh_chat()
        pdf = self.attachment(chat, self.person, name='spec.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '規格', attachments=pdf)
        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(400, {'error': 'bad'})) as post:
            job._run_job(commit=False)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(job.state, 'failed')

    def test_n8n_is_unchanged(self):
        chat = self.chat(self.portal, self.n8n)
        image = self.attachment(chat, self.portal, name='menu.png', raw=TINY_PNG)
        self.post(chat, self.portal, '請看這張圖', attachments=image)
        self.post(chat, self.portal, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(400, {'error': 'bad'})) as post:
            job._run_job(commit=False)
        self.assertEqual(post.call_count, 1, 'n8n gets links (ATT): no fallback')
        self.assertEqual(job.state, 'failed')

    # --- documents, and the message being answered ---

    def test_documents_in_file_mode(self):
        self.assertEqual(self.connection.document_mode, 'file')
        chat = self.fresh_chat()
        pdf = self.attachment(chat, self.person, name='規格.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '這份規格', attachments=pdf)
        backend = Backend(500)
        job = self.ask(chat, backend)
        self.assertEqual(len(backend.sent), 2)
        self.assertEqual([part['file']['filename'] for part in file_parts(backend.sent[0])], ['規格.pdf'])
        self.assertFalse(file_parts(backend.sent[1]))
        earlier = [text for text in self.user_texts(backend.sent[1]) if '這份規格' in text][-1]
        self.assertIn('[附件] 規格.pdf（application/pdf，', earlier)
        self.assertIn('/woow_ai/attachment/%s/' % pdf.id, earlier)
        self.assertNotIn('檔案已附在這則訊息', earlier, 'the file is no longer in the message')
        self.assertIn(note('規格.pdf'), earlier)
        self.assertEqual(job.state, 'done', job.error)

    def test_only_the_earlier_file_left_out_when_that_is_enough(self):
        chat = self.fresh_chat()
        pdf = self.attachment(chat, self.person, name='壞檔.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '這份規格', attachments=pdf)
        image = self.attachment(chat, self.person, name='new.png', raw=TINY_PNG)
        backend = Backend(400, refused=['壞檔.pdf'])
        job = self.ask(chat, backend, text='這張圖呢？', attachments=image)
        self.assertEqual(len(backend.sent), 2)
        self.assertEqual(backend.names(backend.sent[1]), ['image'], 'the current message keeps its image')
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(job.link_only_attachments, str(pdf.id), 'only what was left out is remembered')

    def test_the_current_file_refused_too(self):
        # step 2: refused again while the message being answered still has a file part: sent without any file
        chat = self.fresh_chat()
        pdf = self.attachment(chat, self.person, name='規格.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '這份規格', attachments=pdf)
        image = self.attachment(chat, self.person, name='new.png', raw=TINY_PNG)
        backend = Backend(422)
        job = self.ask(chat, backend, text='這張圖呢？', attachments=image)
        self.assertEqual([len(file_parts(payload)) for payload in backend.sent], [2, 1, 0])
        self.assertEqual(backend.names(backend.sent[1]), ['image'], 'first only the earlier message\'s file')
        last = self.user_texts(backend.sent[2])
        self.assertIn(note('規格.pdf'), [text for text in last if '這份規格' in text][-1])
        current = [text for text in last if '這張圖呢？' in text][-1]
        self.assertIn('[附件] new.png（image/png，', current)
        self.assertIn(note('new.png'), current)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual([log.status for log in self.logs(chat)], ['http_error', 'http_error', 'ok'])
        self.assertEqual(job.link_only_attachments, ','.join(str(i) for i in sorted((pdf | image).ids)))

    def test_only_the_current_message_has_a_file(self):
        # no earlier file part: the second request is the one without any file (never the same request twice)
        chat = self.fresh_chat()
        image = self.attachment(chat, self.person, name='new.png', raw=TINY_PNG)
        backend = Backend(400)
        job = self.ask(chat, backend, text='這張圖呢？', attachments=image)
        self.assertEqual([len(file_parts(payload)) for payload in backend.sent], [1, 0])
        self.assertEqual(job.state, 'done', job.error)

    def test_no_success_fails_as_before_and_remembers_nothing(self):
        chat, _image = self.earlier_image()
        image = self.attachment(chat, self.person, name='new.png', raw=TINY_PNG)
        answers = [http_response(400, {'error': 'file'}), http_response(400, {'error': 'file'}),
                   http_response(500, {'error': 'down'})]
        self.post(chat, self.person, '這張圖呢？', attachments=image)
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, side_effect=answers) as post, patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        self.assertEqual(post.call_count, 3)
        self.assertEqual(job.state, 'failed')
        self.assertEqual(job.error, 'HTTP 500')
        self.assertIn('Sorry, I cannot answer right now.', str(job.reply_message_id.body), 'the error message')
        self.assertFalse(job.link_only_attachments, 'nothing proved the files unreadable')
        self.assertEqual(len(self.logs(chat)), 3)

    def test_streamed(self):
        self.connection.openai_stream = True
        chat, _image = self.earlier_image()
        backend = Backend(400, stream=True)
        job = self.ask(chat, backend)
        self.assertEqual(len(backend.sent), 2)
        self.assertTrue(backend.sent[1]['stream'])
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(len(self.answers(chat)), 1)

    # --- bounds: the deadline, the gate ---

    def test_the_deadline_stops_the_fallback(self):
        chat, _image = self.earlier_image()
        real = time.time
        shift = [0.0]

        def late_refusal(*args, **kwargs):
            shift[0] = 301.0  # the refusal came after the answer's deadline (timeout 300 s)
            return http_response(400, {'error': 'file'})

        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_TIME, side_effect=lambda: real() + shift[0]), \
                patch(BACKEND_POST, side_effect=late_refusal) as post, patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        self.assertEqual(post.call_count, 1, 'no request after the deadline')
        self.assertEqual(job.state, 'failed')
        self.assertEqual([(log.status, log.http_status) for log in self.logs(chat)], [('http_error', 400)])

    def test_less_than_a_second_left(self):
        # contract v1.3, 3.7: a fallback request is never started with less than one second left: no request,
        # no call log, and the job error stays the refusal
        for left in (0.5, 0.999):
            with self.subTest(left=left):
                chat, _image = self.earlier_image()
                real = time.time
                shift = [0.0]

                def late_refusal(*args, **kwargs):
                    shift[0] = 300.0 - left
                    return http_response(415, {'error': 'file'})

                self.post(chat, self.person, '請問營業時間？')
                job = self.jobs(chat)[-1]
                with patch(BACKEND_TIME, side_effect=lambda: real() + shift[0]), \
                        patch(BACKEND_POST, side_effect=late_refusal) as post, patch(BACKEND_SLEEP):
                    job._run_job(commit=False)
                self.assertEqual(post.call_count, 1)
                self.assertEqual((job.state, job.error), ('failed', 'HTTP 415'))
                self.assertEqual([log.status for log in self.logs(chat)], ['http_error'])

    def test_the_fallback_waits_at_most_until_the_deadline(self):
        self.connection.timeout_seconds = 120
        chat, _image = self.earlier_image()
        real = time.time
        shift = [0.0]
        timeouts = []

        def answer(*args, **kwargs):
            timeouts.append(kwargs['timeout'][1])
            if len(timeouts) == 1:
                shift[0] = 100.0  # the refusal took 100 s
                return http_response(400, {'error': 'file'})
            return openai_ok(ANSWER)

        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_TIME, side_effect=lambda: real() + shift[0]), \
                patch(BACKEND_POST, side_effect=answer), patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        self.assertEqual(timeouts[0], 120)
        self.assertTrue(0 < timeouts[1] <= 20, 'the time left: %s' % timeouts[1])
        self.assertEqual(job.state, 'done', job.error)

    def test_the_connect_timeout_of_a_later_request(self):
        # with less than the 10 s connect timeout left, the later request may not wait longer to connect
        chat, _image = self.earlier_image()
        real = time.time
        shift = [0.0]
        timeouts = []

        def answer(*args, **kwargs):
            timeouts.append(kwargs['timeout'])
            if len(timeouts) == 1:
                shift[0] = 296.0  # 4 s left
                return http_response(400, {'error': 'file'})
            return openai_ok(ANSWER)

        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_TIME, side_effect=lambda: real() + shift[0]), \
                patch(BACKEND_POST, side_effect=answer), patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        self.assertEqual(timeouts[0], (10, 300))
        connect, read = timeouts[1]
        self.assertTrue(1 <= connect <= 4 and 1 <= read <= 4, timeouts[1])
        self.assertEqual(job.state, 'done', job.error)

    def test_each_request_has_its_own_current_time(self):
        # each fallback request is built again, its current time too
        chat, _image = self.earlier_image()
        clear_company_time_zone(self.env)
        self.person.tz = False  # UTC
        backend = Backend(400)
        clock = [datetime(2026, 11, 28, 2, 20, 5, tzinfo=timezone.utc), datetime(2026, 11, 28, 2, 23, 7,
                                                                                tzinfo=timezone.utc)]
        with patch(CLOCK, side_effect=clock):
            job = self.ask(chat, backend)
        lines = [[line for line in payload['messages'][0]['content'].splitlines() if line.startswith('Current time')]
                 for payload in backend.sent]
        self.assertEqual(len(lines), 2)
        self.assertNotEqual(lines[0], lines[1])
        self.assertIn('02:20', lines[0][0])
        self.assertIn('02:23', lines[1][0])
        self.assertEqual(job.state, 'done', job.error)

    def refused_during(self, change):
        """The person asks; the first request (with the earlier image) is refused while ``change()`` happens
        (an administrator, a newer message...). Returns (job, post mock)."""
        chat, _image = self.earlier_image()

        def refuse(*args, **kwargs):
            change(chat)
            return http_response(400, {'error': 'file'})

        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat).filtered(lambda j: j.state == 'pending')[-1:]
        with patch(BACKEND_POST, side_effect=refuse) as post, patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        return chat, job, post

    def test_blocked_before_the_fallback_request(self):
        # the run-time gate again before a fallback request: the connection is no longer ready
        chat, job, post = self.refused_during(lambda chat: setattr(self.connection, 'model', False))
        self.assertEqual(post.call_count, 1, 'nothing sent again')
        self.assertEqual(job.state, 'skipped')
        self.assertEqual([log.status for log in self.logs(chat)], ['http_error'], 'no call log for a request not sent')
        notices = self.bot_messages(chat).filtered(lambda message: message.message_type == 'notification')
        self.assertEqual(len(notices), 1, 'the blocked notice')
        self.assertFalse(job.link_only_attachments)

    def test_author_denied_before_the_fallback_request(self):
        # the person may no longer use the assistant: no fallback request, the job is skipped without a notice
        def unshare(chat):
            self.contact.allowed_group_ids = self.env.ref('base.group_portal')
        chat, job, post = self.refused_during(unshare)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(len(self.logs(chat)), 1)
        self.assertFalse(self.bot_messages(chat).filtered(lambda message: message.message_type == 'notification'))

    def test_newer_message_before_the_fallback_request(self):
        # a newer message waits: the newest job answers, this one sends nothing more
        chat, job, post = self.refused_during(lambda chat: self.post(chat, self.person, '還有一個問題'))
        self.assertEqual(post.call_count, 1)
        self.assertEqual(job.state, 'skipped')
        self.assertEqual(len(self.logs(chat)), 1)
        newest = self.jobs(chat)[-1]
        self.assertEqual(newest.state, 'pending', 'the newer one waits')
        self.assertIn('還有一個問題', str(newest.message_id.body))

    # --- call logs ---

    def test_call_log_of_each_request(self):
        self.connection.log_payload = True
        chat, _image = self.earlier_image()
        job = self.ask(chat, Backend(415))
        first, second = self.logs(chat)
        self.assertEqual((first.status, first.http_status, first.error), ('http_error', 415, 'HTTP 415'))
        self.assertEqual((second.status, second.http_status, second.error), ('ok', 200, False))
        self.assertEqual((first.job_id, second.job_id), (job, job))
        self.assertIn('data:image/png;base64,<', first.request_payload, 'the first request had the image')
        self.assertNotIn('data:image/png', second.request_payload)
        self.assertIn(FILE_FALLBACK_NOTE, second.request_payload)
        usage = self.env['woow.ai.usage.month'].search([('contact_id', '=', self.contact.id)])
        self.assertEqual((usage.replies_ok, usage.replies_failed), (1, 0), 'one reply')

    # --- the conversation remembers ---

    def test_memory_across_turns(self):
        chat, image = self.earlier_image()
        self.ask(chat, Backend(400))
        backend = Backend(400)
        job = self.ask(chat, backend, text='那週末呢？')
        self.assertEqual(len(backend.sent), 1, 'no first failing request')
        self.assertFalse(file_parts(backend.sent[0]))
        earlier = [text for text in self.user_texts(backend.sent[0]) if '請看這張圖' in text][-1]
        self.assertIn('[附件] menu.png（image/png，', earlier)
        self.assertIn(note('menu.png'), earlier)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(job.link_only_attachments, str(image.id), 'the newest job carries the memory too')
        # the memory outlives the cleanup of the older jobs while the conversation lives
        self.jobs(chat)[:-1].unlink()
        backend = Backend(400)
        self.ask(chat, backend, text='平日呢？')
        self.assertEqual(len(backend.sent), 1)
        self.assertEqual(self.contact._link_only_attachment_ids(chat), {image.id})
        # another conversation knows nothing of it
        self.assertFalse(self.contact._link_only_attachment_ids(self.chat(self.portal)))
        self.assertFalse(self.contact._link_only_attachment_ids(self.env['discuss.channel']))

    def test_memory_across_a_job_retry(self):
        chat, image = self.earlier_image()
        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        Contact = type(self.contact)
        crashed = False
        # (not assertRaises: Odoo's rolls its block back, while the runner has committed the call log by then)
        with patch(BACKEND_POST, side_effect=Backend(400)), patch(BACKEND_SLEEP), \
                patch.object(Contact, '_post_replies', side_effect=RuntimeError('crash after the call')):
            try:
                job._run_job(commit=False)
            except RuntimeError:
                crashed = True
        self.assertTrue(crashed)
        self.assertEqual((job.state, job.run_count), ('running', 1), 'left for the recovery')
        self.assertEqual(job.link_only_attachments, str(image.id), 'kept with the call log, before the post')
        backend = Backend(400)
        with patch(BACKEND_POST, side_effect=backend), patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        self.assertEqual(len(backend.sent), 1, 'the retry sends no first failing request')
        self.assertFalse(file_parts(backend.sent[0]))
        self.assertEqual((job.state, job.run_count), ('done', 2), job.error)

    def test_memory_ids_that_are_not_ids(self):
        # a value that is no id (a superscript digit passes isdigit() but not int()) never breaks a turn
        chat, image = self.earlier_image()
        self.jobs(chat).write({'link_only_attachments': ' ²,abc,,%s, 007 ,-3,1.5,٣' % image.id})
        self.assertEqual(self.contact._link_only_attachment_ids(chat), {image.id, 7})
        backend = Backend(400)
        job = self.ask(chat, backend)
        self.assertEqual(len(backend.sent), 1, 'the image is remembered')
        self.assertEqual(job.state, 'done', job.error)

    def test_commit_before_each_request(self):
        # no transaction stays open during a request: commit, request, commit, request; and the call logs and
        # the memory are committed before the reply's downloads
        chat, _image = self.earlier_image()
        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        events = []
        backend = Backend(400)

        def post(*args, **kwargs):
            events.append('post')
            return backend(*args, **kwargs)

        Contact = type(self.contact)
        prepare = Contact._prepare_reply

        def prepare_reply(contact, *args, **kwargs):
            events.append('prepare:%s' % (job.link_only_attachments or ''))
            return prepare(contact, *args, **kwargs)

        cr = self.env.cr
        with patch.object(cr, 'commit', side_effect=lambda: events.append('commit')), patch.object(cr, 'rollback'), \
                patch(BACKEND_POST, side_effect=post), patch(BACKEND_SLEEP), \
                patch.object(Contact, '_prepare_reply', autospec=True, side_effect=prepare_reply):
            job._run_job(commit=True)
        self.assertEqual(job.state, 'done', job.error)
        posts = [index for index, event in enumerate(events) if event == 'post']
        self.assertEqual(len(posts), 2)
        for index in posts:
            self.assertEqual(events[index - 1], 'commit', events)
        prepared = next(index for index, event in enumerate(events) if event.startswith('prepare:'))
        self.assertIn('commit', events[posts[-1]:prepared], 'committed after the call, before the downloads')
        self.assertTrue(events[prepared].split(':', 1)[1], 'the memory is written by then')

    def remember(self, chat, *attachments):
        """The conversation remembers ``attachments`` (as the runner writes it)."""
        self.jobs(chat)[:1].write({'link_only_attachments': ','.join(str(a.id) for a in attachments)})

    def test_remembered_files_noted_only_where_they_would_be_file_parts(self):
        # contract v1.3, 3.7: "where such a file would be a file part": elsewhere a remembered file is as usual
        chat = self.fresh_chat()
        old_image = self.attachment(chat, self.person, name='old.png', raw=TINY_PNG)
        self.post(chat, self.person, '舊圖', attachments=old_image)
        old_pdf = self.attachment(chat, self.person, name='old.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '舊文件', attachments=old_pdf)
        for index in range(ai_contact_backend.DOC_MESSAGES):
            self.post(chat, self.person, 'filler %s' % index)
        image = self.attachment(chat, self.person, name='new.png', raw=TINY_PNG)
        pdf = self.attachment(chat, self.person, name='new.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '新的', attachments=image | pdf)
        self.remember(chat, old_image, old_pdf, image, pdf)
        backend = Backend(400)
        job = self.ask(chat, backend, text='請問營業時間？')
        self.assertEqual(len(backend.sent), 1)
        texts = self.user_texts(backend.sent[0])
        older = [text for text in texts if '舊圖' in text][-1]
        self.assertIn('[附件] old.png（image/png，', older)
        self.assertNotIn(FILE_FALLBACK_NOTE, older, 'an image older than the last 3 messages: as usual')
        older_pdf = [text for text in texts if '舊文件' in text][-1]
        self.assertIn('[附件說明] old.pdf：在較早的訊息中', older_pdf, 'a document of an older message: its usual note')
        self.assertNotIn(FILE_FALLBACK_NOTE, older_pdf)
        recent = [text for text in texts if '新的' in text][-1]
        self.assertIn(note('new.png'), recent, 'where it would be a file part: the note')
        self.assertIn(note('new.pdf'), recent)
        self.assertEqual(job.state, 'done', job.error)

    def test_remembered_files_in_link_mode_and_too_large(self):
        chat = self.fresh_chat()
        pdf = self.attachment(chat, self.person, name='spec.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '規格', attachments=pdf)
        self.remember(chat, pdf)
        self.connection.document_mode = 'link'  # never a file part: as usual, no note
        backend = Backend(400)
        self.ask(chat, backend)
        text = [text for text in self.user_texts(backend.sent[0]) if '規格' in text][-1]
        self.assertIn('[附件] spec.pdf（application/pdf，', text)
        self.assertNotIn('附件說明', text)
        self.connection.document_mode = 'file'
        with patch(BACKEND + '.DOC_FILE_MAX_BYTES', 10):  # too large to be a file part: its usual note
            backend = Backend(400)
            self.ask(chat, backend, text='再問一次')
        text = [text for text in self.user_texts(backend.sent[0]) if '規格' in text][-1]
        self.assertIn('[附件說明] spec.pdf：檔案太大', text)
        self.assertNotIn(FILE_FALLBACK_NOTE, text)

    def test_memory_kept_by_the_cleanup(self):
        # the memory lasts as long as the conversation: the cleanup of jobs older than 30 days keeps the newest job
        # that carries it
        chat, image = self.earlier_image()
        self.ask(chat, Backend(400))
        person = self.person
        other = self.fresh_chat()
        self.post(other, self.person, '沒有記住任何檔案')
        self.person = person  # the first chat's person asks again below
        for job in self.jobs(chat) | self.jobs(other):
            job.write({'state': 'done'})
        self.env.flush_all()
        self.env.cr.execute("UPDATE woow_ai_job SET create_date = now() at time zone 'UTC' - interval '40 days' "
                            "WHERE channel_id IN %s", ((chat.id, other.id),))
        self.env.invalidate_all()
        carrying = self.jobs(chat).filtered('link_only_attachments')
        self.assertEqual(len(carrying), 1)
        self.Job._cleanup_old_jobs()
        self.assertEqual(self.jobs(chat), carrying, 'the newest job that carries the memory stays')
        self.assertFalse(self.jobs(other), 'the other old jobs go')
        self.assertEqual(self.contact._link_only_attachment_ids(chat), {image.id})
        backend = Backend(400)
        self.ask(chat, backend, text='一個月後')
        self.assertEqual(len(backend.sent), 1, 'still remembered')
        newest = self.jobs(chat)[-1]
        self.assertEqual(newest.link_only_attachments, str(image.id))
        newest.write({'state': 'done'})
        self.env.flush_all()
        self.env.cr.execute("UPDATE woow_ai_job SET create_date = now() at time zone 'UTC' - interval '40 days' "
                            "WHERE channel_id = %s", (chat.id,))
        self.env.invalidate_all()
        self.Job._cleanup_old_jobs()
        self.assertEqual(self.jobs(chat), newest, 'only the newest carrying job is kept')

    def test_fallback_request_that_cannot_be_built(self):
        # not sent, no call log, the refusal stands (as Project AI and Live Chat AI do)
        chat, _image = self.earlier_image()
        Contact = type(self.contact)
        build = Contact._build_request
        calls = []

        def build_twice(contact, *args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('cannot build')
            return build(contact, *args, **kwargs)

        self.post(chat, self.person, '請問營業時間？')
        job = self.jobs(chat)[-1]
        with patch.object(Contact, '_build_request', autospec=True, side_effect=build_twice), \
                patch(BACKEND_POST, side_effect=Backend(400)) as post, patch(BACKEND_SLEEP):
            job._run_job(commit=False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(post.call_count, 1)
        self.assertEqual((job.state, job.error), ('failed', 'HTTP 400'))
        self.assertEqual([(log.status, log.http_status) for log in self.logs(chat)], [('http_error', 400)])

    def test_admins_find_the_jobs_with_a_memory(self):
        chat, image = self.earlier_image()
        self.ask(chat, Backend(400))
        search = self.env.ref('woow_ai_contact.view_woow_ai_job_search').arch
        self.assertIn('name="link_only"', search)
        self.assertIn('link_only_attachments', self.env.ref('woow_ai_contact.view_woow_ai_job_list').arch)
        found = self.Job.search([('link_only_attachments', '!=', False), ('channel_id', '=', chat.id)])
        self.assertEqual(found.mapped('link_only_attachments'), [str(image.id)])
        found.action_forget_link_only_attachments()
        self.assertFalse(self.contact._link_only_attachment_ids(chat), 'forgotten for the whole conversation')
        backend = Backend(400)
        self.ask(chat, backend, text='換了模型')
        self.assertTrue(file_parts(backend.sent[0]), 'sent as a file part again')

    def test_remembered_files_count_for_nothing(self):
        # a remembered file takes no place in the counts and the budget of the files that are sent: a newer
        # remembered document no longer pushes an older one out of the count
        chat = self.fresh_chat()
        old = self.attachment(chat, self.person, name='舊檔.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '舊檔', attachments=old)
        bad = self.attachment(chat, self.person, name='壞檔.pdf', raw=TINY_PDF)
        self.post(chat, self.person, '壞檔', attachments=bad)
        old_image = self.attachment(chat, self.person, name='old.png', raw=TINY_PNG)
        self.post(chat, self.person, '舊圖', attachments=old_image)
        bad_image = self.attachment(chat, self.person, name='bad.png', raw=TINY_PNG)
        self.post(chat, self.person, '壞圖', attachments=bad_image)
        contact = self.contact.sudo()
        history = chat._woow_ai_history(contact, chat._woow_ai_context_messages(contact))
        with patch(BACKEND + '.DOC_MAX_COUNT', 1), patch(BACKEND + '.INLINE_IMAGE_MAX_COUNT', 1):
            documents = contact._inline_documents(history, 'file', ai_contact_backend.INLINE_IMAGE_BUDGET)
            remembered = contact._inline_documents(history, 'file', ai_contact_backend.INLINE_IMAGE_BUDGET,
                                                   skip={bad.id})
            images = contact._inline_images(history)
            remembered_images = contact._inline_images(history, skip={bad_image.id})

        def sent(found):
            return sorted(attachment_id for (_position, attachment_id), value in found.items()
                          if not isinstance(value, dict) or value.get('file'))

        self.assertEqual(sent(documents), [bad.id], 'the newest document takes the one place')
        self.assertEqual(sent(remembered), [old.id], 'a remembered one takes none')
        self.assertNotIn(bad.id, {attachment_id for _position, attachment_id in remembered})
        self.assertEqual(sent(images), [bad_image.id])
        self.assertEqual(sent(remembered_images), [old_image.id])
