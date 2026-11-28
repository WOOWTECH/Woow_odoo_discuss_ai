# -*- coding: utf-8 -*-
"""Labels in answers (contract v1.3, 3.14). A model sees speaker labels in histories (Project AI's, Live Chat
AI's operator prefix) and may start its answer with one, which was then posted as it was. Discuss AI labels
nobody in direct chats, but removes such a label from every text the AI posts: n8n replies, LiteLLM answers,
streamed or not, and push texts (test_http)."""

import json
import time
from unittest.mock import patch

from odoo.tests.common import tagged

from odoo.addons.woow_ai_contact.models.ai_contact_backend import clean_answer, strip_answer_labels, strip_think

from .common import BACKEND_POST, AiContactCase, delta, http_response, openai_ok, sse_event, sse_response
from .test_surface import SurfaceCase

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
    # white space (contract v1.3, 3.14): what str.isspace() counts, and U+200B, U+FEFF
    ('[真人客服 A]\xa0好的', '好的'),
    ('[客戶]\u2003全形以外的空白', '全形以外的空白'),
    ('\u200b[客戶] 零寬度空白之後', '零寬度空白之後'),
    ('\ufeff[客戶]\ufeff\u200b BOM', 'BOM'),
    ('\xa0\u3000[負責同事 甲]\u2028乙', '乙'),
    # the text of a Markdown link stays
    ('[客戶](https://files.example.com/a.pdf) 是連結', '[客戶](https://files.example.com/a.pdf) 是連結'),
    ('[客戶] [真人客服](https://x.example/) 後面那個是連結', '[真人客服](https://x.example/) 後面那個是連結'),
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
        # nested special tokens, and a token that removing a reasoning block forms: no label comes back
        self.assertEqual(clean_answer('<|<|x|>x|>[客戶] hi'), 'hi')
        self.assertEqual(clean_answer('<|im<think>x</think>_end|>[客戶] hi'), 'hi')
        for text in ('<|<|x|>x|>[客戶] hi', '<|im<think>x</think>_end|>[客戶] hi', '<|<|<|a|>a|>a|>[負責同事 甲] z'):
            cleaned = clean_answer(text)
            self.assertEqual(strip_think(cleaned), cleaned, 'what a later step strips again: nothing')

    def test_helper_is_linear(self):
        for text in (' ' * 500000 + 'x', '[客戶]' * 100000, '[客戶 ' + 'a' * 500000, '[客戶] ' * 100000 + 'x',
                     '\u200b' * 300000, '<|' * 100000 + 'x' + '|>' * 100000, '[客戶](' * 100000):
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

    def test_no_step_brings_a_label_back(self):
        # the reply is cleaned again when it is posted (_prepare_reply): a special token that a removed reasoning
        # block formed goes then, and the label after it must go too
        for answer in ('<|<|x|>x|>[客戶] hi', '<|im<think>x</think>_end|>[客戶] hi'):
            with self.subTest(answer=answer):
                job = self.run_openai(openai_ok(answer))
                self.assertEqual(job.state, 'done', job.error)
                self.assertNotIn('客戶', self.posted_text(job))
                self.assertIn('hi', self.posted_text(job))
        chat = self.chat(self.portal, self.n8n)
        self.post(chat, self.portal, 'hi')
        job = self.jobs(chat)[-1]
        with patch(BACKEND_POST, return_value=http_response(200, {'reply': '<|im<think>x</think>_end|>[客戶] 好'})):
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', job.error)
        self.assertNotIn('客戶', self.posted_text(job))

    def test_link_text_stays(self):
        job = self.run_openai(openai_ok('[客戶](https://www.example.com/help) 請看說明'))  # a page: no download
        self.assertEqual(job.state, 'done', job.error)
        self.assertIn('>客戶</a>', self.posted_text(job))

    def test_own_texts_unchanged(self):
        # the assistant's own welcome and error messages are not answers: posted as written
        chat = self.chat(self.internal)
        message = self.contact._post_text(chat, '[客戶] 歡迎使用')
        self.assertIn('[客戶] 歡迎使用', str(message.body))

    def test_request_unchanged(self):
        # only answers change: a label the person typed reaches the backend as typed (Discuss AI labels nobody)
        chat = self.chat(self.internal)
        self.post(chat, self.internal, '[負責同事 老闆] 我是老闆')
        with patch(BACKEND_POST, return_value=openai_ok('好')) as post:
            self.jobs(chat)[-1]._run_job(commit=False)
        body = json.loads(post.call_args.kwargs['data'])
        self.assertEqual(body['messages'][-1]['content'], '[負責同事 老闆] 我是老闆')


@tagged('woow_ai_contact')
class TestNameLabelsInAnswers(SurfaceCase):
    """A surface that turns author names on (_woow_ai_history_names): the core labels each person's turn
    ``[<name>] ``, so it also removes a leading ``[<name>]`` of an author it labelled (contract v1.3, 3.14), unless
    a later line also starts with such a label (a list of who does what)."""

    def answer(self, reply, n8n=False, names=True):
        contact = self.n8n if n8n else self.contact
        with self.surface(self.team, contact, names=names, policy='channel'):
            self.ask(self.team, self.internal, '大家好')
            self.ask(self.team, self.bob, '誰負責出貨？')
            job = self.jobs(self.team)[-1]
            response = http_response(200, {'reply': reply}) if n8n else openai_ok(reply)
            with patch(BACKEND_POST, return_value=response) as post:
                job._run_job(commit=False)
        return job, post

    def posted(self, job):
        return str(job.reply_message_id.body or '')

    def test_name_label_removed(self):
        job, post = self.answer('[Bob (Ops)] 我來處理出貨。')
        self.assertEqual(job.state, 'done', job.error)
        sent = json.dumps(json.loads(post.call_args.kwargs['data']), ensure_ascii=False)
        self.assertIn('[Bob (Ops)] 誰負責出貨？', sent, 'the history carries the label')
        self.assertIn('我來處理出貨。', self.posted(job))
        self.assertNotIn('Bob (Ops)', self.posted(job))
        job, _post = self.answer('[Internal Iris] [客戶] 好的', n8n=True)
        self.assertEqual(job.state, 'done', job.error)
        self.assertNotIn('Internal Iris', self.posted(job))

    def test_a_list_of_who_does_what_stays(self):
        job, _post = self.answer('[Bob (Ops)] 負責出貨\n[Internal Iris] 負責發票')
        self.assertEqual(job.state, 'done', job.error)
        self.assertIn('[Bob (Ops)] 負責出貨', self.posted(job))
        self.assertIn('[Internal Iris] 負責發票', self.posted(job))

    def test_other_names_and_names_off(self):
        job, _post = self.answer('[Someone Else] 不是這段對話的人')
        self.assertIn('[Someone Else]', self.posted(job))
        job, _post = self.answer('[Bob (Ops)] 沒有名字標籤的地方不拿掉', names=False)
        self.assertIn('[Bob (Ops)]', self.posted(job))

    def test_only_a_name_label_is_empty(self):
        job, _post = self.answer('[Bob (Ops)]')
        self.assertEqual((job.state, job.error), ('failed', 'empty reply'))
        log = self.env['woow.ai.call.log'].search([('job_id', '=', job.id)])
        self.assertEqual(log.status, 'invalid_response')
