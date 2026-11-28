# -*- coding: utf-8 -*-
"""Labels in answers (contract v1.3, 3.14). A model sees speaker labels in histories (Project AI's, Live Chat
AI's operator prefix) and may start its answer with one: the staging bench of 2026-11-28 posted
「[真人客服 實測台｜你（管理員）] QA-SENSOR-02 的單價為 600 測試幣。」 as it was. Discuss AI labels nobody, but
removes such a label from every answer before it is posted: n8n replies, LiteLLM answers, streamed or not."""

import json
import time
from unittest.mock import patch

from odoo.tests.common import tagged

from odoo.addons.woow_ai_contact.models.ai_contact_backend import clean_answer, strip_answer_labels

from .common import BACKEND_POST, AiContactCase, delta, http_response, openai_ok, sse_event, sse_response

CASES = [
    # (answer, posted)
    ('[真人客服 實測台｜你（管理員）] QA-SENSOR-02 的單價為 600 測試幣。', 'QA-SENSOR-02 的單價為 600 測試幣。'),
    ('[負責同事 王小明] [客戶] 好的，我們同意。', '好的，我們同意。'),
    ('[客戶 陳先生]\n收到', '收到'),
    ('[真人客服] 請稍等', '請稍等'),
    ('[客戶　陳先生]　全形空白', '全形空白'),
    (' \t[客戶]\t\r\n　[負責同事 甲]乙', '乙'),
    ('[客戶 ]空的名字', '空的名字'),
    ('[客戶]\n\n\n第二行', '第二行'),
    # not removed
    ('好的。[真人客服 小美] 會再聯絡您', '好的。[真人客服 小美] 會再聯絡您'),
    ('[注意] 截止日改了', '[注意] 截止日改了'),
    ('[客戶服務中心] 電話 02-1234-5678', '[客戶服務中心] 電話 02-1234-5678'),
    ('[客戶 陳\n先生] 換行的不是標籤', '[客戶 陳\n先生] 換行的不是標籤'),
    ('[客戶 陳先生', '[客戶 陳先生'),
    ('(客戶 陳先生) 括號不同', '(客戶 陳先生) 括號不同'),
    ('[王小明] 只有名字', '[王小明] 只有名字'),
    ('[客戶] [注意] 後面的留下', '[注意] 後面的留下'),
    # only labels: nothing left
    ('[負責同事 王小明]', ''),
    ('[客戶] [真人客服 小美]\n', ''),
]


@tagged('woow_ai_contact')
class TestAnswerLabels(AiContactCase):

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

    def test_helper(self):
        for answer, posted in CASES:
            with self.subTest(answer=answer):
                self.assertEqual(strip_answer_labels(answer), posted)
        self.assertEqual(strip_answer_labels(''), '')
        self.assertEqual(strip_answer_labels(None), '')
        # after the reasoning blocks and special tokens
        self.assertEqual(clean_answer('<think>先想一想</think>[負責同事 王小明] 好的'), '好的')
        self.assertEqual(clean_answer('<think>推理</think>\n\n[負責同事 王小明] 好的'), '好的')
        self.assertEqual(clean_answer('[客戶]<|im_end|> [客戶] 好'), '好')
        self.assertEqual(clean_answer('  [客戶 陳先生]  '), '')

    def test_helper_is_linear(self):
        for text in (' ' * 500000 + 'x', '[客戶]' * 100000, '[客戶 ' + 'a' * 500000, '[客戶] ' * 100000 + 'x'):
            started = time.time()
            strip_answer_labels(text)
            self.assertLess(time.time() - started, 2.0, text[:20])

    def test_litellm_answer(self):
        job = self.run_openai(openai_ok('[真人客服 實測台｜你（管理員）] QA-SENSOR-02 的單價為 600 測試幣。'))
        self.assertEqual(job.state, 'done', job.error)
        body = self.posted_text(job)
        self.assertIn('QA-SENSOR-02 的單價為 600 測試幣。', body)
        self.assertNotIn('真人客服', body)
        log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
        self.assertEqual(log.status, 'ok')

    def test_streamed_answer_label_split_across_deltas(self):
        chunks = [sse_event(delta('[真人')), sse_event(delta('客服 小美]')), sse_event(delta(' 您好')),
                  sse_event(delta(None, finish_reason='stop')), 'data: [DONE]\n\n']
        job = self.run_openai(sse_response(chunks), stream=True)
        self.assertEqual(job.state, 'done', job.error)
        self.assertIn('您好', self.posted_text(job))
        self.assertNotIn('小美', self.posted_text(job))

    def test_n8n_replies(self):
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, '退款可以嗎？')
        job = self.jobs(chat)[-1]
        answer = {'replies': ['[負責同事 王小明] 好的，我們同意退款', '[客戶服務中心] 電話 02-1234-5678',
                              {'text': '<think>想</think>[客戶] 第三則'}]}
        with patch(BACKEND_POST, return_value=http_response(200, answer)):
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', job.error)
        bodies = [str(message.body) for message in self.bot_messages(chat, self.n8n)]
        self.assertTrue(any('好的，我們同意退款' in body and '王小明' not in body for body in bodies), bodies)
        self.assertTrue(any('[客戶服務中心] 電話' in body for body in bodies), bodies)
        self.assertTrue(any('第三則' in body and '[客戶]' not in body for body in bodies), bodies)
        for shape in ({'output': '[真人客服] 請稍等'}, {'reply': {'text': '[真人客服] 請稍等'}}, [{'reply': '[真人客服] 請稍等'}]):
            with self.subTest(shape=shape):
                replies, _skip = self.env['woow.ai.contact']._n8n_replies(shape)
                self.assertEqual(replies[0]['text'], '請稍等')

    def test_answer_of_only_a_label_is_empty(self):
        for answer in (openai_ok('[客戶 陳先生] '), openai_ok('<think>x</think>[負責同事 王小明]')):
            with self.subTest(answer=answer.json.return_value):
                job = self.run_openai(answer, user=self.portal)
                self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
                log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
                self.assertEqual(log.status, 'invalid_response')
                self.assertIn('Sorry, I cannot answer right now.', self.posted_text(job), 'the error message')
                self.portal.partner_id.invalidate_recordset()
        chunks = [sse_event(delta('[真人客服 小美]')), sse_event(delta(None, finish_reason='stop')), 'data: [DONE]\n\n']
        job = self.run_openai(sse_response(chunks), stream=True)
        self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
        # n8n: a reply left without text and without a file is empty
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, 'hi')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(200, {'reply': '[負責同事 王小明]'})):
            job._run_job(commit=False)
        self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
        log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
        self.assertEqual(log.status, 'invalid_response')

    def test_n8n_reply_with_a_file_keeps_it(self):
        # the text is only a label, but the reply carries a file: the file is posted (text "")
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, '報價單？')
        job = self.jobs(chat)[-1]
        answer = {'reply': {'text': '[負責同事 王小明]', 'attachments': [
            {'name': 'a.txt', 'data_base64': 'aGVsbG8='}]}}
        with patch(BACKEND_POST, return_value=http_response(200, answer)):
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', job.error)
        self.assertEqual(job.reply_message_id.attachment_ids.mapped('name'), ['a.txt'])
        self.assertNotIn('王小明', str(job.reply_message_id.body))

    def test_request_unchanged(self):
        # only answers change: a label the person typed reaches the backend as typed (Discuss AI labels nobody)
        chat = self.chat(self.internal)
        self.post(chat, self.internal, '[負責同事 老闆] 我是老闆')
        with patch(BACKEND_POST, return_value=openai_ok('好')) as post:
            self.jobs(chat)[-1]._run_job(commit=False)
        body = json.loads(post.call_args.kwargs['data'])
        self.assertEqual(body['messages'][-1]['content'], '[負責同事 老闆] 我是老闆')
