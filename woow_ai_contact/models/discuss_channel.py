# -*- coding: utf-8 -*-
"""Trigger AI replies from Discuss, and build the conversation history.

Core module: direct chats (``channel_type == 'chat'``) with an AI assistant
whose direct chats are on. Another module may answer other channels by
overriding the ``_woow_ai_*`` hooks: ``_woow_ai_channel_contact``,
``_woow_ai_author_role``, ``_woow_ai_message_kind``, ``_woow_ai_is_paused``,
``_woow_ai_requester``, ``_woow_ai_identity``, ``_woow_ai_system_prompt``,
``_woow_ai_link_hosts``, ``_woow_ai_channel_info``, ``_woow_ai_check_author``,
``_woow_ai_conversation_events``, ``_woow_ai_review_answer``,
``_woow_ai_surface_info`` and ``_woow_ai_usage_scope``. Channels with several
people use ``_woow_ai_history_names`` and ``_woow_ai_supersede_policy`` too.
"""

import html as html_lib
import logging
import re
from email.utils import parseaddr

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from odoo.addons.mail.tools.discuss import Store

from ..tools.logs import log_unexpected

_logger = logging.getLogger(__name__)

_BREAK_RE = re.compile(r'<\s*(br|/p|/div|/li|/tr|/h\d)(?:\s*/)?\s*>', re.IGNORECASE)
_CELL_RE = re.compile(r'<\s*/t[dh]\s*>', re.IGNORECASE)
_TAG_RE = re.compile(r'<[^>]+>')

MAX_MESSAGE_TEXT = 16000  # characters of one history message sent to a backend
MAX_BODY_SCANNED = 1_000_000  # characters of a message body html_to_text reads (the rest is never sent anyway)
TRUNCATED_MARKER = '\n…[truncated]'
MAX_AUTHOR_NAME = 80  # characters of an author name in the history (_woow_ai_history_names)

# Supersede policies (_woow_ai_supersede_policy)
SUPERSEDE_CHANNEL = 'channel'
SUPERSEDE_AUTHOR = 'author'

# Author checks (_woow_ai_check_author)
AUTHOR_OK = 'ok'
AUTHOR_DENIED = 'denied'
AUTHOR_IGNORE = 'ignore'


def one_line_name(name):
    """A person's name as the AI sees it (contract v1): one line (line breaks
    and runs of white space collapsed), ``[`` and ``]`` turned into ``(`` and
    ``)``, at most MAX_AUTHOR_NAME characters. Everybody may choose their own
    name, so it can neither leave its line nor look like a history prefix. A
    name with an ``@`` counts as no name (''): partners created from an email
    are named after their address, and no email reaches LiteLLM."""
    name = ' '.join((name or '').replace('[', '(').replace(']', ')').split())
    return '' if '@' in name else name[:MAX_AUTHOR_NAME]


def account_user(partner):
    """The user account of a person as the AI sees it (the identity's account,
    user_id and language): among the partner's active users an internal one
    first, else the first active one; none when no user of the partner is
    active (archived accounts never decide)."""
    users = partner.sudo().user_ids.filtered('active')
    return (users.filtered(lambda user: not user.share) or users)[:1]


def html_to_text(body):
    """Message HTML -> plain text, keeping line breaks. Linear in the length
    of the body: it runs on every message posted in a channel with an AI and
    on every message of a reply's history (no regex that rescans a run of
    white space from each of its characters), and bounded: at most
    MAX_BODY_SCANNED characters of the body are read."""
    text = _BREAK_RE.sub('\n', str(body or '')[:MAX_BODY_SCANNED])
    text = _CELL_RE.sub(' | ', text)
    end = text.rfind('>') + 1  # a '<' after the last '>' starts no tag (and would rescan the rest)
    text = html_lib.unescape(_TAG_RE.sub('', text[:end]) + text[end:])
    text = '\n'.join(line.rstrip(' \t') for line in text.split('\n'))
    return re.sub(r'\n{3,}', '\n\n', text).strip()


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    woow_ai_inactive_notice_sent = fields.Boolean(
        string='AI Assistant Unavailable Note Sent', readonly=True, copy=False,
        help='The person in this conversation was told once that its AI assistant cannot answer (archived, '
             'no direct chats, or its AI connection not ready). Cleared when the AI answers again, so a later '
             'blocked period gets its own notice.')

    # --- Hooks (override in bridges) ---

    def _woow_ai_channel_contact(self):
        """The AI assistant answering in this channel, or an empty recordset.

        Core: a direct chat whose other member is the bot partner of an active
        AI assistant with direct chats on.
        """
        self.ensure_one()
        Contact = self.env['woow.ai.contact'].sudo()
        if self.channel_type != 'chat':
            return Contact
        partners = self.sudo().channel_member_ids.partner_id
        if not partners:
            return Contact
        return Contact.search([('partner_id', 'in', partners.ids), ('discuss_direct_chat', '=', True)], limit=1)

    def _woow_ai_check_author(self, contact, message):
        """AUTHOR_OK (answer), AUTHOR_DENIED (refuse, no backend call) or AUTHOR_IGNORE."""
        self.ensure_one()
        author = message.author_id
        if not author or author == contact.partner_id:
            return AUTHOR_IGNORE
        users = author.sudo().with_context(active_test=False).user_ids
        if not users:
            return AUTHOR_IGNORE
        if any(contact._user_allowed(user) for user in users):
            return AUTHOR_OK
        return AUTHOR_DENIED

    def _woow_ai_message_kind(self, contact, message):
        """Job kind for an allowed message ('reply'; bridges may return 'handoff' or None)."""
        return 'reply'

    def _woow_ai_is_paused(self):
        """True while the AI must not answer (e.g. a human took over). Core: never."""
        return False

    def _woow_ai_author_role(self, contact, message):
        """History role of a message: ('user'|'assistant', text prefix) or None to drop it."""
        if message.author_id and message.author_id == contact.partner_id:
            return 'assistant', ''
        return 'user', ''

    def _woow_ai_requester(self, contact, message=None):
        """Partner the AI is talking to (identity sent to the backend).

        ``message`` is the message being answered (the job's trigger): its
        author when it is a person other than the bot, so in a channel with
        several people the requester is who asked. Without it (or a message
        of the bot), the first member who is not the bot: in a direct chat
        both are the user, as before 18.0.2.0.0."""
        self.ensure_one()
        bot = contact.sudo().partner_id
        author = message.sudo().author_id if message else self.env['res.partner']
        if author and author != bot:
            return author
        members = self.sudo().channel_member_ids.filtered(lambda m: m.partner_id and m.partner_id != bot)
        return members.sorted('id')[:1].partner_id

    def _woow_ai_identity(self, contact, message=None):
        """Identity of the person the AI talks to (docs/PROTOCOL.md "identity"):
        the n8n ``user`` object, the openai ``metadata`` and system identity
        block, and the language of the default messages. ``message``: the
        message being answered (see _woow_ai_requester). Bridges return their
        own (e.g. for a guest without partner: ``is_guest``, name, lang)."""
        self.ensure_one()
        return contact._identity(self._woow_ai_requester(contact, message))

    def _woow_ai_system_prompt(self, contact, history):
        """System prompt sent to the backend ('' = none: the backend decides)."""
        return (contact.sudo().system_prompt or '').strip()

    def _woow_ai_conversation_events(self, contact, history):
        """Facts about the conversation the model must know but did not say
        itself (docs/PROTOCOL.md "Conversation events"): a bridge returns e.g.
        "handed over to a human, the operators were alerted" or "the AI was
        resumed". Messages that only announce such an event (a notice posted as
        the AI) should then be dropped from the history by
        ``_woow_ai_author_role``, so the model does not take them for its own
        words. Core: none.

        Returns:
            list of dict: ``date`` (UTC datetime), ``kind`` (short code),
            ``text`` (one sentence for the model), oldest first
        """
        return []

    def _woow_ai_link_hosts(self, contact):
        """Hosts whose links in AI replies stay clickable, or None (any http(s)
        link). Bridges facing anonymous visitors return their own site hosts
        (prompt-injection phishing); other links are shown as plain text."""
        return None

    def _woow_ai_review_answer(self, contact, result):
        """Look at the backend's answer before it is posted; return True to
        hand the conversation to a human (``woow.ai.job._process_backend_handoff``).

        ``result`` is the dict of ``woow.ai.contact._call_backend`` (no error):
        a bridge may edit ``result['replies']`` in place (e.g. strip a marker,
        drop replies left empty). Core (direct chats): the answer is posted
        untouched and the n8n ``handoff`` flag is ignored (False).
        """
        return False

    def _woow_ai_channel_info(self, contact):
        """``channel`` object of the n8n payload."""
        self.ensure_one()
        return {'id': self.id, 'type': self.channel_type}

    def _woow_ai_surface_info(self):
        """Where the AI assistant is used (docs/PROTOCOL.md "Surface"): the n8n
        ``surface`` object and the openai ``metadata`` keys ``surface_<key>``.
        A dict with ``type`` and optional scalar keys (``model``, ``res_id``,
        type-specific ids). Core: a Discuss direct chat ``{"type": "discuss"}``;
        a bridge returns its own type."""
        return {'type': 'discuss'}

    def _woow_ai_usage_scope(self):
        """(model name, record id) the replies of this channel are counted for
        in the monthly usage (``woow.ai.usage.month``), e.g. a project; or
        (False, False). Core: none."""
        return (False, False)

    def _woow_ai_history_names(self):
        """True when the history turns written by people carry their author's
        name (channels with several people): ``[<name>] <text>``. Core: off
        (a direct chat has one person). When it is on, the core also removes
        such a label that a model copied to the start of its answer: a
        leading ``[<name>]`` of an author it labelled in the history (contract
        v1.3, 3.14; woow.ai.contact._backend_request), besides the labels of
        the kinds 真人客服, 客戶 and 負責同事 that it removes from every
        answer. A bridge's own prefix (``_woow_ai_author_role``) is not such a
        label: the bridge removes what it adds."""
        return False

    def _woow_ai_supersede_policy(self):
        """Which waiting jobs a newer message supersedes.

        - ``'channel'`` (core): the newest job of the channel answers with the
          whole conversation; older waiting jobs are skipped (quick messages
          get one answer).
        - ``'author'``: only older waiting jobs of the same author are
          skipped; jobs are answered oldest first, each with the conversation
          up to its message, so two people asking at once both get an answer.

        Either way one answer at a time per channel (advisory lock)."""
        return SUPERSEDE_CHANNEL

    # --- Direct chats opened from "Start a conversation" ---

    @api.model
    @api.returns('self', lambda channels: Store(channels).get_result())
    def channel_get(self, partners_to, pin=True, force_open=False):
        """A chat with an AI assistant's bot partner ("Start a conversation",
        avatar card) goes through the same access check and chat creation as
        the other entries (``woow.ai.contact._get_or_create_chat``: welcome
        message, uploads allowed, onboarded)."""
        if not self.env.context.get('woow_ai_channel_get'):
            own = self.env.user.partner_id.id
            others = [pid for pid in partners_to or [] if pid != own]
            contact = self.env['woow.ai.contact']._contact_for_partners(others)
            if contact and len(set(others)) == 1:
                user = self.env.user
                if not contact.active or not contact._direct_chat_allowed(user):
                    raise AccessError(self.env._('You do not have permission to use this AI assistant.'))
                chat, _created = contact._get_or_create_chat(user)
                if force_open:
                    member = chat.channel_member_ids.filtered(lambda m: m.partner_id.id == own)
                    member.write({'fold_state': 'open', 'last_interest_dt': fields.Datetime.now()})
                return self.browse(chat.id)
        return super().channel_get(partners_to, pin=pin, force_open=force_open)

    # --- Trigger ---

    def _notify_thread(self, message, msg_vals=False, **kwargs):
        rdata = super()._notify_thread(message, msg_vals=msg_vals, **kwargs)
        if len(self) == 1:
            try:
                # Savepoint: a failure here must never undo the user's message.
                with self.env.cr.savepoint():
                    self.sudo()._woow_ai_handle_new_message(message.sudo())
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                # concurrent update (e.g. two people posting in the same group at
                # once, raised when the savepoint flushes Odoo's own writes): the
                # transaction is aborted, Odoo retries the whole request
                raise
            except Exception as e:  # noqa: BLE001
                log_unexpected(_logger, "AI assistant: could not handle message %s in channel %s",
                               (message.id, self.id), e)
        return rdata

    def _woow_ai_handle_new_message(self, message):
        """Queue an AI reply (or refuse) for a newly posted message.

        Contract for bridges: returns the created ``woow.ai.job`` or False. The
        job kind (``_woow_ai_message_kind``) is computed BEFORE the pause check
        (``_woow_ai_is_paused``): the kind hook sees every allowed message, even
        while the AI is paused (e.g. to act on a handoff keyword), and a paused
        channel then gets no job.
        """
        self.ensure_one()
        if message.message_type != 'comment' or message.model != 'discuss.channel':
            return False
        contact = self._woow_ai_channel_contact()
        if not contact and self.channel_type != 'chat':
            return False  # no AI in this channel (the note below is for direct chats only)
        if not html_to_text(message.body) and not message.attachment_ids:
            return False
        if not contact or not contact.active:
            self._woow_ai_inactive_note(message)
            return False
        check = self._woow_ai_check_author(contact, message)
        if check == AUTHOR_IGNORE:
            return False
        if check == AUTHOR_DENIED:
            contact._post_text(self, self._woow_ai_refusal_text(message))
            return False
        kind = self._woow_ai_message_kind(contact, message)
        if not kind or self._woow_ai_is_paused():
            return False
        # contract v1: no job and no backend call while the AI cannot answer; one notice per blocked period
        # (the job checks again when it runs, and before it posts the answer)
        reason = self._woow_ai_blocked_reason(contact, message)
        if reason:
            self._woow_ai_blocked_notice(message, contact, reason)
            return False
        if self.woow_ai_inactive_notice_sent:
            self.woow_ai_inactive_notice_sent = False  # answering again: a later blocked period gets its notice
        return self.env['woow.ai.job']._create_for_message(self, contact, message, kind=kind)

    def _woow_ai_blocked_reason(self, contact, message):
        """Why the AI must not answer ``message`` now, or None (contract v1):
        'not_ready' while the assistant's connection is not ready;
        'not_customer_safe' when its author is a portal customer and the
        connection is not safe for customers (portal customers get answers
        only through such connections). One place for the conditions, checked
        when the message is posted (no job), when its job runs (no call) and
        when the answer arrives (no answer): an administrator may change the
        connection or the assistant meanwhile."""
        self.ensure_one()
        connection = contact.sudo().connection_id
        if connection.readiness != 'ok':
            return 'not_ready'
        if not connection.customer_safe and self._woow_ai_author_is_portal(message):
            return 'not_customer_safe'
        return None

    def _woow_ai_inactive_note(self, message):
        """A person writes in the direct chat of an archived AI assistant, or of
        one whose direct chats are off: one fixed note per conversation
        instead of silence (QA C), no backend call. Only direct chats (Live
        Chat answers with its own rules)."""
        self.ensure_one()
        if self.channel_type != 'chat' or self.woow_ai_inactive_notice_sent:
            return
        partners = self.channel_member_ids.partner_id
        contact = self.env['woow.ai.contact'].sudo()._contact_for_partners(partners.ids)
        author = message.author_id
        if not contact or (contact.active and contact.discuss_direct_chat) or not author \
                or author == contact.partner_id:
            return
        if not author.sudo().with_context(active_test=False).user_ids:
            return
        self._woow_ai_blocked_notice(message, contact, 'no_direct_chat' if contact.active else 'archived')

    @staticmethod
    def _woow_ai_author_is_portal(message):
        """True when the author of `message` is a portal customer: their
        account (``account_user``: the active users of the partner, an
        internal one first) is a portal user. The identity sent to the
        backend uses the same account, so both agree."""
        user = account_user(message.sudo().author_id)
        return bool(user) and user._is_portal()

    def _woow_ai_blocked_notice(self, message, contact, reason):
        """The AI cannot answer `message`: one fixed notice per blocked period
        (contract v1), posted as a notification message, which the history
        never reads and nobody answers. ``woow_ai_inactive_notice_sent`` marks
        the period; it is cleared when a reply is queued again (and when the
        assistant comes back). Discuss AI alerts nobody else (server log only)."""
        self.ensure_one()
        channel = self.sudo()
        if channel.woow_ai_inactive_notice_sent:
            return False
        Contact = self.env['woow.ai.contact']
        env = self.with_context(lang=Contact._installed_lang(message.sudo().author_id.lang)).env
        texts = {
            'archived': env._('This AI assistant is no longer available.'),
            'no_direct_chat': env._('This AI assistant is not available in direct chats.'),
            'not_ready': env._('This AI assistant cannot answer right now. Please try again later.'),
            'not_customer_safe': env._('This AI assistant is not available to customers.'),
        }
        channel.woow_ai_inactive_notice_sent = True
        _logger.info("AI assistant %s: no reply in channel %s (%s), the person was told", contact.id, channel.id,
                     reason)
        author = contact.sudo().partner_id or self.env.ref('base.partner_root')
        return channel.message_post(
            body=Markup('<div class="o_mail_notification">%s</div>') % texts[reason], author_id=author.id,
            message_type='notification', subtype_xmlid='mail.mt_comment')

    def _woow_ai_refusal_text(self, message):
        lang = self.env['woow.ai.contact']._installed_lang(message.author_id.sudo().lang)
        return self.with_context(lang=lang).env._('You do not have permission to use this AI assistant.')

    # --- History ---

    def _woow_ai_context_messages(self, contact, until=None):
        """The most recent ``max_history`` comment messages, oldest first.

        With ``until`` (a mail.message; supersede policy ``author``: a job
        answers the conversation up to its own message), only the messages up
        to it, plus this AI assistant's own later messages (its answers to
        other people's questions, moved before the last question by
        normalize_turns), so the model sees what was already answered."""
        self.ensure_one()
        limit = max(1, min(contact.sudo().max_history or 50, 200))
        domain = [
            ('model', '=', 'discuss.channel'),
            ('res_id', '=', self.id),
            ('message_type', 'in', ('comment', 'email')),
        ]
        Message = self.env['mail.message'].sudo()
        if not until:
            return Message.search(domain, order='id desc', limit=limit).sorted('id')
        bot = contact.sudo().partner_id
        # the later answers take at most half of the history: the question itself is always in it
        later = Message.search(domain + [('id', '>', until.id), ('author_id', '=', bot.id)], order='id desc',
                               limit=limit // 2) if bot and limit >= 2 else Message
        earlier = Message.search(domain + [('id', '<=', until.id)], order='id desc', limit=limit - len(later))
        return (earlier | later).sorted('id')

    @staticmethod
    def _woow_ai_author_name(message):
        """Name of a message's author for the history (one line, no brackets).
        Never an email address (owner decision 27): for a message without
        author, only the display name part of its sender."""
        message = message.sudo()
        name = message.author_id.name or message.author_guest_id.name
        if not name:
            name = parseaddr(message.email_from or '')[0]
            if '@' in name:  # a display name that is an address
                name = ''
        return one_line_name(name)

    def _woow_ai_history(self, contact, messages):
        """Messages -> [{'role', 'text', 'attachments', 'message_id', 'label'}] (no empty entries).

        When the surface turns author names on (``_woow_ai_history_names``),
        the text of every turn written by a person (role ``user``) starts
        with ``[<author name>] `` unless the bridge gave its own prefix;
        ``label`` is that name ('' otherwise): a leading ``[<name>]`` of one
        of them is removed from the answer."""
        self.ensure_one()
        names = self._woow_ai_history_names()
        history = []
        # one prefetch set for every attachment of the context: the job commits
        # (and clears the cache) between building the history and the request,
        # which then reads all of them in one query instead of one per message
        # (concrete ids: the x2many's own lazy prefetch set is empty once the cache is cleared)
        prefetch = tuple(messages.sudo().attachment_ids.ids)
        for message in messages:
            role = self._woow_ai_author_role(contact, message)
            if not role:
                continue
            role, prefix = role
            label = ''
            if names and role == 'user' and not prefix:
                label = self._woow_ai_author_name(message)
                prefix = '[%s] ' % label if label else ''
            text = html_to_text(message.body)
            if len(text) > MAX_MESSAGE_TEXT:
                text = text[:MAX_MESSAGE_TEXT] + TRUNCATED_MARKER
            # in upload order, as the chat shows them (ir.attachment's default order is id desc)
            attachments = message.sudo().attachment_ids.sorted('id').with_prefetch(prefetch)
            if not text and not attachments:
                continue
            history.append({
                'role': role,
                'text': (prefix + text) if text else prefix.strip(),
                'attachments': attachments,
                'message_id': message.id,
                'label': label,
            })
        return history
