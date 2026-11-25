# -*- coding: utf-8 -*-
"""AI assistants (technical name ``woow.ai.contact``, formerly "AI contacts"):
the persona people chat with in Discuss, and a bot partner it posts as.

The assistant holds the persona (name, avatar, bot partner, system prompt,
welcome and error messages, history length) and who may use it in Discuss
(allowed groups, shared users, direct chats). Where its brain is and how it is
called (backend type, URL, key, model, timeouts...) is its AI connection
(``woow.ai.connection``, models/ai_connection.py), readable by system
administrators only. The push key is stored as a SHA-256 hash only and shown
once when generated.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from odoo import api, fields, models, SUPERUSER_ID
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import sql
from odoo.tools.misc import clean_context

from ..tools import media

_logger = logging.getLogger(__name__)

DEFAULT_MAX_HISTORY = 50
MAX_MAX_HISTORY = 200
PUSH_KEY_PREFIX = 'wpk_'
BOT_CATEGORY_XMLID = 'woow_ai_contact.partner_category_ai_contact'


def hash_push_key(key):
    return hashlib.sha256((key or '').encode()).hexdigest()


def endpoint_origin(url):
    """(scheme, host, port) of an endpoint URL, None when empty; the server a key is sent to."""
    url = (url or '').strip()
    if not url:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ('?', url)
    scheme = (parts.scheme or '').lower()
    return (scheme, (parts.hostname or '').lower(), port or {'https': 443, 'http': 80}.get(scheme))


def endpoint_url_allowed(url):
    """https, or http to localhost / an in-cluster *.svc.cluster.local host."""
    try:
        parts = urlsplit((url or '').strip())
    except ValueError:
        return False
    host = (parts.hostname or '').lower()
    if not host:
        return False
    if parts.scheme == 'https':
        return True
    if parts.scheme == 'http':
        return media.is_internal_host(host)
    return False


class WoowAiContact(models.Model):
    _name = 'woow.ai.contact'
    _description = 'AI Assistant'
    _inherit = ['image.mixin']
    _order = 'sequence, id'

    name = fields.Char(string='Name', required=True, translate=False)
    description = fields.Text(string='Description', help='Shown to users in the AI assistant lists.')
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    partner_id = fields.Many2one(
        'res.partner', string='Bot Partner', readonly=True, copy=False,
        ondelete='restrict', index=True,
        help='Partner the AI posts as. Created automatically; name and avatar follow the AI assistant.',
    )
    connection_id = fields.Many2one(
        'woow.ai.connection', string='AI Connection', required=True, ondelete='restrict', index=True,
        groups='base.group_system',
        help='Where the brain of this assistant is and how it is called: backend type, URL, key, model, '
             'timeouts. Several assistants may share one connection.',
    )
    allowed_group_ids = fields.Many2many(
        'res.groups', 'woow_ai_contact_res_groups_rel', 'contact_id', 'group_id',
        string='Allowed Groups', groups='base.group_system',
        default=lambda self: self._default_allowed_groups(),
        help='Users in one of these groups can chat with this AI assistant. Empty, with nobody under Shared '
             'With: nobody can open a direct chat, its bot partner stays archived, and no module of this product '
             'answers with it.',
    )
    shared_user_ids = fields.Many2many(
        'res.users', 'woow_ai_contact_shared_user_rel', 'contact_id', 'user_id',
        string='Shared With', groups='base.group_system', copy=False,
        domain=[('active', '=', True)],
        help='Single users (typically portal customers) who may chat with this AI assistant, in addition to '
             'the Allowed Groups. A user added here gets the chat at once (with the welcome message); a user '
             'removed (with no allowed group) no longer sees the chat and gets no AI answer.',
    )
    discuss_direct_chat = fields.Boolean(
        string='Direct Chats in Discuss', default=True, groups='base.group_system',
        help='Allowed users chat with this AI assistant in Discuss direct messages and on the portal. Off: '
             'no direct chat is created, it is not offered in "Start a conversation" nor on the portal, it '
             'takes no push, and no module of this product answers with it: it then answers nowhere.',
    )
    portal_open_to_all = fields.Boolean(
        compute='_compute_portal_open_to_all', groups='base.group_system',
        help='The Portal group is allowed: every portal user can chat with this AI assistant.')
    portal_shared = fields.Boolean(
        string='Shared with Customers', compute='_compute_portal_shared', groups='base.group_system',
        help='Portal customers may chat with this AI assistant in direct chats: the Portal group is allowed, or '
             'a portal user is under Shared With.')
    connection_customer_safe = fields.Boolean(related='connection_id.customer_safe', groups='base.group_system')

    # --- Persona (system administrators only) ---
    system_prompt = fields.Text(string='System Prompt', groups='base.group_system',
                                help='Optional. Leave empty to let the backend decide the role.')
    max_history = fields.Integer(string='History Messages', default=DEFAULT_MAX_HISTORY,
                                 groups='base.group_system',
                                 help='Most recent messages sent as context (1-200).')
    welcome_message = fields.Text(string='Welcome Message', groups='base.group_system',
                                  help='Posted by the AI when a user opens the conversation for the first time.')
    error_message = fields.Text(string='Error Message', groups='base.group_system',
                                help='Posted when the backend fails. Empty: a default message.')
    onboarded_user_ids = fields.Many2many(
        'res.users', 'woow_ai_contact_onboarded_user_rel', 'contact_id', 'user_id',
        string='Onboarded Users', readonly=True, copy=False, groups='base.group_system',
        help='Users whose direct chat with this AI assistant was already created (or found) once. The chat is '
             'created automatically only for allowed users not in this list, the first time they open Discuss '
             'or the portal home: a chat they unpinned never comes back by itself.',
    )
    push_key_hash = fields.Char(string='Push Key Hash', readonly=True, copy=False, index=True,
                                groups='base.group_system')
    push_key_hint = fields.Char(string='Push Key', readonly=True, copy=False,
                                groups='base.group_system')
    call_log_count = fields.Integer(compute='_compute_call_log_count', groups='base.group_system')
    job_runner_info = fields.Text(string='Reply Processing', compute='_compute_job_runner_info',
                                  groups='base.group_system',
                                  help='Where the AI replies are processed (docs/DESIGN.md, job queue).')
    job_runner_warning = fields.Boolean(compute='_compute_job_runner_info', groups='base.group_system')

    _sql_constraints = [
        ('partner_uniq', 'unique(partner_id)', 'Each bot partner can belong to one AI assistant only.'),
    ]

    @api.depends('allowed_group_ids')
    def _compute_portal_open_to_all(self):
        portal = self.env.ref('base.group_portal', raise_if_not_found=False)
        for contact in self:
            # _origin: in a form being edited the groups are new records
            # wrapping the real ones, which never equal the real group
            contact.portal_open_to_all = bool(portal and portal.id in contact.allowed_group_ids._origin.ids)

    @api.depends('allowed_group_ids', 'shared_user_ids', 'discuss_direct_chat')
    def _compute_portal_shared(self):
        for contact in self:
            users = contact.shared_user_ids._origin.filtered('active')
            contact.portal_shared = bool(contact.discuss_direct_chat and (
                contact.portal_open_to_all or any(user._is_portal() for user in users)))

    @api.model
    def _default_allowed_groups(self):
        """Internal users only (QA C): administrators add portal users explicitly."""
        return self.env.ref('base.group_user', raise_if_not_found=False) or self.env['res.groups']

    def _check_admin(self):
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise AccessError(self.env._('Only system administrators can change AI assistants.'))

    def action_test_connection(self):
        """Test this assistant's AI connection (the n8n ping names the assistant, as before 18.0.2.0.0)."""
        self.ensure_one()
        self._check_admin()
        return self.sudo().connection_id._test_connection(contact=self.sudo())

    # --- List / form (QA C: the action opened by URL by any internal user) ---

    @api.model
    def _woow_ai_ui_allowed(self):
        """True when the current user may open the AI assistant list and form
        (the web client's reads). Core: system administrators. Users chat with
        AI assistants through Discuss and the portal, which never read them
        through these methods; bridges may allow more."""
        return self.env.su or self.env.user.has_group('base.group_system')

    def _woow_ai_check_ui(self):
        if not self._woow_ai_ui_allowed():
            raise AccessError(self.env._('Only system administrators can open the AI assistants.'))

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        self._woow_ai_check_ui()
        return super().web_search_read(domain, specification, offset=offset, limit=limit, order=order,
                                       count_limit=count_limit)

    def web_read(self, specification):
        self._woow_ai_check_ui()
        return super().web_read(specification)

    @api.model
    def web_read_group(self, domain, fields, groupby, limit=None, offset=0, orderby=False, lazy=True):
        self._woow_ai_check_ui()
        return super().web_read_group(domain, fields, groupby, limit=limit, offset=offset, orderby=orderby,
                                      lazy=lazy)

    # --- Constraints ---

    @api.constrains('max_history')
    def _check_limits(self):
        for contact in self.sudo():
            if not 1 <= contact.max_history <= MAX_MAX_HISTORY:
                raise ValidationError(self.env._('History messages must be between 1 and 200.'))

    @api.constrains('partner_id')
    def _check_partner(self):
        for contact in self.sudo():
            if contact.partner_id and contact.partner_id.with_context(active_test=False).user_ids:
                raise ValidationError(self.env._('The bot partner of an AI assistant cannot be a user.'))

    # --- Bot partner ---

    def _partner_vals(self):
        self.ensure_one()
        category = self.env.ref(BOT_CATEGORY_XMLID, raise_if_not_found=False)
        vals = {
            'name': self.name,
            'active': self._partner_should_be_active(),
            'is_company': False,
            'type': 'contact',
        }
        if self.image_1920:
            vals['image_1920'] = self.image_1920
        if category:
            vals['category_id'] = [(4, category.id)]
        return vals

    def _partner_should_be_active(self):
        """The bot partner is active only while people can chat with it directly:
        an archived AI assistant, one without direct chats in Discuss, or one
        without allowed groups and shared users (only used by bridges) keeps
        it archived: no chat search hit, no mention suggestion. An archived
        bot partner still posts and is read where a bridge answers with it
        (Odoo reads message authors and channel members with sudo)."""
        self.ensure_one()
        contact = self.sudo()
        return bool(contact.active and contact.discuss_direct_chat
                    and (contact.allowed_group_ids or contact.shared_user_ids))

    def _sync_partner_active(self):
        for contact in self.sudo():
            partner = contact.partner_id.with_context(active_test=False)
            should = contact._partner_should_be_active()
            if partner and partner.active != should:
                partner.active = should

    @api.model_create_multi
    def create(self, vals_list):
        contacts = super().create(vals_list)
        for contact in contacts:
            if not contact.partner_id:
                partner = self.env['res.partner'].sudo().create(contact._partner_vals())
                contact.sudo().partner_id = partner
        for contact in contacts.sudo():
            contact._open_chats_for(contact.shared_user_ids)
        return contacts

    def write(self, vals):
        access_changed = bool({'allowed_group_ids', 'shared_user_ids', 'discuss_direct_chat'} & set(vals))
        shared_before = {contact.id: contact.shared_user_ids for contact in self.sudo()} if access_changed else {}
        direct_before = {contact.id: contact.discuss_direct_chat for contact in self.sudo()} \
            if 'discuss_direct_chat' in vals else {}
        moved = self.sudo().filtered(lambda c: c.connection_id.id != vals['connection_id']) \
            if vals.get('connection_id') else self.browse()
        res = super().write(vals)
        if moved:
            moved._drop_legacy_key()
        if {'name', 'image_1920'} & set(vals):
            for contact in self.sudo():
                if contact.partner_id:
                    partner_vals = {'name': contact.name}
                    if 'image_1920' in vals:
                        partner_vals['image_1920'] = contact.image_1920 or False
                    contact.partner_id.write(partner_vals)
        if access_changed or 'active' in vals:
            self._sync_partner_active()
        if access_changed:
            for contact in self.sudo():
                newly = contact.shared_user_ids - shared_before.get(contact.id, self.env['res.users'])
                if contact.discuss_direct_chat and not direct_before.get(contact.id, True):
                    newly = contact.shared_user_ids  # direct chats turned on again: shared chats come back
                contact._open_chats_for(newly)
            self.sudo()._hide_chats_without_access()
        reopened = vals.get('active') or vals.get('discuss_direct_chat')
        if reopened:
            # archived (or direct chats turned off) again later: its chats get the note once more
            chats = self.env['discuss.channel'].sudo().search([
                ('channel_type', '=', 'chat'), ('woow_ai_inactive_notice_sent', '=', True),
                ('channel_member_ids.partner_id', 'in', self.sudo().partner_id.ids)])
            chats.write({'woow_ai_inactive_notice_sent': False})
        if {'active', 'connection_id'} & set(vals):
            self.env['woow.ai.job']._runner_cache_clear()
        return res

    def _drop_legacy_key(self):
        """Remove the 18.0.1.x copy of the key kept for a rollback
        (``woow_ai_contact.api_key_secret``, upgraded databases only): it no
        longer belongs to the assistant's connection."""
        cr = self.env.cr
        ids = [i for i in self.ids if isinstance(i, int)]
        if ids and sql.column_exists(cr, 'woow_ai_contact', 'api_key_secret'):
            cr.execute("UPDATE woow_ai_contact SET api_key_secret = NULL WHERE id IN %s AND api_key_secret IS NOT NULL",
                       (tuple(ids),))

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        for contact, vals in zip(self, vals_list):
            vals['name'] = self.env._('%s (copy)', contact.name)
            vals.pop('partner_id', None)
        return vals_list

    # --- Push key ---

    def action_generate_push_key(self):
        """Generate a new push key, store its hash, show it once."""
        self.ensure_one()
        self._check_admin()
        key = PUSH_KEY_PREFIX + secrets.token_urlsafe(32)
        self.sudo().write({
            'push_key_hash': hash_push_key(key),
            'push_key_hint': key[:8] + '…' + key[-4:],
        })
        _logger.info("AI assistant %s: push key regenerated by user %s", self.id, self.env.uid)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Push Key'),
            'res_model': 'woow.ai.push.key.wizard',
            'view_mode': 'form',
            'target': 'new',
            # The key travels only in this response: the wizard is never saved.
            'context': {'default_contact_id': self.id, 'default_push_key': key},
        }

    def action_revoke_push_key(self):
        self._check_admin()
        self.sudo().write({'push_key_hash': False, 'push_key_hint': False})
        _logger.info("AI assistant(s) %s: push key revoked by user %s", self.ids, self.env.uid)
        return True

    @api.model
    def _find_by_push_key(self, key):
        """Active AI assistant whose push key is `key`, else an empty recordset."""
        if not key or not key.startswith(PUSH_KEY_PREFIX):
            return self.browse()
        digest = hash_push_key(key)
        contact = self.sudo().search([('push_key_hash', '=', digest)], limit=1)
        if contact and hmac.compare_digest(contact.push_key_hash or '', digest):
            return contact
        return self.browse()

    # --- Access ---

    def _user_allowed(self, user):
        """True when `user` (res.users) may use this AI assistant: an allowed
        group or shared with them. Where they may use it is up to the surface:
        Discuss direct chats also need ``discuss_direct_chat``
        (_direct_chat_allowed); bridges apply their own rules."""
        self.ensure_one()
        if not user or not user.active or user._is_public():
            return False
        contact = self.sudo()
        return bool(contact.allowed_group_ids & user.sudo().groups_id) or user in contact.shared_user_ids

    def _direct_chat_allowed(self, user):
        """True when `user` may chat with this AI assistant in a Discuss direct
        chat (and on the portal): direct chats are on and the user is allowed."""
        self.ensure_one()
        return bool(self.sudo().discuss_direct_chat) and self._user_allowed(user)

    def _open_chats_for(self, users):
        """Sharing: `users` just got this AI assistant; their chat is created
        (welcome message, unread) or pinned again, so it is in their Discuss /
        portal list at once instead of on their next visit."""
        self.ensure_one()
        if not self.active or not self.partner_id or not self.sudo().discuss_direct_chat:
            return
        for user in users:
            if self._direct_chat_allowed(user):
                self._get_or_create_chat(user)

    def _hide_chats_without_access(self):
        """Unpin the chats of people who may no longer chat with this AI
        assistant (sharing removed, group removed, direct chats turned off):
        the chat leaves their lists (history kept) and the AI no longer
        answers them there."""
        now = fields.Datetime.now()
        for contact in self:
            if not contact.partner_id:
                continue
            chats = self.env['discuss.channel'].sudo().search([
                ('channel_type', '=', 'chat'), ('channel_member_ids.partner_id', '=', contact.partner_id.id)])
            for member in chats.channel_member_ids:
                if member.partner_id == contact.partner_id or not member.is_pinned:
                    continue
                users = member.partner_id.with_context(active_test=False).user_ids
                # (archiving is not a loss of access: the chat stays and the AI
                # answers with the archived note, see _woow_ai_inactive_note)
                if users and not any(contact._direct_chat_allowed(user) for user in users):
                    # later than the last activity, else Odoo still counts it
                    # as pinned (is_pinned compares with >=, to the second)
                    last = max(filter(None, [now, member.last_interest_dt, member.channel_id.last_interest_dt]))
                    member.unpin_dt = last + timedelta(seconds=1)
                    for user in users.filtered('active'):
                        user._bus_send('discuss.channel/unpin', {'id': member.channel_id.id})

    @api.model
    def _contacts_for_user(self, user):
        """Active AI assistants `user` may chat with directly (portal lists)."""
        contacts = self.sudo().search([('discuss_direct_chat', '=', True)])
        return contacts.filtered(lambda c: c._direct_chat_allowed(user))

    @api.model
    def _contact_for_partners(self, partner_ids):
        """Active or archived AI assistant whose bot partner is one of `partner_ids`, else empty."""
        ids = [pid for pid in partner_ids or [] if isinstance(pid, int)]
        if not ids:
            return self.sudo().browse()
        return self.sudo().with_context(active_test=False).search([('partner_id', 'in', ids)], limit=1)

    # --- Onboarding (decisions 30-36: like OdooBot) ---

    def _mark_onboarded(self, user):
        """Add `user` to the onboarded users of these assistants.

        Returns:
            woow.ai.contact: the assistants `user` was newly added to. ``ON CONFLICT
            DO NOTHING`` on the (contact, user) primary key: a concurrent request
            onboarding the same pair waits for the other transaction, then gets
            nothing (or a serialization failure, retried by Odoo), so only one
            of them creates the chat and posts the welcome message.
        """
        ids = [i for i in self.ids if isinstance(i, int)]
        if not ids or not user:
            return self.browse()
        self.env.cr.execute("""
            INSERT INTO woow_ai_contact_onboarded_user_rel (contact_id, user_id)
                 SELECT unnest(%s::int[]), %s
            ON CONFLICT DO NOTHING
              RETURNING contact_id
        """, (ids, user.id))
        added = [row[0] for row in self.env.cr.fetchall()]
        if added:
            self.invalidate_model(['onboarded_user_ids'])
        return self.browse(added)

    @api.model
    def _contacts_to_onboard(self, user):
        """Active AI assistants `user` may chat with directly whose chat was never created for them."""
        if not user or not user.active or user._is_public():
            return self.sudo().browse()
        group_ids = user.sudo().groups_id.ids
        return self.sudo().search([
            ('partner_id', '!=', False),
            ('discuss_direct_chat', '=', True),
            '|', ('allowed_group_ids', 'in', group_ids), ('shared_user_ids', 'in', [user.id]),
            ('onboarded_user_ids', 'not in', [user.id]),
        ])

    @api.model
    def _onboard_user(self, user):
        """Create the pinned chat (with the welcome message, unread) of `user` with
        every AI assistant they may chat with and were never onboarded to, once per
        (user, contact). An existing chat (opened before, possibly unpinned) is
        left as it is: the pair is only marked as onboarded.

        Returns:
            discuss.channel: the chats created (sudo)
        """
        chats = self.env['discuss.channel'].sudo()
        pending = self._contacts_to_onboard(user)
        if not pending:
            return chats
        for contact in pending._mark_onboarded(user):
            if not contact._direct_chat_allowed(user):
                continue
            if contact._find_chat(user.partner_id):
                continue
            chat, created = contact._get_or_create_chat(user)
            if created:
                chats |= chat
        if chats:
            _logger.info("AI assistants: user %s onboarded, %s chat(s) created", user.id, len(chats))
        return chats

    # --- Direct chat ---

    def _find_chat(self, partner):
        """Existing chat between `partner` and this AI assistant, or empty."""
        self.ensure_one()
        Channel = self.env['discuss.channel'].sudo()
        bot = self.sudo().partner_id
        if not bot or not partner:
            return Channel
        Channel.flush_model()
        self.env['discuss.channel.member'].flush_model()
        pids = sorted({bot.id, partner.id})
        self.env.cr.execute("""
            SELECT M.channel_id
              FROM discuss_channel C
              JOIN discuss_channel_member M ON M.channel_id = C.id
             WHERE C.channel_type = 'chat' AND M.partner_id IN %s
               AND NOT EXISTS (SELECT 1 FROM discuss_channel_member M2
                                WHERE M2.channel_id = C.id AND
                                      (M2.partner_id IS NULL OR M2.partner_id NOT IN %s))
          GROUP BY M.channel_id
            HAVING ARRAY_AGG(DISTINCT M.partner_id ORDER BY M.partner_id) = %s
          ORDER BY M.channel_id
             LIMIT 1
        """, (tuple(pids), tuple(pids), pids))
        row = self.env.cr.fetchone()
        return Channel.browse(row[0]) if row else Channel

    def _get_or_create_chat(self, user):
        """Find or create the direct chat of `user` with this AI assistant.

        The chat is pinned for the user (an unpinned chat is pinned again) and
        the user counts as onboarded for this assistant (no automatic chat later).
        On creation the welcome message (if any) is posted by the AI: it is
        unread for the user. Access (_direct_chat_allowed) is checked by the caller.

        Returns:
            tuple: (discuss.channel (sudo), created: bool)
        """
        self.ensure_one()
        contact = self.sudo()
        chat = contact._find_chat(user.partner_id)
        created = False
        if chat:
            member = chat.channel_member_ids.filtered(lambda m: m.partner_id == user.partner_id)
            if member and member.unpin_dt:
                member.write({'unpin_dt': False, 'last_interest_dt': fields.Datetime.now()})
                # shown again in the user's open chat lists (as discuss.channel.channel_pin does)
                user._bus_send_store(self.env['discuss.channel'].with_user(user).browse(chat.id))
        else:
            # the caller's context minus its default_<field> keys (channel_get is reachable over RPC, and this
            # runs with sudo). For most users the sudo() after with_user() drops them already (Odoo 18); for
            # the superuser, with_user() is already in superuser mode and only this clean drops them
            chat = self.env['discuss.channel'].with_user(user).sudo().with_context(
                clean_context(self.env.context), woow_ai_channel_get=True).channel_get([contact.partner_id.id], pin=True)
            # without the woow_ai_channel_get flag (it only guards this channel_get call)
            chat = contact.env['discuss.channel'].browse(chat.ids).with_user(SUPERUSER_ID).sudo()
            created = True
        if not chat.allow_public_upload:
            # portal users may only upload files in channels that allow it
            # (mail/controllers/attachment.py); the chat has only two members
            chat.allow_public_upload = True
        contact._mark_onboarded(user)
        if created:
            welcome = (contact.welcome_message or '').strip()
            if welcome:
                contact._post_text(chat, welcome)
        return chat, created

    def _post_text(self, channel, text):
        """Post a markdown text as the AI (no attachments)."""
        self.ensure_one()
        prepared = self._prepare_reply({'text': text}, channel=channel)
        return self._post_prepared(channel, prepared)

    # --- Languages and reply processing ---

    @api.model
    def _installed_lang(self, *codes):
        """First of `codes` that is an installed language, else the current
        language or en_US. Translating with an uninstalled code raises
        "Invalid language code" (UserError), which would abort _give_up and
        leave the job 'running'."""
        installed = {code for code, _name in self.env['res.lang'].get_installed()}
        for code in codes + (self.env.context.get('lang'),):
            if code and code in installed:
                return code
        return 'en_US'

    @api.depends_context('uid')
    def _compute_job_runner_info(self):
        info = self.env['woow.ai.job']._job_runner()
        limit = info['cron_limit']
        env = self.env
        lines = []
        if info['mode'] == 'cron':
            lines.append(env._('Replies are processed in the background by the scheduled action '
                               '"AI Assistants: Run AI Replies", outside the web workers (at most %(n)s '
                               'conversations at a time).', n=env['ir.config_parameter'].sudo().get_param(
                                   'woow_ai_contact.max_concurrency') or 4))
        else:
            lines.append(env._('Replies are processed in a background thread of the web worker that received '
                               'the message (fallback mode): a reply still running when that worker restarts '
                               'is cut and processed again.'))
        reasons = {
            'cron_runner': env._('A cron runner is available (%(where)s).',
                                 where=env._('this server') if info['cron_runner'] == 'local'
                                 else env._('another process')),
            'no_cron_runner': env._('No cron runner was found: max_cron_threads is 0 in this server, or it '
                                    'runs with --stop-after-init, and no other process ran the scheduled action '
                                    'recently.'),
            'cron_limit_too_low': env._('The cron time limit (%(limit)s s) is shorter than the longest AI connection '
                                        'timeout plus margins (%(required)s s). Set limit_time_real_cron to at least '
                                        '%(required)s to process replies in the cron runner.',
                                        limit=limit, required=info['required']),
            'forced_thread': env._('Forced by the system parameter woow_ai_contact.job_runner = thread.'),
            'forced_cron': env._('Forced by the system parameter woow_ai_contact.job_runner = cron.'),
            'forced_cron_limit_too_low': env._(
                'Forced by the system parameter woow_ai_contact.job_runner = cron, but the cron time limit '
                '(%(limit)s s) is shorter than the longest timeout plus margins (%(required)s s): a long reply '
                'is cut when the cron worker is stopped, and processed again.',
                limit=limit, required=info['required']),
        }
        lines.append(reasons.get(info['reason'], info['reason']))
        if limit:
            lines.append(env._('Cron time limit: %(limit)s s (%(server)s server); longest timeout: %(timeout)s s.',
                               limit=limit, server=info['server'], timeout=info['max_timeout']))
        if info['mode'] == 'cron' and info.get('shared'):
            threads, dbs = info.get('cron_threads') or 0, info.get('dbs') or 1
            # every AI reply dispatcher (this module's, project AI's) keeps a cron thread for a pass:
            # one more thread than dispatchers leaves room for the other scheduled actions
            needed = max(info.get('dispatchers') or 1, 1) + 1
            lines.append(env._('Warning: the cron runner has %(threads)s cron thread(s) for %(dbs)s database(s) and '
                               '%(dispatchers)s AI reply dispatcher(s), so other scheduled actions (and databases) '
                               'wait while replies run; each pass therefore starts new replies for at most 60 '
                               'seconds.', threads=threads, dbs=dbs, dispatchers=info.get('dispatchers') or 1))
            if threads < needed:
                lines.append(env._('Set max_cron_threads to %(needed)s or more.', needed=needed))
            if dbs > 1:
                lines.append(env._('One cron process per database with AI assistants is recommended.'))
        text = '\n'.join(lines)
        warning = info['reason'] in ('no_cron_runner', 'cron_limit_too_low', 'forced_cron_limit_too_low')
        for contact in self:
            contact.job_runner_info = text
            contact.job_runner_warning = warning

    # --- Call logs ---

    def _compute_call_log_count(self):
        data = self.env['woow.ai.call.log'].sudo()._read_group(
            [('contact_id', 'in', self.ids)], ['contact_id'], ['__count'])
        counts = {contact.id: count for contact, count in data}
        for contact in self:
            contact.call_log_count = counts.get(contact.id, 0)

    def action_view_call_logs(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('woow_ai_contact.action_woow_ai_call_log')
        action['domain'] = [('contact_id', '=', self.id)]
        action['context'] = {'default_contact_id': self.id}
        return action

    def action_open_bot_partner(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'res.partner',
            'res_id': self.partner_id.id,
            'view_mode': 'form',
        }
