# -*- coding: utf-8 -*-
"""Backend protocols of an AI assistant: LiteLLM (OpenAI compatible) and n8n webhook.

Everything about how the backend is called (type, URL, key, model, timeouts,
retries, streaming, documents, content logging) is read from the assistant's
AI connection (``contact.connection_id``, sudo). See docs/PROTOCOL.md for the
wire format. No transaction is open during the HTTP call: the caller passes
``before_call`` (the job commits there).

The requests and answers follow the cross-product contract (docs/CONTRACT.md,
v1.4), so one n8n workflow serves the three AI products: the body also
carries the n8n Chat Trigger fields (``action``, ``sessionId``,
``chatInput``), the answer may be the AI Agent's ``output``, the signing
secret is optional (empty: nothing is signed, e.g. for a public Chat Trigger)
and an n8n answer waits at most 300 s. Since contract v1.3 every request
carries the current time, a speaker label a model copied to the start of its
answer is removed, and a LiteLLM turn whose files the model cannot read is
sent again without them (_call_backend).
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import socket
import threading
import time
from datetime import datetime, timezone

import pytz
import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError, ReadTimeoutError

from odoo import api, models
from odoo.tools.misc import clean_context

from ..tools import media
from ..tools.logs import log_unexpected
from .discuss_channel import AUTHOR_DENIED, account_user, one_line_name

_logger = logging.getLogger(__name__)

INLINE_IMAGE_MAX_BYTES = 5 * 1024 * 1024
INLINE_IMAGE_MESSAGES = 3  # the most recent user messages whose images may be inlined
INLINE_IMAGE_MAX_COUNT = 4  # images inlined per request
INLINE_IMAGE_BUDGET = 7 * 1024 * 1024  # data URI characters per request (keeps a request under 10 MB)
# User documents (document_mode, docs/PROTOCOL.md "Documents"): sent as they
# are as OpenAI file parts, sharing INLINE_IMAGE_BUDGET with the images
DOC_MESSAGES = 5  # the most recent user messages whose documents are sent
DOC_MAX_COUNT = 5  # documents sent per request
DOC_FILE_MAX_BYTES = 4 * 1024 * 1024  # a larger document is a link only
CONNECT_TIMEOUT = 10
STREAM_IDLE_TIMEOUT = 30  # seconds without any byte from a streamed answer
RETRY_WAITS = (3, 10)  # seconds before the 1st / 2nd retry
RETRY_HTTP_STATUSES = (429, 503)
N8N_MAX_TIMEOUT = 300  # seconds for one n8n answer (contract v1; a new n8n connection defaults to 120)
TEST_TIMEOUT = 15
MAX_LOG_PAYLOAD = 200000  # characters
MAX_ERROR_LENGTH = 300
MAX_REPLIES = 10
MAX_HANDOFF_REASON = 300  # characters of an n8n "handoff_reason" kept
METADATA_MAX_KEYS = 16
METADATA_MAX_VALUE = 512
SSE_CHUNK_SIZE = 1024
EARLIER_ASSISTANT_PREFIX = '[Messages you (the assistant) sent before this user message]\n'
# contract v1.3 (3.7): a model, or the route LiteLLM picks, may refuse a file type. These answers to a request
# with file parts send the same turn again at once: without the files of the earlier messages, then without
# any file (_call_backend); never with less than FILE_FALLBACK_MIN_SECONDS left before the answer's deadline
FILE_FALLBACK_STATUSES = (400, 413, 415, 422, 500)
FILE_FALLBACK_MIN_SECONDS = 1.0
# protocol text, never translated: the note after the [附件] line of a file left out that way
FILE_FALLBACK_NOTE = '模型無法讀取這個檔案，只附下載連結。'
WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
# contract v1.3 (3.14, labels in answers): the kinds of speaker labels a model sees in histories (Project AI's
# speaker labels, Live Chat AI's operator prefix) and may copy to the start of its answer
ANSWER_LABEL_KINDS = ('真人客服', '客戶', '負責同事')
# a label where it starts: [<kind>] or [<kind> <text without ] or a line break>]
_ANSWER_LABEL_RE = re.compile(r'\[(?:%s)(?:[ \u3000][^\]\r\n]*)?\]' % '|'.join(ANSWER_LABEL_KINDS))
# the white space around labels besides what str.isspace() counts: the zero-width U+200B and U+FEFF
_LABEL_ZERO_WIDTH = frozenset('\u200b\ufeff')
# contract v1.4 (3.14, template lines at the end of answers): the words of a chat template a model may write on
# the last line of its answer as ``[<word>]`` or ``[/<word>]``
TEMPLATE_WORDS = frozenset((
    'answer', 'assistant', 'context', 'end', 'eos', 'human', 'input', 'inst', 'instruction', 'output',
    'question', 'reply', 'response', 'system', 'user'))
_ASCII_LETTERS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ')
MAX_LABEL_NAME = 80  # characters of a name-only label's name (discuss_channel.one_line_name)
MAX_CLEAN_PASSES = 8  # strip_think passes of clean_answer
_SPECIAL_TOKEN_NAME = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')

_THINK_TAG_RE = re.compile(r'<(think|thinking)>', re.IGNORECASE)
_THINK_END_RE = {name: re.compile(r'</%s\s*>' % name, re.IGNORECASE) for name in ('think', 'thinking')}
_THINK_OPEN_RE = re.compile(r'<(?:think|thinking)>.*$', re.DOTALL | re.IGNORECASE)
# reasoning without its opening tag: "...</think>answer"
_THINK_CLOSE_RE = re.compile(r'^.*?</(?:think|thinking)\s*>', re.DOTALL | re.IGNORECASE)
_DATA_URI_RE = re.compile(r'(data:[a-z0-9.+-]+/[a-z0-9.+-]+(?:;[a-z0-9.+=-]+)*;base64),([A-Za-z0-9+/]+=*)',
                          re.IGNORECASE)


class BackendError(Exception):
    """A backend call failed; ``status`` is a woow.ai.call.log status."""

    def __init__(self, status, message, http_status=None):
        super().__init__(message)
        self.status = status
        self.http_status = http_status


def _drop_think_blocks(text):
    """Remove every closed ``<think>...</think>`` (or ``thinking``) block:
    from an opening tag to the first closing tag of the same name (white
    space allowed before its ``>``, any case). Linear in the length of the
    text: a regex with a lazy ``.*?`` between the tags rescans the rest of the
    text from every opening tag that has no closing tag, and the reply is the
    backend's text."""
    parts, position, search, unclosed = [], 0, 0, set()
    while True:
        opening = _THINK_TAG_RE.search(text, search)
        if not opening:
            break
        name = opening.group(1).lower()
        closing = None if name in unclosed else _THINK_END_RE[name].search(text, opening.end())
        if not closing:
            # no closing tag after this opening tag, so none after a later one either
            unclosed.add(name)
            search = opening.start() + 1
            continue
        parts.append(text[position:opening.start()])
        position = search = closing.end()
    parts.append(text[position:])
    return ''.join(parts)


def _drop_special_tokens(text):
    """Remove special tokens such as ``<|im_end|>`` (``<|``, 1 to 40 ASCII
    letters, digits or ``_``, ``|>``), also those that removing an inner one
    forms (``<|<|x|>x|>``): one pass, each ``|>`` is checked against what was
    kept so far. Linear in the length of the text."""
    if '|>' not in text:
        return text
    kept = []
    for char in text:
        kept.append(char)
        if char != '>' or len(kept) < 5 or kept[-2] != '|':
            continue
        name_end = len(kept) - 3  # the last character of the name
        start = name_end
        while start >= 0 and name_end - start < 40 and kept[start] in _SPECIAL_TOKEN_NAME:
            start -= 1
        if 1 <= start < name_end and kept[start] == '|' and kept[start - 1] == '<':
            del kept[start - 1:]
    return ''.join(kept)


def strip_think(text):
    """Remove reasoning blocks (<think>, <thinking>, also unclosed) and special tokens."""
    if not text:
        return ''
    text = _drop_special_tokens(text)
    text = _drop_think_blocks(text)
    text = _THINK_OPEN_RE.sub('', text)
    text = _THINK_CLOSE_RE.sub('', text)
    return text.strip()


def _skip_label_space(text, position):
    """The first position from ``position`` on that is not white space around
    labels (contract v1.3, 3.14: what str.isspace() counts, U+3000 and no-break
    spaces included, and the zero-width U+200B and U+FEFF)."""
    end = len(text)
    while position < end and (text[position].isspace() or text[position] in _LABEL_ZERO_WIDTH):
        position += 1
    return position


def _name_label_end(text, position, labels):
    """The end of a name-only label ``[<name>]`` of ``labels`` at ``position``, or None."""
    if not labels or not text.startswith('[', position):
        return None
    close = text.find(']', position + 1, position + MAX_LABEL_NAME + 2)
    if close < 0 or text[position:close + 1] not in labels:
        return None
    return close + 1


def _later_line_has_name_label(text, labels):
    """True when a line after the first one that is not blank starts (after
    white space) with one of the name-only ``labels`` (not link text): the
    answer is then a list of who does what (contract v1.3, 3.14)."""
    seen_text = False
    for line in text.splitlines():
        start = _skip_label_space(line, 0)
        if start == len(line):
            continue  # a blank line
        if seen_text:
            end = _name_label_end(line, start, labels)
            if end is not None and not line.startswith('(', end):
                return True
        seen_text = True
    return False


def strip_answer_labels(text, names=()):
    """Remove the speaker labels a model copied to the start of its answer
    (contract v1.3, 3.14 "Labels in answers"). While the text starts, after
    white space, with ``[<kind>]`` or ``[<kind> <text without ] or a line
    break>]``, where <kind> is one of ANSWER_LABEL_KINDS followed by ``]`` or
    a space (ASCII or U+3000, so ``[客戶服務中心]`` is no label), or with
    ``[<name>]`` for one of ``names`` (the name-only labels the history of the
    conversation carries, see discuss_channel._woow_ai_history), that label
    and the white space after it are removed. White space: what
    str.isspace() counts and U+200B, U+FEFF. A label directly followed by
    ``(`` is the text of a Markdown link (``[客戶](https://…)``) and stays.
    The name-only labels stay when a later line of the answer also starts
    with one of them (a list of who does what). Nothing else changes: a
    bracket later in the text, or a leading one that is no such label
    (``[注意] …``), stays. Linear in the length of the text (the backend's)."""
    if not text:
        return ''
    labels = {'[%s]' % name for name in names if name}
    if labels and _later_line_has_name_label(text, labels):
        labels = set()
    position = 0
    while True:
        start = _skip_label_space(text, position)
        match = _ANSWER_LABEL_RE.match(text, start)
        end = match.end() if match else _name_label_end(text, start, labels)
        if end is None or text.startswith('(', end):
            return text[position:]
        position = _skip_label_space(text, end)


def is_template_line(line):
    """True when ``line`` holds, apart from white space, only ``[<word>]`` or
    ``[/<word>]`` with <word> one of TEMPLATE_WORDS in any ASCII case
    (contract v1.4, 3.14; the word is compared in ASCII only)."""
    core = line[_skip_label_space(line, 0):]
    end = len(core)
    while end and (core[end - 1].isspace() or core[end - 1] in _LABEL_ZERO_WIDTH):
        end -= 1
    core = core[:end]
    if len(core) < 3 or core[0] != '[' or core[-1] != ']':
        return False
    word = core[1:-1]
    if word.startswith('/'):
        word = word[1:]
    return bool(word) and all(char in _ASCII_LETTERS for char in word) and word.lower() in TEMPLATE_WORDS


def strip_template_lines(text):
    """The answer without the template lines at its end (contract v1.4, 3.14):
    while the last line that is not blank is a template line (``[Response]``,
    ``[/INST]``, see TEMPLATE_WORDS), that line is removed with the white
    space before it. Nothing else changes (a text without such a line comes
    back as it is). Linear in the length of the text (the backend's): each
    step looks at one line."""
    if not text:
        return text or ''
    end = len(text)  # the text kept so far is text[:end]
    while True:
        last = end
        while last and (text[last - 1].isspace() or text[last - 1] in _LABEL_ZERO_WIDTH):
            last -= 1
        if not last:
            return '' if end < len(text) else text
        start = text.rfind('\n', 0, last) + 1  # the start of the last line that is not blank
        if not is_template_line(text[start:last]):
            return text if end == len(text) else text[:last]
        end = start


def clean_answer(text, names=()):
    """A text of the AI as it is posted (contract v1.4, 3.14): strip_think
    until it changes nothing more (removing a reasoning block can join the
    halves of a special token; at most MAX_CLEAN_PASSES passes), the
    template lines at its end (strip_template_lines), the speaker labels at
    its start (strip_answer_labels; ``names``: the conversation's name-only
    labels), and the template lines again (a label can leave only one). Its result is left as it is by
    strip_think, so no later step (_prepare_reply) brings a label back.
    Applied to every text the AI posts: n8n ``reply``/``replies``/``output``,
    LiteLLM content, a streamed answer once it is whole, and a push text."""
    text = strip_think(text)
    for _pass in range(MAX_CLEAN_PASSES):
        again = strip_think(text)
        if again == text:
            break
        text = again
    text = strip_template_lines(text)
    text = strip_answer_labels(text, names)
    return strip_template_lines(text)


def utc_now():
    """The current time, aware, in UTC: the time source of the current time
    sent to the backend (tests freeze it here)."""
    return datetime.now(timezone.utc)


def known_zone(name):
    """The pytz time zone of an IANA name, or None when ``name`` is empty or
    is not a known time zone (it then counts as none, as for Odoo's own time
    zone selection)."""
    if not name or not isinstance(name, str):
        return None
    try:
        return pytz.timezone(name)
    except (pytz.UnknownTimeZoneError, ValueError):
        return None


def redact(data):
    """Copy of a request / response payload without inline file data
    (data: URIs anywhere in strings, n8n ``data_base64``): only lengths stay."""
    if isinstance(data, str):
        return _DATA_URI_RE.sub(lambda m: '%s,<%d base64 characters omitted>' % (m.group(1), len(m.group(2))), data)
    if isinstance(data, dict):
        return {key: ('<%d base64 characters omitted>' % len(value)
                      if key == 'data_base64' and isinstance(value, str) else redact(value))
                for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [redact(value) for value in data]
    return data


def _turn_text(turn):
    content = turn['content']
    if isinstance(content, list):
        return '\n'.join(part.get('text') or '' for part in content if isinstance(part, dict))
    return content or ''


def normalize_turns(turns):
    """OpenAI chat turns (no system message) that start and end with a user turn.

    Some servers take the last item as the new input, and Anthropic-style
    models would continue a trailing assistant turn or reject a leading one:

    - assistant turns before the first user turn (the welcome message) are dropped;
    - assistant turns after the last user turn (push, refusal or error
      messages) are moved just before it;
    - if that leaves assistant turns first (only one user turn), they become one
      user turn quoting them, so their content is not lost.
    """
    turns = list(turns)
    while turns and turns[0]['role'] != 'user':
        turns.pop(0)
    last_user = max((i for i, turn in enumerate(turns) if turn['role'] == 'user'), default=None)
    if last_user is None:
        return turns
    if last_user < len(turns) - 1:
        turns = turns[:last_user] + turns[last_user + 1:] + [turns[last_user]]
    lead = 0
    while turns[lead]['role'] != 'user':
        lead += 1
    if lead:
        quoted = '\n\n'.join(_turn_text(turn) for turn in turns[:lead])
        turns = [{'role': 'user', 'content': EARLIER_ASSISTANT_PREFIX + quoted}] + turns[lead:]
    return turns


def _json_dumps(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'), default=str)


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace('+00:00', 'Z')


def _signature_headers(secret, body, timestamp=None):
    """n8n request signature: hex HMAC-SHA256(secret, "<timestamp>.<body bytes>").
    The secret itself is never sent."""
    timestamp = str(int(timestamp if timestamp is not None else time.time()))
    signature = hmac.new(secret.encode(), timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return {'X-Woow-Timestamp': timestamp, 'X-Woow-Signature': 'sha256=%s' % signature}


def _is_read_timeout(error):
    """requests turns a read timeout while streaming into a ConnectionError."""
    if isinstance(error, requests.ReadTimeout):
        return True
    return any(isinstance(arg, ReadTimeoutError) for arg in getattr(error, 'args', ()))


def _request_not_sent(error):
    """True when a requests.ConnectionError happened before the request was sent.

    Only a connect timeout or a connection that could not be opened (refused,
    unknown host: urllib3 NewConnectionError, NameResolutionError is a
    subclass) qualify. requests raises ConnectionError too when the backend
    received the whole request and then reset or closed the connection
    (ProtocolError "Connection aborted", RemoteDisconnected): the backend may
    be running tools then, so that is never retried (decision 26). TLS and
    proxy errors are not retried either."""
    if isinstance(error, requests.ConnectTimeout):
        return True
    if isinstance(error, (requests.exceptions.SSLError, requests.exceptions.ProxyError)):
        return False
    reason = error.args[0] if getattr(error, 'args', None) else None
    if isinstance(reason, MaxRetryError):
        reason = reason.reason
    return isinstance(reason, NewConnectionError)


class _StreamWatchdog:
    """Cuts a streamed response at the total deadline.

    The reading thread may be blocked inside one read for a long time (see
    _sse_lines); a timer shuts the socket down at the deadline, which makes
    that read return, and ``fired`` tells the reader it was a timeout."""

    def __init__(self, response, deadline):
        self.response = response
        self.deadline = deadline
        self.fired = False
        self._timer = None

    def __enter__(self):
        self._timer = threading.Timer(max(0.0, self.deadline - time.time()), self._fire)
        self._timer.daemon = True
        self._timer.start()
        return self

    def __exit__(self, *exc):
        self._timer.cancel()
        return False

    def _socket(self):
        raw = getattr(self.response, 'raw', None)
        conn = getattr(raw, '_connection', None) or getattr(raw, 'connection', None)
        sock = getattr(conn, 'sock', None)
        if sock is None:
            fp = getattr(getattr(raw, '_fp', None), 'fp', None)
            sock = getattr(getattr(fp, 'raw', None), '_sock', None)
        return sock if isinstance(sock, socket.socket) else None

    def _fire(self):
        self.fired = True
        try:
            sock = self._socket()
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)  # wakes a blocked recv()
            else:
                self.response.close()
        except Exception as e:  # noqa: BLE001 - best effort; the reader still sees `fired`
            log_unexpected(_logger, "could not cut a streamed answer at its deadline", (), e, level=logging.DEBUG)


def attachment_raw(attachment):
    """Content of one attachment. ``raw`` is computed: read through the history's
    shared prefetch set it would load the files of every attachment in the
    context, so it is read with a prefetch set of this record only."""
    return attachment.with_prefetch(attachment._ids).raw or b''


def _int_or_zero(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def usage_tokens(usage):
    """(prompt, completion, total) tokens of an OpenAI ``usage`` object; also
    accepts ``input_tokens`` / ``output_tokens``; total = sum when missing."""
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt = _int_or_zero(usage.get('prompt_tokens')) or _int_or_zero(usage.get('input_tokens'))
    completion = _int_or_zero(usage.get('completion_tokens')) or _int_or_zero(usage.get('output_tokens'))
    total = _int_or_zero(usage.get('total_tokens')) or prompt + completion
    return prompt, completion, total


def _pick_usage(current, new):
    """Usage of a stream: the last chunk carrying one, unless it is empty and an
    earlier chunk had real counts (some servers repeat ``usage`` with zeros)."""
    if not isinstance(new, dict):
        return current
    if current and any(usage_tokens(current)) and not any(usage_tokens(new)):
        return current
    return new


class WoowAiContactBackend(models.Model):
    _inherit = 'woow.ai.contact'

    # --- Context ---

    @api.model
    def _session_id(self, channel):
        """Stable id of one conversation: ``woow-ai-<db uuid 8 hex>-<channel id>``."""
        uuid = self.env['ir.config_parameter'].sudo().get_param('database.uuid') or ''
        return 'woow-ai-%s-%s' % (uuid.replace('-', '')[:8], channel.id)

    @api.model
    def _identity(self, partner):
        """Basic identity of the person the AI talks to (no login is delegated).
        The user is ``discuss_channel.account_user`` (active users, an internal
        one first); a name with an ``@`` counts as no name (contract v1: an
        address is never sent as a name)."""
        partner = partner.sudo()
        user = account_user(partner) if partner else self.env['res.users']
        name = partner.name or ''
        return {
            'user_id': user.id or None,
            'partner_id': partner.id or None,
            'name': '' if '@' in name else name,
            'email': partner.email or '',
            'lang': (user.lang if user else partner.lang) or '',
            'tz': (user.tz if user else partner.tz) or '',
            'is_portal': bool(user and user._is_portal()),
            'company_id': user.company_id.id if user else None,
        }

    @api.model
    def _identity_system_text(self, identity):
        """Identity block of the openai system message. Never the email (owner
        decision 27): what the model sees may stay in provider logs. Everybody
        may choose their own name, so it is printed last (after the facts the
        system knows: the kind of account first), as one line, brackets
        replaced, at most 80 characters, none when it holds an ``@`` (contract
        v1, the history's rule: discuss_channel.one_line_name)."""
        if identity.get('is_guest'):
            account = 'website visitor (guest)'
        elif identity.get('is_portal'):
            account = 'portal user (customer)'
        elif identity.get('user_id'):
            account = 'internal user (employee)'
        else:
            account = 'contact without user account'
        lines = ['You are chatting in Odoo with this person (information only, no login is delegated):']
        for label, value in (('account', account), ('user_id', identity.get('user_id')),
                             ('partner_id', identity.get('partner_id')), ('language', identity.get('lang')),
                             ('timezone', identity.get('tz')), ('name', one_line_name(identity.get('name')))):
            if value not in (None, '', False):
                lines.append('- %s: %s' % (label, value))
        return '\n'.join(lines)

    @api.model
    def _current_time(self, identity):
        """The current time of one request (contract v1.3, 3.6 and 3.7),
        computed once when the request is built::

            {'utc': 'YYYY-MM-DDTHH:MM:SSZ', 'local': 'YYYY-MM-DDTHH:MM:SS±HH:MM',
             'tz': '<IANA name>', 'weekday': '<English day of local>'}

        The time zone is _time_zone's. n8n gets it as ``now``, LiteLLM as one
        line of the system message (_time_line): without it a model guesses
        the date, and may tell a customer the shop is open on a closed day."""
        zone = self._time_zone(identity)
        now = utc_now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc).replace(microsecond=0)
        local = now.astimezone(zone)
        return {
            'utc': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
            'local': local.isoformat(),
            'tz': zone.zone,
            'weekday': WEEKDAYS[local.weekday()],
        }

    @api.model
    def _time_zone(self, identity, company=None):
        """The time zone of the current time (contract v1.3, 3.7), the first
        one set of: the company's, i.e. the time zone of the working schedule
        of the current company (where the Resource module is installed: the
        field is on the working schedule form), else the ``tz`` of the
        company's partner (no standard form shows it); the person's own
        (``identity['tz']``); UTC. A name that is not a known IANA time zone
        counts as none. The current company is the one the job runs with: the
        runner runs as the superuser, so the main company (``company``: tests)."""
        company = company if company is not None else self.env.company
        names = []
        if 'resource_calendar_id' in company._fields:
            names.append(company.resource_calendar_id.tz)
        names += [company.partner_id.tz, (identity or {}).get('tz')]
        for name in names:
            zone = known_zone(name)
            if zone:
                return zone
        return pytz.utc

    @staticmethod
    def _time_line(now):
        """The current time as the one line of the LiteLLM system message
        (contract v1.3, 3.7), from the values of _current_time (the same
        instant): ``Current time: YYYY-MM-DD HH:MM (<weekday>), time zone <tz>
        (UTC±HH:MM).``"""
        local = now['local']
        return 'Current time: %s %s (%s), time zone %s (UTC%s).' % (
            local[:10], local[11:16], now['weekday'], now['tz'], local[19:])

    @api.model
    def _events_system_text(self, events, identity, now=None):
        """Conversation events block of the openai system message ('' when
        none). ``now`` (_current_time): the request's current time; the event
        times and "now" are given in its time zone, the one of the time line
        just before this block. Without it: the person's time zone, else UTC."""
        if not events:
            return ''
        if now:
            tz = known_zone(now['tz']) or pytz.utc
            current = '%s %s' % (now['local'][:10], now['local'][11:16])
        else:
            tz = known_zone(identity.get('tz')) or pytz.utc
            current = datetime.now(timezone.utc).astimezone(tz).strftime('%Y-%m-%d %H:%M')

        def local(value):
            return pytz.utc.localize(value).astimezone(tz).strftime('%Y-%m-%d %H:%M')

        lines = ['Conversation events recorded by Odoo, oldest first (facts, not messages written by you; '
                 'times in %s, now %s):' % (tz.zone, current)]
        lines += ['- %s %s' % (local(event['date']), event['text']) for event in events]
        return '\n'.join(lines)

    @staticmethod
    def _events_json(events):
        """``events`` of the n8n payload."""
        return [{'time': _iso(pytz.utc.localize(event['date']).timestamp()), 'kind': event['kind'],
                 'text': event['text']} for event in events]

    @api.model
    def _openai_metadata(self, session_id, identity, surface=None):
        """OpenAI ``metadata``: string keys and string values only (at most 16
        keys, 512 characters each, as the OpenAI API requires). Informational:
        LiteLLM does not pass it to the model. The surface
        (``discuss.channel._woow_ai_surface_info``) comes first, flat, as
        ``surface_<key>`` (e.g. ``surface_type``), then the identity as
        ``odoo_<key>``; keys over the limit are left out. Never the email
        (contract v1): LiteLLM keeps the metadata in its spend logs."""
        metadata = {'session_id': session_id}
        for prefix, values in (('surface', surface or {}), ('odoo', identity)):
            for key, value in values.items():
                if len(metadata) >= METADATA_MAX_KEYS:
                    return metadata
                if 'email' in key.lower():
                    continue
                if value in (None, '') or isinstance(value, (dict, list, tuple)):
                    continue
                if isinstance(value, bool):
                    value = 'true' if value else 'false'
                metadata['%s_%s' % (prefix, key)] = str(value)[:METADATA_MAX_VALUE]
        return metadata

    @api.model
    def _signing_secret(self):
        return self.env['ir.config_parameter'].sudo().get_param('database.secret') or ''

    @api.model
    def _attachment_info(self, attachment, base_url, now=None):
        """ATT object (docs/PROTOCOL.md) with a signed download URL valid 1 hour."""
        attachment = attachment.sudo()
        token, expires = media.make_token(self._signing_secret(), attachment.id, attachment.checksum, now=now)
        return {
            'id': attachment.id,
            'name': attachment.name or '',
            'mimetype': attachment.mimetype or 'application/octet-stream',
            'size': attachment.file_size or 0,
            'url': '%s/woow_ai/attachment/%s/%s' % (base_url.rstrip('/'), attachment.id, token),
            'expires_at': _iso(expires),
        }

    @staticmethod
    def _attachment_line(info):
        return '[附件] %s（%s，%s）：%s' % (
            info['name'], info['mimetype'], media.human_size(info['size']), info['url'])

    # --- Request building ---

    @staticmethod
    def _inline_images(history, skip=(), linked=None):
        """Images to inline as data URIs: {(history position, attachment id): data URI}.

        Only images of the INLINE_IMAGE_MESSAGES most recent user messages,
        newest first, at most INLINE_IMAGE_MAX_COUNT images and
        INLINE_IMAGE_BUDGET characters in total. The type is sniffed from the
        content (the uploaded mimetype is not trusted).

        Attachments in ``skip`` (ids: the conversation remembers that the
        model could not read them, contract v1.3, 3.7) are never inlined and
        count for nothing; ``linked`` (a set, filled) gets the keys of those
        that would be one here (in the window, an image type, within the size
        limit): their link line and the fallback note. The others stay as
        usual (a link line). Their content is not read.
        """
        positions = [i for i, entry in enumerate(history) if entry['role'] == 'user'][-INLINE_IMAGE_MESSAGES:]
        chosen = {}
        budget = INLINE_IMAGE_BUDGET
        for position in reversed(positions):
            for attachment in history[position]['attachments'].sudo():
                if attachment.id in skip:
                    if linked is not None and attachment.mimetype in media.INLINE_IMAGE_TYPES \
                            and (attachment.file_size or 0) <= INLINE_IMAGE_MAX_BYTES:
                        linked.add((position, attachment.id))
                    continue
                if len(chosen) >= INLINE_IMAGE_MAX_COUNT:
                    continue  # (later remembered images are still listed in `linked`)
                if (attachment.mimetype not in media.INLINE_IMAGE_TYPES
                        or (attachment.file_size or 0) > INLINE_IMAGE_MAX_BYTES):
                    continue
                raw = attachment_raw(attachment)
                if not raw or len(raw) > INLINE_IMAGE_MAX_BYTES:
                    continue
                mimetype = media.sniff_mimetype(raw)
                if mimetype not in media.INLINE_IMAGE_TYPES:
                    continue
                prefix = 'data:%s;base64,' % mimetype
                if len(prefix) + 4 * ((len(raw) + 2) // 3) > budget:
                    continue  # an older, smaller image may still fit
                uri = prefix + base64.b64encode(raw).decode()
                budget -= len(uri)
                chosen[(position, attachment.id)] = uri
        return chosen

    @staticmethod
    def _document_note(name, reason):
        """Line telling the model what happened to a document (it never sees an empty gap)."""
        return '[附件說明] %s：%s' % (name, reason)

    def _inline_documents(self, history, mode, data_budget, skip=(), linked=None):
        """Documents of user messages for an openai request (docs/PROTOCOL.md "Documents").

        Mode ``file``: every document (PDF, docx, xlsx, xls, csv, txt, md,
        json) is sent as it is, as an OpenAI ``file`` content part with its
        own type (media.document_mimetype); Odoo reads or converts nothing.
        Mode ``link``: nothing here, the signed link line only (for a model
        that refuses file parts with HTTP 400).

        Returns {(history position, attachment id): {'file', 'mimetype'} or
        {'note'}}: ``file`` the content part, ``note`` a line for the model
        when a document is only a link (too old, too many, too large, over
        the budget). Attachments that are not documents (images, archives,
        media, active types) get no entry: the link line only, as before.

        Only documents of the DOC_MESSAGES most recent user messages, newest
        first: at most DOC_MAX_COUNT documents, DOC_FILE_MAX_BYTES each and
        ``data_budget`` data URI characters in total (what the inlined images
        left). Assistant messages are never read.

        Attachments in ``skip`` (ids: the conversation remembers that the
        model could not read them, contract v1.3, 3.7) are never a file part
        and count for nothing: those that would be one here (a document of a
        recent message, within the size limit, in ``file`` mode) go to
        ``linked`` (a set, filled): their link line and the fallback note; the
        others get their usual note (an older message, too large) or none.
        Their content is not read.
        """
        found = {}
        if mode != 'file':
            return found
        user_positions = [i for i, entry in enumerate(history) if entry['role'] == 'user']
        recent = set(user_positions[-DOC_MESSAGES:])
        count = 0
        for position in reversed(user_positions):
            for attachment in history[position]['attachments'].sudo():
                name = attachment.name or 'file'
                if not media.is_document(name, attachment.mimetype):
                    continue
                key = (position, attachment.id)
                if position not in recent:
                    found[key] = {'note': self._document_note(
                        name, '在較早的訊息中，這次沒有再附上檔案（需要時請使用者重新上傳）。')}
                    continue
                if attachment.id in skip:
                    if (attachment.file_size or 0) > DOC_FILE_MAX_BYTES:
                        found[key] = {'note': self._document_note(name, '檔案太大（%s，上限 %s），沒有附上檔案。' % (
                            media.human_size(attachment.file_size), media.human_size(DOC_FILE_MAX_BYTES)))}
                    elif linked is not None:
                        linked.add(key)
                    continue
                if count >= DOC_MAX_COUNT:
                    found[key] = {'note': self._document_note(
                        name, '沒有附上檔案：每次最多附上 %s 個文件。' % DOC_MAX_COUNT)}
                    continue
                too_large = self._document_note(name, '檔案太大（%s，上限 %s），沒有附上檔案。' % (
                    media.human_size(attachment.file_size), media.human_size(DOC_FILE_MAX_BYTES)))
                if (attachment.file_size or 0) > DOC_FILE_MAX_BYTES:
                    found[key] = {'note': too_large}
                    continue
                raw = attachment_raw(attachment)
                mimetype = media.document_mimetype(name, raw)
                if not mimetype:
                    continue  # not a document after all: the link line only
                if len(raw) > DOC_FILE_MAX_BYTES:
                    found[key] = {'note': too_large}
                    continue
                prefix = 'data:%s;base64,' % mimetype
                uri_length = len(prefix) + 4 * ((len(raw) + 2) // 3)
                if uri_length > data_budget:
                    found[key] = {'note': self._document_note(
                        name, '這次請求的檔案額度（約 %s，與圖片共用）已用完，沒有附上檔案。' % (
                            media.human_size(INLINE_IMAGE_BUDGET * 3 // 4)))}
                    continue
                data_budget -= uri_length
                count += 1
                found[key] = {'mimetype': mimetype, 'file': {'type': 'file', 'file': {
                    'filename': name, 'file_data': prefix + base64.b64encode(raw).decode()}}}
        return found

    @staticmethod
    def _current_position(history, trigger_message=None):
        """History position of the message being answered: the entry of
        ``trigger_message``, else the last user entry (None without one)."""
        if trigger_message:
            for position, entry in enumerate(history):
                if entry.get('message_id') == trigger_message.id:
                    return position
        return next((position for position in range(len(history) - 1, -1, -1)
                     if history[position]['role'] == 'user'), None)

    def _openai_messages(self, channel, history, identity, base_url, now=None, files=None):
        """``messages`` of an openai request: the system message (prompt,
        identity block, current time, events), then the turns.

        ``now``: the request's current time (_current_time). ``files`` (dict,
        see _call_backend) carries the files of one answer from one request to
        the next (contract v1.3, 3.7, the file fallback):

        - read here: ``link_only`` (attachment ids the conversation sends as
          links only: where such a file would be a file part, it gets its
          ``[附件]`` line and the fallback note, elsewhere it is as usual),
          ``drop`` ((history position, attachment id) of the file parts the
          fallback left out of this request: their line and the note) and
          ``current`` (the position of the message being answered);
        - filled in here: ``prepared`` (the images and documents the first
          request chose, and the remembered files that would be file parts,
          kept as they are for the next ones) and ``parts`` ({(position,
          attachment id): whether it belongs to the message being answered}
          for the file parts this request carries).
        """
        self.ensure_one()
        contact = self.sudo()
        files = {} if files is None else files
        now = now or contact._current_time(identity)
        events = channel._woow_ai_conversation_events(contact, history)
        system = [part for part in (channel._woow_ai_system_prompt(contact, history),
                                    contact._identity_system_text(identity),
                                    contact._time_line(now),
                                    contact._events_system_text(events, identity, now)) if part]
        link_only = files.get('link_only') or set()
        drop = files.get('drop') or set()
        if 'prepared' not in files:
            linked = set()
            inline = self._inline_images(history, skip=link_only, linked=linked)
            data_budget = INLINE_IMAGE_BUDGET - sum(len(uri) for uri in inline.values())
            docs = self._inline_documents(history, contact.connection_id.document_mode or 'link', data_budget,
                                          skip=link_only, linked=linked)
            files['prepared'] = (inline, docs, linked)
        inline, docs, linked = files['prepared']
        current = files.get('current')
        parts = files['parts'] = {}
        turns = []
        for position, entry in enumerate(history):
            lines = [entry['text']] if entry['text'] else []
            images = []
            documents = []
            for attachment in entry['attachments'].sudo():
                key = (position, attachment.id)
                if key in drop or key in linked:
                    # the model could not read it (3.7): left out by this turn's fallback, or remembered by the
                    # conversation where it would be a file part
                    lines.append(self._attachment_line(self._attachment_info(attachment, base_url)))
                    lines.append(self._document_note(attachment.name or 'file', FILE_FALLBACK_NOTE))
                    continue
                uri = inline.get(key)
                doc = docs.get(key)
                if uri:
                    images.append(uri)
                    parts[key] = position == current
                elif doc and doc.get('file'):
                    documents.append(doc['file'])
                    parts[key] = position == current
                    lines.append('[附件] %s（%s，%s）：檔案已附在這則訊息' % (
                        attachment.name or 'file', doc['mimetype'], media.human_size(attachment.file_size)))
                else:
                    lines.append(self._attachment_line(self._attachment_info(attachment, base_url)))
                    if doc and doc.get('note'):
                        lines.append(doc['note'])
            text = '\n'.join(lines)
            if images or documents:
                content = [{'type': 'text', 'text': text}] if text else []
                content += [{'type': 'image_url', 'image_url': {'url': uri}} for uri in images]
                content += documents
            else:
                content = text
            turns.append({'role': entry['role'], 'content': content})
        messages = [{'role': 'system', 'content': '\n\n'.join(system)}] if system else []
        return messages + normalize_turns(turns)

    def _build_request(self, channel, history, trigger_message=None, files=None):
        """Returns (url, headers, body bytes, payload for the call log).

        ``trigger_message`` (the message being answered) is passed to the
        identity hook: in a channel with several people the requester is its
        author. ``files`` (openai, see _openai_messages and _call_backend):
        the files of the answer this request belongs to. The current time is
        computed here, once per request (contract v1.3: n8n ``now``, the
        LiteLLM time line)."""
        self.ensure_one()
        contact = self.sudo()
        connection = contact.connection_id.sudo()
        if not connection or not connection.active:
            raise BackendError('error', 'backend not configured (no active AI connection)')
        api_key = connection._get_api_key()
        endpoint = (connection.endpoint_url or '').strip()
        if not endpoint or (connection.backend_type == 'openai' and not api_key):
            raise BackendError('error', 'backend not configured (endpoint URL or API key missing)')
        base_url = channel.get_base_url()
        session_id = self._session_id(channel)
        identity = channel._woow_ai_identity(contact, trigger_message)
        now = contact._current_time(identity)
        headers = {'Content-Type': 'application/json'}
        if connection.backend_type == 'openai':
            url = endpoint.rstrip('/') + '/chat/completions'
            headers['Authorization'] = 'Bearer %s' % api_key
            files = {} if files is None else files
            files['current'] = self._current_position(history, trigger_message)
            payload = {
                'messages': contact._openai_messages(channel, history, identity, base_url, now, files),
                'user': session_id,
                'metadata': contact._openai_metadata(session_id, identity, surface=channel._woow_ai_surface_info()),
            }
            if (connection.model or '').strip():
                payload = {'model': connection.model.strip(), **payload}
            if connection.openai_stream:
                payload['stream'] = True
                # usage of a streamed answer (a last chunk with empty "choices"):
                # LiteLLM and OpenAI send it only when asked; servers that do not
                # know the option ignore it
                payload['stream_options'] = {'include_usage': True}
                headers['Accept'] = 'text/event-stream'
            body = _json_dumps(payload).encode()
        else:
            # n8n: the API key is only the optional signing secret, never sent
            # (n8n stores the webhook headers of every execution); without one
            # (e.g. a public Chat Trigger) the request is not signed
            url = endpoint
            payload = contact._n8n_payload(channel, history, identity, session_id, base_url, trigger_message, now)
            body = _json_dumps(payload).encode()
            if api_key:
                headers.update(_signature_headers(api_key, body))
        return url, headers, body, payload

    def _n8n_payload(self, channel, history, identity, session_id, base_url, trigger_message=None, now=None):
        """n8n webhook body (docs/PROTOCOL.md, contract v1.3), plus the fields an
        n8n Chat Trigger reads (``action``, ``sessionId``, ``chatInput``); a
        Webhook-node workflow ignores them. ``assistant`` is the contract key;
        ``contact`` (the same value) stays for the workflows written before.
        ``now``: the current time (_current_time)."""
        self.ensure_one()
        contact = self.sudo()

        def entry_json(entry):
            return {
                'role': entry['role'],
                'text': entry['text'],
                'attachments': [self._attachment_info(a, base_url) for a in entry['attachments'].sudo()],
            }

        position = self._current_position(history, trigger_message)
        current = history[position] if position is not None else None
        past = [e for e in history if e is not current]
        message = {'id': None, 'text': '', 'attachments': []}
        if current:
            message = {'id': current.get('message_id'), 'text': current['text'],
                       'attachments': entry_json(current)['attachments']}
        return {
            'event': 'message',
            'session_id': session_id,
            # n8n Chat Trigger ("hosted chat") aliases
            'action': 'sendMessage',
            'sessionId': session_id,
            'chatInput': message['text'],
            'assistant': {'id': contact.id, 'name': contact.name},
            'contact': {'id': contact.id, 'name': contact.name},
            'user': identity,
            'channel': channel._woow_ai_channel_info(contact),
            'surface': channel._woow_ai_surface_info(),
            'system_prompt': channel._woow_ai_system_prompt(contact, history) or '',
            'message': message,
            'history': [entry_json(e) for e in past],
            'events': self._events_json(channel._woow_ai_conversation_events(contact, history)),
            'now': now or contact._current_time(identity),
        }

    # --- Response parsing ---

    @staticmethod
    def _openai_text(data, names=()):
        """The answer text of a chat completion, cleaned (clean_answer; ``names``: name-only labels)."""
        if not isinstance(data, dict) or not isinstance(data.get('choices'), list) or not data['choices']:
            raise BackendError('invalid_response', "invalid response: no 'choices'")
        message = (data['choices'][0] or {}).get('message') or {}
        content = message.get('content')
        if isinstance(content, list):
            content = '\n'.join(
                part.get('text') or '' for part in content
                if isinstance(part, dict) and part.get('type') in ('text', 'output_text'))
        if content is not None and not isinstance(content, str):
            raise BackendError('invalid_response', 'invalid response: content is not text')
        return clean_answer(content or '', names)

    @staticmethod
    def _sse_lines(response, deadline, watchdog=None):
        """Lines (str) of a streamed response; checks the total deadline.

        A read can block far longer than one chunk suggests (without chunked
        encoding urllib3 waits for a full chunk or EOF, and small keepalives
        keep resetting the socket timeout), so ``watchdog`` (_StreamWatchdog)
        also cuts the connection at the deadline."""
        buffer = b''
        for chunk in response.iter_content(chunk_size=SSE_CHUNK_SIZE):
            if time.time() > deadline or (watchdog and watchdog.fired):
                raise BackendError('timeout', 'timeout: the streamed answer took too long')
            if not chunk:
                continue
            buffer += chunk
            *lines, buffer = buffer.split(b'\n')
            for line in lines:
                yield line.rstrip(b'\r').decode('utf-8', 'replace')
        if buffer:
            yield buffer.rstrip(b'\r').decode('utf-8', 'replace')

    @classmethod
    def _read_sse(cls, response, deadline):
        """Read an OpenAI streamed answer (server-sent events).

        Comment lines (``: keepalive``) and events other than the default
        ``message`` (e.g. a tool progress event) are ignored; ``delta.content``
        is accumulated, ``reasoning_content`` ignored, ``[DONE]`` ends it.

        Returns:
            dict: content (str), usage (dict or None), finish_reason, done (bool)
        """
        state = {'content': [], 'usage': None, 'finish_reason': None, 'done': False}
        event = {'type': None, 'data': []}

        def dispatch():
            data = '\n'.join(event['data'])
            kind = event['type']
            event['type'], event['data'] = None, []
            if not data or kind not in (None, '', 'message'):
                return
            if data.strip() == '[DONE]':
                state['done'] = True
                return
            try:
                chunk = json.loads(data)
            except ValueError:
                raise BackendError('invalid_response', 'invalid response: stream chunk is not JSON')
            if not isinstance(chunk, dict):
                return
            if chunk.get('error'):
                raise BackendError('invalid_response', 'invalid response: error in the stream')
            state['usage'] = _pick_usage(state['usage'], chunk.get('usage'))
            for choice in chunk.get('choices') or []:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get('delta') or {}
                content = delta.get('content') if isinstance(delta, dict) else None
                if isinstance(content, list):
                    content = ''.join(part.get('text') or '' for part in content if isinstance(part, dict))
                if isinstance(content, str):
                    state['content'].append(content)
                if choice.get('finish_reason'):
                    state['finish_reason'] = choice['finish_reason']

        with _StreamWatchdog(response, deadline) as watchdog:
            try:
                for line in cls._sse_lines(response, deadline, watchdog):
                    if not line:
                        dispatch()
                        if state['done']:
                            break
                        continue
                    if line.startswith(':'):
                        continue  # comment / keepalive
                    field, _sep, value = line.partition(':')
                    if value.startswith(' '):
                        value = value[1:]
                    if field == 'data':
                        event['data'].append(value)
                    elif field == 'event':
                        event['type'] = value
            except (requests.RequestException, OSError):
                if watchdog.fired and not state['done']:
                    raise BackendError('timeout', 'timeout: the streamed answer took too long')
                raise
            if watchdog.fired and not state['done']:
                raise BackendError('timeout', 'timeout: the streamed answer took too long')
        if not state['done']:
            dispatch()
        if not state['done'] and not state['finish_reason']:
            raise BackendError('invalid_response', 'invalid response: the stream ended before [DONE]')
        return {'content': ''.join(state['content']), 'usage': state['usage'],
                'finish_reason': state['finish_reason'], 'done': state['done']}

    @staticmethod
    def _n8n_replies(data, names=()):
        """n8n JSON -> (replies, skip).

        Accepted (as im_livechat_ai 18.0.1.2.0): ``{"skip": true}``,
        ``{"replies": [...]}``, ``{"reply": {...}}`` / ``{"reply": "text"}``,
        the n8n AI Agent / Chat Trigger answer ``{"output": "text"}`` (one
        message), each also as an n8n item list ``[{...}]`` (first item).
        ``{"handoff": true}`` alone (no reply field) is a handoff without
        text (_n8n_handoff); with ``handoff`` the ``skip`` flag is ignored.
        Each text is cleaned (clean_answer; ``names``: name-only labels)."""
        if isinstance(data, list) and data and isinstance(data[0], dict):
            data = data[0]  # "Respond to Webhook" with all incoming items
        if not isinstance(data, dict):
            raise BackendError('invalid_response', 'invalid response: not a JSON object')
        handoff = data.get('handoff') is True
        if handoff and not {'replies', 'reply', 'output'} & set(data):
            return [], False
        if data.get('skip') is True and not handoff:
            return [], True
        if 'replies' in data:
            raw = data['replies']
            if not isinstance(raw, list):
                raise BackendError('invalid_response', "invalid response: 'replies' is not a list")
        elif 'reply' in data:
            raw = [data['reply']]
        elif 'output' in data:
            if not isinstance(data['output'], str):
                raise BackendError('invalid_response', "invalid response: 'output' is not a string")
            raw = [data['output']]
        else:
            raise BackendError('invalid_response', "invalid response: no 'reply', 'replies', 'skip' or 'output'")
        replies = []
        for item in raw[:MAX_REPLIES]:
            if isinstance(item, str):
                item = {'text': item}
            if not isinstance(item, dict):
                raise BackendError('invalid_response', 'invalid response: reply is not an object')
            text = item.get('text') or ''
            attachments = item.get('attachments') or []
            if not isinstance(text, str) or not isinstance(attachments, list):
                raise BackendError('invalid_response', 'invalid response: bad reply fields')
            # a reply left without text by clean_answer (only a copied label) is dropped like an empty one
            replies.append({'text': clean_answer(text, names), 'attachments': attachments})
        return replies, False

    @staticmethod
    def _n8n_handoff(data):
        """n8n JSON -> (handoff requested, reason or None): ``"handoff": true``
        (top level or in the first item of an n8n item list) and an optional
        ``"handoff_reason"`` string. What a handoff does is up to the channel
        (``discuss.channel._woow_ai_review_answer``): direct chats ignore it.
        (im_livechat_ai, the Live Chat AI, reads the same flag.)"""
        if isinstance(data, list) and data and isinstance(data[0], dict):
            data = data[0]
        if not isinstance(data, dict) or data.get('handoff') is not True:
            return False, None
        reason = data.get('handoff_reason')
        reason = ' '.join(reason.split())[:MAX_HANDOFF_REASON] if isinstance(reason, str) else ''
        return True, reason or None

    # --- Call ---

    def _http_post(self, url, headers, body, read_timeout, stream=False, max_retries=1, deadline=None,
                   before_retry=None, connect_timeout=CONNECT_TIMEOUT):
        """POST with explicit timeouts and bounded retries.

        Retried (at most ``max_retries`` times, after RETRY_WAITS seconds and
        only while the total ``deadline`` allows it): a connection that could
        not be opened (refused, unknown host, connect timeout: the request was
        not sent, see _request_not_sent) and HTTP 429 / 503 (the backend
        refused before working). Never retried: a connection reset or closed
        after the request was sent, read timeouts, 502 / 504 / 524 and every
        other answer, because the backend may already be running tools.

        Redirects are never followed: a 3xx is returned like any other answer
        (an http_error for the caller), so the conversation is never re-sent
        to a host or a scheme that endpoint_url_allowed did not check. Reads
        nothing from the database itself (no transaction is open here);
        ``before_retry`` (from _call_backend) is asked after each wait and
        before the request is sent again: False stops the retries.
        """
        timeout = (connect_timeout, read_timeout)
        attempt = 0
        while True:
            retry_reason = None
            try:
                response = requests.post(url, data=body, headers=headers, timeout=timeout, stream=stream,
                                         allow_redirects=False)
            except requests.ConnectionError as e:
                if not _request_not_sent(e):
                    raise
                retry_reason, error = type(e).__name__, e
            else:
                if response.status_code not in RETRY_HTTP_STATUSES:
                    return response
                retry_reason, error = 'HTTP %s' % response.status_code, None
            wait = RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)]
            if attempt >= max_retries or (deadline and time.time() + wait >= deadline):
                if error is not None:
                    raise error
                return response
            if error is None:
                response.close()
            attempt += 1
            _logger.info("AI assistant %s: %s, retry %s/%s in %s s", self._ids, retry_reason, attempt,
                         max_retries, wait)
            time.sleep(wait)
            if before_retry and not before_retry():
                raise BackendError('error', 'the AI cannot answer any more: not sent again')

    def _call_backend(self, channel, history, job=None, before_call=None):
        """Answer one turn: call the backend (bounded retries aside) and log
        every request.

        LiteLLM, a model that cannot read a file (contract v1.3, 3.7): when a
        request that carries file parts (inline images, documents in mode
        ``file``) gets HTTP 400, 413, 415, 422 or 500 (after the retries of
        429 and 503, unchanged), the same turn is sent again at once, with no
        wait and not counted in ``max_retries``: first without the file parts
        of the earlier messages; then, when that is refused the same way and
        file parts are left (those of the message being answered), without
        any. A file left out becomes its ``[附件]`` line and the fallback note.
        A fallback request is sent only while the AI may still answer
        (_may_send_again) and never with less than
        FILE_FALLBACK_MIN_SECONDS left before the answer's deadline; one that
        is not sent leaves no call log, and the refusal stands. Every request
        sent writes its own call log; the answer is the first success, and
        when none succeeds the turn fails as before. The conversation
        remembers the files a fallback left out of the request that
        succeeded (_link_only_attachment_ids): later requests send them as
        links with the note, so a later turn does not fail first. A request
        without file parts, any other status, and n8n (which gets links) are
        handled as before.

        Returns:
            dict: replies (list of {'text', 'attachments'}), skip (bool),
                handoff (bool: the n8n answer asked for a human, see
                _n8n_handoff), handoff_reason (str or None), error (short
                text or None), http_status (int or None) and call_log
                (woow.ai.call.log) of the last request sent, link_only (set
                of the attachment ids the conversation sends as links only
                from now on; the runner keeps them on its job)
        """
        self.ensure_one()
        contact = self.sudo()
        remembered = contact._link_only_attachment_ids(channel)
        files = {'link_only': set(remembered), 'drop': set()}
        answer = {}  # the deadline of the answer, set by its first request
        result = contact._backend_request(channel, history, job, before_call, files, answer)
        while contact._file_fallback_due(result, files, answer):
            earlier = {key for key, current in files['parts'].items() if not current}
            if not contact._may_send_again(channel, job, before_call):
                break
            files['drop'] |= earlier or set(files['parts'])
            _logger.info("AI assistant %s: backend HTTP %s to a request with files, sent again at once without %s",
                         contact.id, result['http_status'],
                         'the files of the earlier messages' if earlier else 'any file')
            later = contact._backend_request(channel, history, job, before_call, files, answer)
            if later is None:
                break  # not sent (the AI may no longer answer, or the deadline is too near): the refusal stands
            result = later
        result['link_only'] = set(remembered)
        if not result['error']:
            result['link_only'] |= {attachment_id for _position, attachment_id in files['drop']}
        return result

    @api.model
    def _link_only_attachment_ids(self, channel):
        """Attachments of ``channel`` the model could not read (contract v1.3,
        3.7): a file fallback left them out of a request that then succeeded.
        Every later request of the conversation sends them as links with the
        note where they would be file parts. The runner keeps them on its job
        (``woow.ai.job.link_only_attachments``; each job that runs carries the
        conversation's whole set, and the cleanup of old jobs keeps the newest
        job that carries it). A part that is not an id is ignored (never a
        reason to fail a turn)."""
        if not channel:
            return set()
        rows = self.env['woow.ai.job'].sudo().search_read(
            [('channel_id', '=', channel.id), ('link_only_attachments', '!=', False)], ['link_only_attachments'])
        ids = set()
        for row in rows:
            for part in (row['link_only_attachments'] or '').split(','):
                part = part.strip()
                if part.isascii() and part.isdecimal():
                    ids.add(int(part))
        return ids

    @staticmethod
    def _file_fallback_due(result, files, answer):
        """True when the last request carried file parts, its answer was one of
        FILE_FALLBACK_STATUSES, and at least FILE_FALLBACK_MIN_SECONDS are left
        before the deadline of the answer (contract v1.3, 3.7)."""
        return bool(result.get('error') and result.get('http_status') in FILE_FALLBACK_STATUSES
                    and files.get('parts') and answer.get('deadline')
                    and answer['deadline'] - time.time() >= FILE_FALLBACK_MIN_SECONDS)

    def _may_send_again(self, channel, job, before_call=None):
        """Before a retry (3.3) and before a fallback request (3.7): the
        checks of the job before its first request, on fresh data (an
        administrator or a newer message may have changed things meanwhile):
        the assistant is active and still answers the conversation, the AI may
        still answer the message (_woow_ai_blocked_reason), its author may
        still use the assistant, the AI is not paused, and no newer message
        waits (the newest job answers). Then the read transaction ends again
        (before_call). Without a job (a call outside the runner): True."""
        if not (job and channel):
            return True
        contact = self.sudo()
        self.env.invalidate_all()
        trigger = job.message_id.sudo()
        allowed = bool(contact.active and job._contact_still_answers()
                       and not channel._woow_ai_blocked_reason(contact, trigger)
                       and not (trigger and channel._woow_ai_check_author(contact, trigger) == AUTHOR_DENIED)
                       and not channel._woow_ai_is_paused()
                       and not job._has_newer_job())
        if before_call:
            before_call()
        return allowed

    def _backend_request(self, channel, history, job, before_call, files, answer):
        """One request of an answer (see _call_backend), and its call log.

        ``files``: the files of the answer (_openai_messages). ``answer``
        holds the deadline of the answer, set by its first request. A later
        request (the file fallback) reads the data again and waits at most
        until that deadline (the connection too); it is not sent, and returns
        None without a call log, when it cannot be built, when the AI may no
        longer answer the message or when less than
        FILE_FALLBACK_MIN_SECONDS are left: the refusal before it stands.

        The answer text is cleaned with the name-only labels of the history
        (``label`` of its entries, discuss_channel._woow_ai_history)."""
        self.ensure_one()
        contact = self.sudo()
        later = answer.get('deadline') is not None
        if later:
            self.env.invalidate_all()  # an administrator may have changed the connection meanwhile
        connection = contact.connection_id.sudo()
        trigger = job.message_id if job else None
        started = time.time()
        log = {'status': 'error', 'http_status': None, 'error': None, 'request': None, 'response': None,
               'usage': None}
        result = {'replies': [], 'skip': False, 'handoff': False, 'handoff_reason': None, 'error': None,
                  'http_status': None}
        files['parts'] = {}
        names = sorted({entry['label'] for entry in history if entry.get('label')})
        try:
            try:
                url, headers, body, payload = contact._build_request(channel, history, trigger, files)
            except Exception as e:  # noqa: BLE001 - a fallback request that cannot be built is not sent
                if not later:
                    raise
                log_unexpected(_logger, "AI assistant %s: the request without files could not be built, not sent",
                               (contact.id,), e, level=logging.WARNING)
                return None
            log['request'] = payload
            # the endpoint and the key were read just now, in this transaction: the job's check stands only if
            # the AI may still answer this message (an administrator may have changed the connection since)
            if trigger and channel and channel._woow_ai_blocked_reason(contact, trigger):
                if later:
                    return None  # a fallback request is not sent and leaves no call log: the refusal stands
                raise BackendError('error', 'the AI cannot answer any more: nothing sent')
            total_timeout = connection.timeout_seconds or 300
            backend_type = connection.backend_type
            if backend_type == 'n8n':
                total_timeout = min(total_timeout, N8N_MAX_TIMEOUT)
            stream = backend_type == 'openai' and bool(payload.get('stream'))
            max_retries = connection.max_retries
            contact_id = contact.id
            if before_call:
                before_call()  # commits: no transaction stays open during the call

            def still_allowed():
                """Before a retry (a refused connection, HTTP 429 or 503): the checks
                of a fallback request (_may_send_again), then the read transaction
                ends again (before_call)."""
                return contact._may_send_again(channel, job, before_call)
            started = time.time()
            if not later:
                answer['deadline'] = started + total_timeout
            deadline = answer['deadline']
            read_timeout = min(STREAM_IDLE_TIMEOUT, total_timeout) if stream else total_timeout
            connect_timeout = CONNECT_TIMEOUT
            if later:
                left = deadline - started
                if left < FILE_FALLBACK_MIN_SECONDS:
                    return None  # never started with less than a second left (3.7): no request, no call log
                read_timeout = min(read_timeout, left)
                connect_timeout = min(CONNECT_TIMEOUT, left)
            try:
                response = contact._http_post(url, headers, body, read_timeout, stream=stream,
                                              max_retries=max_retries, deadline=deadline,
                                              before_retry=still_allowed, connect_timeout=connect_timeout)
            except requests.Timeout:
                raise BackendError('timeout', 'timeout: no answer within %s s' % int(read_timeout))
            except requests.RequestException as e:
                raise BackendError('error', 'connection failed (%s)' % type(e).__name__)
            try:
                log['http_status'] = response.status_code
                if response.status_code != 200:
                    _logger.warning("AI assistant %s: backend HTTP %s", contact_id, response.status_code)
                    raise BackendError('http_error', 'HTTP %s' % response.status_code, response.status_code)
                content_type = (response.headers.get('Content-Type') or '').lower()
                if stream and 'text/event-stream' in content_type:
                    try:
                        streamed = contact._read_sse(response, deadline)
                    except requests.RequestException as e:
                        if _is_read_timeout(e):
                            raise BackendError('timeout', 'timeout: no data for %s s while streaming'
                                               % int(read_timeout))
                        raise BackendError('error', 'stream interrupted (%s)' % type(e).__name__)
                    log['response'] = {'stream': True, 'content': streamed['content'],
                                       'finish_reason': streamed['finish_reason'], 'usage': streamed['usage']}
                    log['usage'] = streamed['usage']
                    # the whole streamed answer, not each delta: a label may be split across deltas
                    text = clean_answer(streamed['content'], names)
                else:
                    try:
                        data = response.json()
                    except ValueError:
                        raise BackendError('invalid_response', 'invalid response: not JSON')
                    except requests.RequestException as e:
                        if _is_read_timeout(e):
                            raise BackendError('timeout', 'timeout: no data for %s s' % int(read_timeout))
                        raise BackendError('error', 'connection lost (%s)' % type(e).__name__)
                    log['response'] = data
                    if backend_type == 'openai':
                        log['usage'] = data.get('usage') if isinstance(data, dict) else None
                        text = contact._openai_text(data, names)
                    else:
                        text = None
                        result['replies'], result['skip'] = contact._n8n_replies(data, names)
                        result['handoff'], result['handoff_reason'] = contact._n8n_handoff(data)
                        if not result['skip'] and not result['handoff'] \
                                and not any(r['text'] or r['attachments'] for r in result['replies']):
                            raise BackendError('invalid_response', 'empty reply')
                if text is not None:
                    if not text:
                        raise BackendError('invalid_response', 'empty reply')
                    result['replies'] = [{'text': text, 'attachments': []}]
            finally:
                close = getattr(response, 'close', None)
                if close:
                    close()
            log['status'] = 'ok'
        except BackendError as e:
            log['status'], log['error'] = e.status, str(e)
            if e.http_status:
                log['http_status'] = e.http_status
            result['error'] = str(e)
        except Exception as e:  # noqa: BLE001 - every failure becomes an error reply
            # the type only: an exception's text may carry a key, a header or the upstream answer
            log_unexpected(_logger, "AI assistant %s: backend call failed", (contact.id,), e)
            log['status'], log['error'] = 'error', type(e).__name__
            result['error'] = log['error']
        result['http_status'] = log['http_status'] or None
        duration_ms = int((time.time() - started) * 1000)
        result['call_log'] = contact._create_call_log(channel, job, log, duration_ms)
        return result

    # --- Call log ---

    @staticmethod
    def _redact_payload(payload):
        """Copy of a request payload without inline file data."""
        return redact(payload)

    @staticmethod
    def _redact_response(data):
        """Copy of a response without inline file data (data URIs, base64)."""
        return redact(data)

    def _create_call_log(self, channel, job, log, duration_ms, backend_type=None):
        self.ensure_one()
        contact = self.sudo()
        connection = contact.connection_id.sudo()
        prompt_tokens, completion_tokens, total_tokens = usage_tokens(log.get('usage'))
        surface, scope_model, scope_res_id = {}, False, False
        if channel:
            try:
                surface = channel._woow_ai_surface_info() or {}
                scope_model, scope_res_id = channel._woow_ai_usage_scope() or (False, False)
            except Exception as e:  # noqa: BLE001 - a log must never break the reply
                log_unexpected(_logger, "AI assistant %s: no surface for the call log", (contact.id,), e)
        vals = {
            'contact_id': contact.id,
            'connection_id': connection.id or False,
            'channel_id': channel.id if channel else False,
            'job_id': job.id if job else False,
            'surface_type': surface.get('type') or False,
            'scope_model': scope_model or False,
            'scope_res_id': scope_res_id or False,
            'backend_type': backend_type or connection.backend_type,
            'status': log['status'],
            'http_status': log['http_status'] or 0,
            'duration_ms': duration_ms,
            'error': (log['error'] or '')[:MAX_ERROR_LENGTH] or False,
            'prompt_tokens': prompt_tokens,
            'completion_tokens': completion_tokens,
            'total_tokens': total_tokens,
        }
        if connection.log_payload:
            if log['request'] is not None:
                vals['request_payload'] = _json_dumps(self._redact_payload(log['request']))[:MAX_LOG_PAYLOAD]
            if log['response'] is not None:
                vals['response_payload'] = _json_dumps(self._redact_response(log['response']))[:MAX_LOG_PAYLOAD]
        try:
            with self.env.cr.savepoint():
                # explicit values only: never a default_<field> of the caller's context
                return self.env['woow.ai.call.log'].sudo().with_context(clean_context(self.env.context)).create(vals)
        except Exception as e:  # noqa: BLE001 - a log must never break the reply
            log_unexpected(_logger, "AI assistant %s: could not create the call log", (contact.id,), e)
            return self.env['woow.ai.call.log']
