# -*- coding: utf-8 -*-
"""18.0.2.2.0: message and reply text is handled in linear time.

``html_to_text`` runs on every message posted in a channel with an AI and on every message of a reply's
history; the reply renderer and ``strip_think`` run on the backend's text. The patterns they used rescan a
long run of spaces or markers from each of its characters (a message of 200,000 spaces cost about 40 s
of CPU). Each replacement is compared with the pattern it replaces on random input (same result) and
timed on input that took the old pattern seconds to minutes. The time limits are loose on purpose (tens
of times what a quiet machine needs, so a loaded runner passes) and still far below the old patterns."""

import html as html_lib
import random
import re
import time

from odoo.tests.common import BaseCase, tagged

from odoo.addons.woow_ai_contact.models.ai_contact_backend import strip_think
from odoo.addons.woow_ai_contact.models.discuss_channel import html_to_text
from odoo.addons.woow_ai_contact.tools import markdown

# the patterns replaced, as references
OLD_BREAK_RE = re.compile(r'<\s*(br|/p|/div|/li|/tr|/h\d)\s*/?\s*>', re.IGNORECASE)
OLD_CELL_RE = re.compile(r'<\s*/t[dh]\s*>', re.IGNORECASE)
OLD_TAG_RE = re.compile(r'<[^>]+>')
OLD_HEADING_RE = re.compile(r'^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$')
OLD_FENCE_RE = re.compile(r'^\s{0,3}(`{3,}|~{3,})\s*([\w+-]*)\s*$')
OLD_QUOTE_RE = re.compile(r'^\s{0,3}>\s?(.*)$')
OLD_SPECIAL_TOKEN_RE = re.compile(r'<\|[a-z0-9_]{1,40}\|>', re.IGNORECASE)
OLD_THINK_RE = re.compile(r'<(think|thinking)>.*?</\1\s*>', re.DOTALL | re.IGNORECASE)
OLD_THINK_OPEN_RE = re.compile(r'<(?:think|thinking)>.*$', re.DOTALL | re.IGNORECASE)
OLD_THINK_CLOSE_RE = re.compile(r'^.*?</(?:think|thinking)\s*>', re.DOTALL | re.IGNORECASE)

# white space variants: \s and str.strip() must agree on all of them
SPACES = [' ', '\t', '\x0b', '\x0c', '\x1c', '　', '\xa0']


def old_html_to_text(body):
    text = OLD_BREAK_RE.sub('\n', str(body or ''))
    text = OLD_CELL_RE.sub(' | ', text)
    text = html_lib.unescape(OLD_TAG_RE.sub('', text))
    text = re.sub(r'[ \t]+\n', '\n', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def old_heading(line):
    match = OLD_HEADING_RE.match(line)
    return (len(match.group(1)), match.group(2)) if match else None


def old_fence(line):
    match = OLD_FENCE_RE.match(line)
    return match.group(1) if match else None


def old_strip_quote_markers(line):
    match = OLD_QUOTE_RE.match(line)
    while match:
        line = match.group(1)
        match = OLD_QUOTE_RE.match(line)
    return line


def old_strip_think(text):
    if not text:
        return ''
    text = OLD_SPECIAL_TOKEN_RE.sub('', text)
    text = OLD_THINK_RE.sub('', text)
    text = OLD_THINK_OPEN_RE.sub('', text)
    text = OLD_THINK_CLOSE_RE.sub('', text)
    return text.strip()


def random_texts(tokens, count, length, seed):
    rnd = random.Random(seed)
    for _index in range(count):
        yield ''.join(rnd.choice(tokens) for _token in range(rnd.randint(0, length)))


@tagged('woow_ai_contact')
class TestLinearText(BaseCase):

    def assert_same(self, new, old, texts):
        differ = [text for text in texts if new(text) != old(text)]
        self.assertFalse(differ[:5], 'the replacement gives another result')

    def assert_fast(self, function, texts, seconds=30.0):
        for text in texts:
            started = time.perf_counter()
            function(text)
            self.assertLess(time.perf_counter() - started, seconds, repr(text[:20]))

    # --- html_to_text ---

    def test_html_to_text_same_as_before(self):
        tokens = ['a', '中', '\n', '\r', '  \n', '\t\n', '\n\n\n', '<br>', '<br />', '< BR/ >', '<br//>',
                  '</p>', '<p>', '</td>', '</th>', '<b>', '< /h2 >', '&amp;', '&lt;', '<', '>'] + SPACES
        self.assert_same(html_to_text, old_html_to_text, random_texts(tokens, 200000, 30, 1125))

    def test_html_to_text_is_linear(self):
        self.assert_fast(html_to_text, [
            '<p>a' + ' ' * 200000 + 'b</p>',  # about 40 s before
            '<p>a' + '\t' * 200000 + 'b</p>',
            '<br' + ' ' * 200000 + 'x',
            '<' * 200000,
        ], seconds=5.0)

    # --- the reply renderer ---

    def test_heading_and_fence_same_as_before(self):
        tokens = ['#', '##', '#######', 'a', 'C#', '`', '```', '````', '~', '~~~', 'py', '+', '-', '_'] + SPACES
        texts = list(random_texts(tokens, 50000, 10, 1126))
        self.assert_same(markdown._heading, old_heading, texts)
        self.assert_same(markdown._fence, old_fence, texts)
        self.assert_same(markdown._strip_quote_markers, old_strip_quote_markers,
                         random_texts(['>', ' ', '\t', 'a', '>>', ' > '], 50000, 12, 1127))

    def test_rendering_is_linear(self):
        self.assert_fast(markdown.markdown_to_html, [
            '# a' + ' ' * 100000 + 'b',  # cubic before: 15 s at 2,000 spaces
            '```' + ' ' * 100000 + 'x y',
            '*a ' * 33000,  # about 50 s before
            '**a ' * 25000,
            '_a ' * 33000,
            '~~a ' * 25000,
            '`' * 100000,  # cubic before
            '``a`' * 25000,
            '[' * 100000,
            '![' * 50000,
            '> ' * 50000,
            '-' + ' -' * 50000,
        ])

    def test_long_spans_are_left_as_written(self):
        text = '**%s**' % ('a' * (markdown.MAX_SPAN + 1))
        self.assertNotIn('<strong>', str(markdown.markdown_to_html(text)))
        self.assertIn('<strong>a</strong>', str(markdown.markdown_to_html('**a**')))
        self.assertIn('<code>x</code>', str(markdown.markdown_to_html('`x`')))

    # --- strip_think ---

    def test_strip_think_same_as_before(self):
        tokens = ['<think>', '</think>', '<thinking>', '</thinking >', '</THINK\t>', '<THINK>', '<think',
                  '</think', '>', 'a', ' ', '\n', '<|im_end|>', '</thinking>']
        self.assert_same(strip_think, old_strip_think, random_texts(tokens, 50000, 14, 1128))

    def test_strip_think_is_linear(self):
        self.assert_fast(strip_think, ['<think>' * 14000, '<thinking>' * 10000 + '</think>', '</think' + ' ' * 100000],
                         seconds=4.0)
