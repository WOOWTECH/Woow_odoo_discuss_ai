# -*- coding: utf-8 -*-
"""Template lines at the end of answers (contract v1.4, 3.14). A free model ended an answer with a line
``[Response]`` (2026-11-28, staging) and it was posted as it was. clean_answer removes such a line from every text
the AI posts: n8n replies, LiteLLM answers (streamed or not), and push texts (test_http)."""

import time
from unittest.mock import patch

from odoo.tests.common import tagged

from odoo.addons.woow_ai_contact.models.ai_contact_backend import clean_answer, strip_template_lines

from .common import BACKEND_POST, AiContactCase, delta, http_response, openai_ok, sse_event, sse_response
from .test_surface import SurfaceCase

CASES = [
    # (text, after strip_template_lines)
    ('好的，今天不營業。  \n\n[Response]', '好的，今天不營業。'),
    ('收到。\n[/INST]\r\n [user] ', '收到。'),
    ('好的\n\n[END]\u3000\n\u200b[Answer]', '好的'),
    ('好的\n[response]', '好的'),
    ('好的\n[RESPONSE]', '好的'),
    ('好的\n\ufeff[Eos]\ufeff', '好的'),
    ('好的\n[/Response]', '好的'),
    ('好的\n[Assistant]\n[Human]\n[System]\n[Question]\n[Input]\n[Instruction]\n[Context]\n[Output]\n[Reply]\n'
     '[Inst]\n[End]\n[User]', '好的'),
    # not removed
    ('請按 [Reply] 回覆', '請按 [Reply] 回覆'),
    ('好的 [Response]', '好的 [Response]'),
    ('[Response]\n您好', '[Response]\n您好'),
    ('第一行\n[Response]\n第三行', '第一行\n[Response]\n第三行'),
    ('好的\n[回應]', '好的\n[回應]'),
    ('好的\n[Responses]', '好的\n[Responses]'),
    ('好的\n[ Response ]', '好的\n[ Response ]'),
    ('好的\n[Response:]', '好的\n[Response:]'),
    ('好的\n[Response] 結尾', '好的\n[Response] 結尾'),
    ('好的\n[Response]\u2028結尾', '好的\n[Response]\u2028結尾'),  # U+2028 is white space, not a line break
    ('好的\n[AI]', '好的\n[AI]'),
    ('好的\n[Bot]', '好的\n[Bot]'),
    ('好的\n[\u0131nput]', '好的\n[\u0131nput]'),          # dotless i
    ('好的\n[R\u0435sponse]', '好的\n[R\u0435sponse]'),    # Cyrillic e
    ('好的\n\uff3bResponse\uff3d', '好的\n\uff3bResponse\uff3d'),  # full-width brackets
    ('好的\n[[handoff]]', '好的\n[[handoff]]'),
    ('好的\n[]', '好的\n[]'),
    ('好的\n[/]', '好的\n[/]'),
    ('好的\n[//end]', '好的\n[//end]'),
    ('  好的', '  好的'),  # nothing removed: the text comes back as it is
    # only template lines: nothing left
    ('[Response]', ''),
    ('\n[Response]\n[END]\n', ''),
]


@tagged('woow_ai_contact')
class TestTemplateLines(AiContactCase):

    def run_openai(self, answer, user=None, stream=False):
        self.connection.openai_stream = stream
        user = user or self.internal
        chat = self.chat(user)
        self.post(chat, user, '單價多少？')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=answer):
            job._run_job(commit=False)
        return job

    def posted_text(self, job):
        return job.reply_message_id.body and str(job.reply_message_id.body)

    def test_strip_template_lines(self):
        for text, expected in CASES:
            with self.subTest(text=text):
                self.assertEqual(strip_template_lines(text), expected)
        self.assertEqual(strip_template_lines(''), '')
        self.assertEqual(strip_template_lines(None), '')

    def test_clean_answer(self):
        self.assertEqual(clean_answer('[真人客服 小美] 好的\n[Answer]'), '好的')
        self.assertEqual(clean_answer('[客戶 陳先生] [Response]'), '')
        self.assertEqual(clean_answer('<think>想</think>[負責同事 王小明] 好的\n[Response]'), '好的')
        self.assertEqual(clean_answer('好的<think>想</think>\n[/INST]'), '好的')
        self.assertEqual(clean_answer('[王小明] 好的\n[Response]', ['王小明']), '好的')
        self.assertEqual(clean_answer('[王小明] 做A\n[李四] 做B\n[Response]', ['王小明', '李四']),
                         '[王小明] 做A\n[李四] 做B')

    def test_linear_time(self):
        for text in ('好的' + '\n[Response]' * 200000, '[Response]\n' * 200000 + 'x', '\n' * 300000 + '[end]',
                     '好的' + '\n \u200b' * 200000):
            started = time.time()
            strip_template_lines(text)
            clean_answer(text)
            self.assertLess(time.time() - started, 2.0, text[:20])

    def test_litellm_answer(self):
        job = self.run_openai(openai_ok('QA-LAMP-01 的單價為 900。  \n\n[Response]'))
        self.assertEqual(job.state, 'done', job.error)
        body = self.posted_text(job)
        self.assertIn('QA-LAMP-01 的單價為 900。', body)
        self.assertNotIn('[Response]', body)

    def test_streamed_answer(self):
        chunks = [sse_event(delta('好的，')), sse_event(delta('收到。\n[Resp')), sse_event(delta('onse]')),
                  sse_event(delta(None, finish_reason='stop')), 'data: [DONE]\n\n']
        job = self.run_openai(sse_response(chunks), stream=True)
        self.assertEqual(job.state, 'done', job.error)
        self.assertIn('好的，收到。', self.posted_text(job))
        self.assertNotIn('Response', self.posted_text(job))

    def test_n8n_reply(self):
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, '退款可以嗎？')
        job = self.jobs(chat)[-1]
        answer = {'replies': ['好的，可以退款\n[Response]', {'text': '第二則\n[/INST]'}]}
        with patch(BACKEND_POST, return_value=http_response(200, answer)):
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', job.error)
        bodies = [str(message.body) for message in self.bot_messages(chat, self.n8n)]
        self.assertTrue(any('好的，可以退款' in body for body in bodies), bodies)
        self.assertTrue(any('第二則' in body for body in bodies), bodies)
        self.assertFalse(any('Response' in body or 'INST' in body for body in bodies), bodies)

    def test_only_template_lines_is_empty(self):
        for answer in (openai_ok('[Response]'), openai_ok('\n[Response]\n[END]\n'), openai_ok('[客戶] [Response]')):
            with self.subTest(answer=answer.json.return_value):
                job = self.run_openai(answer, user=self.portal)
                self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
                log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
                self.assertEqual(log.status, 'invalid_response')
        chunks = [sse_event(delta('[Response]')), sse_event(delta(None, finish_reason='stop')), 'data: [DONE]\n\n']
        job = self.run_openai(sse_response(chunks), stream=True)
        self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, 'hi')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(200, {'reply': '[Response]'})):
            job._run_job(commit=False)
        self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
        log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
        self.assertEqual(log.status, 'invalid_response')


@tagged('woow_ai_contact')
class TestTemplateLinesWithNameLabels(SurfaceCase):
    """A surface with name-only labels: the label at the start and the template line at the end both go."""

    def answer(self, reply):
        with self.surface(self.team, self.contact, names=True, policy='channel'):
            self.ask(self.team, self.internal, '大家好')
            self.ask(self.team, self.bob, '誰負責出貨？')
            job = self.jobs(self.team)[-1]
            with patch(BACKEND_POST, return_value=openai_ok(reply)):
                job._run_job(commit=False)
        return job

    def test_name_label_and_template_line(self):
        job = self.answer('[Bob (Ops)] 我來處理出貨。\n[Response]')
        self.assertEqual(job.state, 'done', job.error)
        body = str(job.reply_message_id.body or '')
        self.assertIn('我來處理出貨。', body)
        self.assertNotIn('Bob (Ops)', body)
        self.assertNotIn('Response', body)

    def test_a_list_of_who_does_what_keeps_its_labels(self):
        job = self.answer('[Bob (Ops)] 負責出貨\n[Internal Iris] 負責發票\n[Response]')
        body = str(job.reply_message_id.body or '')
        self.assertIn('[Bob (Ops)] 負責出貨', body)
        self.assertIn('[Internal Iris] 負責發票', body)
        self.assertNotIn('Response', body)
