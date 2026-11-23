# -*- coding: utf-8 -*-
"""AI connections: where the brain of an AI assistant is, and how it is called.

A connection holds the backend type (OpenAI compatible: LiteLLM, Hermes; or an
n8n webhook), its URL and key, the model and the call behaviour (timeouts,
retries, streaming, documents, files in replies, content logging). AI
assistants (``woow.ai.contact``) are the personas; each one points to one
connection, and several assistants may share it.

Only system administrators can read or change connections (ACL: no other
group has access). Runtime reads go through sudo. The API key is write-only:
it lives in an SQL-only column (``api_key_secret``, not an ORM field), so no
read, search, export or form ever returns it.

Capabilities are declared by the administrator (review blocker "AI
connections must declare capabilities"): data tools, memory, and for Hermes
the locked baseline. They are only exposed and computed here; the surfaces
that need them (customer-facing chats) check them.
"""

import logging
from urllib.parse import urlsplit

import requests

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import sql

from .ai_contact import endpoint_origin, endpoint_url_allowed
from .ai_contact_backend import CONNECT_TIMEOUT, TEST_TIMEOUT, _json_dumps, _signature_headers

_logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 300
MAX_TIMEOUT = 3600
DEFAULT_MAX_DOWNLOAD_MB = 20
MAX_DOWNLOAD_MB = 100
DEFAULT_MAX_RETRIES = 1
MAX_MAX_RETRIES = 2

READINESS_OK = 'ok'
READINESS_BLOCKED = 'blocked'


def looks_like_hermes(backend_type, url):
    """True for an OpenAI compatible endpoint whose host name contains "hermes"."""
    if backend_type != 'openai':
        return False
    try:
        host = (urlsplit((url or '').strip()).hostname or '').lower()
    except ValueError:
        return False
    return 'hermes' in host


class WoowAiConnection(models.Model):
    _name = 'woow.ai.connection'
    _description = 'AI Connection'
    _order = 'name, id'

    name = fields.Char(string='Name', required=True)
    active = fields.Boolean(default=True)
    description = fields.Text(string='Description',
                              help='For administrators: what this backend is and who runs it.')
    backend_type = fields.Selection(
        [('openai', 'OpenAI compatible (Hermes, LiteLLM)'), ('n8n', 'n8n webhook')],
        string='Backend', required=True, default='openai',
    )
    endpoint_url = fields.Char(
        string='Endpoint URL',
        help='OpenAI compatible: the base URL ending in /v1 (…/chat/completions is added). '
             'n8n: the full production webhook URL (a Chat Trigger: …/webhook/<id>/chat). Must be https, '
             'except localhost and *.svc.cluster.local.',
    )
    api_key = fields.Char(
        string='API Key', compute='_compute_api_key', inverse='_inverse_api_key', store=False, copy=False,
        help='OpenAI compatible (required): sent as "Authorization: Bearer". n8n (optional): the signing '
             'secret of the X-Woow-Signature HMAC (never sent); without one requests are not signed, e.g. '
             'for a public n8n Chat Trigger. Leave empty to keep the current key; the saved key is never '
             'shown again. Changing the endpoint host or the backend type removes the saved key, so it is '
             'never sent to another server: enter it again.',
    )
    api_key_set = fields.Boolean(string='API Key Configured', compute='_compute_api_key')
    model = fields.Char(string='Model',
                        help='OpenAI compatible backends only. Leave empty to use the backend default.')
    timeout_seconds = fields.Integer(
        string='Timeout (seconds)', default=DEFAULT_TIMEOUT,
        help='Total time allowed for one answer (5-3600 seconds). n8n: at most 90 seconds per call '
             '(Cloudflare cuts at about 100 seconds; long workflows answer {"skip": true} and push the '
             'reply later).')
    openai_stream = fields.Boolean(
        string='Stream Replies', default=True,
        help='OpenAI compatible backends only: ask for a streamed (SSE) answer. Bytes keep flowing while '
             'the backend works, so proxies such as Cloudflare (about 100 seconds without data) do not '
             'cut long answers. The call fails when no data arrives for 30 seconds.')
    max_retries = fields.Integer(
        string='Retries', default=DEFAULT_MAX_RETRIES,
        help='Retries (0-2) when the connection fails or the backend answers HTTP 429 or 503, after 3 '
             'and 10 seconds. Read timeouts and other HTTP errors are never retried: the backend may '
             'already be running tools.')
    document_mode = fields.Selection(
        [('file', 'Send the files to the model'),
         ('link', 'Download links only')],
        string='Documents Users Send', default='file', required=True,
        help='OpenAI compatible backends only: how the documents users send (PDF, docx, xlsx, xls, csv, txt, md, '
             'json) reach the model. "Send the files": each document is sent as it is, as a file part with its '
             'own type (LiteLLM and OpenAI read PDF, Word and Excel files); Odoo converts nothing. "Download '
             'links only": a signed 1-hour link; use it for Hermes, which refuses file parts (HTTP 400) and '
             'whose agent can fetch the link itself. Images are always sent inline. Size limits: '
             'docs/PROTOCOL.md.')
    download_domains = fields.Text(
        string='Download Domains',
        help='Files linked in AI replies are downloaded and attached only from these hosts. '
             'One per line: an exact host name or *.example.com.',
    )
    max_download_mb = fields.Integer(string='Max File Size (MB)', default=DEFAULT_MAX_DOWNLOAD_MB)
    log_payload = fields.Boolean(
        string='Log Request Content',
        help='Debugging only: store the request and response content in the call logs. '
             'They contain private conversations. Turning it off erases stored content.',
    )

    # --- Capabilities (declared by the administrator) ---
    has_data_tools = fields.Boolean(
        string='Looks Up Data or Calls Tools', default=True,
        help='The backend can look up company data or call tools (for example Hermes with an Odoo MCP server, '
             'or an n8n workflow with database or HTTP nodes). Leave it ticked unless you checked that it has '
             'none.')
    has_memory = fields.Boolean(
        string='Keeps Memory or Transcripts', default=True,
        help='The backend keeps memory across conversations or stores the transcripts (for example Hermes '
             'sessions, n8n executions). Leave it ticked unless you checked that it does neither.')
    customer_safe = fields.Boolean(
        string='Safe for Customers', compute='_compute_customer_safe', store=True,
        help='No data tools and no memory. Only such connections are meant for chats with customers.')
    is_hermes = fields.Boolean(
        string='Hermes Agent', compute='_compute_is_hermes', store=True, readonly=False,
        help='The backend is a Hermes agent. Ticked automatically when the host name of an OpenAI compatible '
             'endpoint contains "hermes". A Hermes connection is ready only once its locked baseline is '
             'confirmed.')
    hermes_locked_confirmed = fields.Boolean(
        string='Locked Baseline Confirmed', copy=False,
        help='I checked that this Hermes runs the locked baseline. Cleared when the endpoint host or the '
             'backend type changes.')
    readiness = fields.Selection(
        [(READINESS_OK, 'Ready'), (READINESS_BLOCKED, 'Blocked')], string='Readiness',
        compute='_compute_readiness', search='_search_readiness',
        help='Ready: the connection can be used. Blocked: see the details.')
    readiness_reason = fields.Text(string='Readiness Details', compute='_compute_readiness')

    contact_ids = fields.One2many('woow.ai.contact', 'connection_id', string='AI Assistants',
                                  context={'active_test': False}, readonly=True)
    contact_count = fields.Integer(compute='_compute_contact_count')
    call_log_count = fields.Integer(compute='_compute_call_log_count')

    def init(self):
        # SQL-only column: never an ORM field, so never returned by any read.
        self.env.cr.execute("ALTER TABLE woow_ai_connection ADD COLUMN IF NOT EXISTS api_key_secret VARCHAR")

    # --- API key (write-only) ---

    def _compute_api_key(self):
        keys = self._get_api_keys()
        for connection in self:
            connection.api_key = False
            connection.api_key_set = bool(keys.get(connection.id))

    def _inverse_api_key(self):
        for connection in self:
            new_key = (connection.api_key or '').strip()
            if new_key:
                connection._check_admin()
                connection._set_api_key(new_key)
        self.invalidate_recordset(['api_key', 'api_key_set', 'readiness', 'readiness_reason'])

    def _set_api_key(self, key):
        """Store (or remove, ``key`` empty) the key in the SQL-only column; the
        rollback copy of the key on the assistants of this connection
        (``woow_ai_contact.api_key_secret``, kept by the 18.0.2.0.0 upgrade) is
        removed too, so a replaced or removed key never stays in the database."""
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute("UPDATE woow_ai_connection SET api_key_secret = %s WHERE id = %s",
                            (key or None, self.id))
        self._drop_legacy_contact_keys()
        self.invalidate_recordset(['api_key', 'api_key_set', 'readiness', 'readiness_reason'])
        _logger.info("AI connection %s: API key %s by user %s", self.id, 'updated' if key else 'removed',
                     self.env.uid)

    def _drop_legacy_contact_keys(self):
        cr = self.env.cr
        ids = [i for i in self.ids if isinstance(i, int)]
        if not ids or not sql.column_exists(cr, 'woow_ai_contact', 'api_key_secret'):
            return
        self.env['woow.ai.contact'].flush_model(['connection_id'])
        cr.execute("""UPDATE woow_ai_contact SET api_key_secret = NULL
                       WHERE connection_id IN %s AND api_key_secret IS NOT NULL""", (tuple(ids),))

    def _get_api_keys(self):
        ids = [i for i in self.ids if isinstance(i, int)]
        if not ids:
            return {}
        self.env.cr.execute("SELECT id, api_key_secret FROM woow_ai_connection WHERE id IN %s", (tuple(ids),))
        return dict(self.env.cr.fetchall())

    def _get_api_key(self):
        self.ensure_one()
        return self._get_api_keys().get(self.id) or ''

    def action_clear_api_key(self):
        # Public action_* methods are reachable over XML-RPC/JSON-RPC: return
        # True, never None (XML-RPC cannot marshal None).
        self._check_admin()
        for connection in self:
            connection._set_api_key(False)
        return True

    def _check_admin(self):
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise AccessError(self.env._('Only system administrators can change AI connections.'))

    # --- Capabilities and readiness ---

    @api.depends('has_data_tools', 'has_memory')
    def _compute_customer_safe(self):
        for connection in self:
            connection.customer_safe = not connection.has_data_tools and not connection.has_memory

    @api.depends('backend_type', 'endpoint_url')
    def _compute_is_hermes(self):
        # only ever turned on automatically: an administrator unticks it, a URL
        # change never unticks it (the lock check must not disappear by itself)
        for connection in self:
            connection.is_hermes = connection.is_hermes or looks_like_hermes(
                connection.backend_type, connection.endpoint_url)

    @api.depends('active', 'backend_type', 'endpoint_url', 'is_hermes', 'hermes_locked_confirmed', 'api_key')
    def _compute_readiness(self):
        keys = self._get_api_keys()
        _ = self.env._
        for connection in self:
            has_key = bool(keys.get(connection._origin.id)) or bool((connection.api_key or '').strip())
            reasons = []
            if not connection.active:
                reasons.append(_('The connection is archived.'))
            if not (connection.endpoint_url or '').strip():
                reasons.append(_('Set the endpoint URL.'))
            if connection.backend_type == 'openai' and not has_key:
                reasons.append(_('Set the API key: OpenAI compatible connections need one.'))
            if connection.is_hermes and not connection.hermes_locked_confirmed:
                reasons.append(_('Confirm that this Hermes runs the locked baseline.'))
            connection.readiness = READINESS_BLOCKED if reasons else READINESS_OK
            connection.readiness_reason = '\n'.join(reasons) if reasons else _('Ready to use.')

    def _search_readiness(self, operator, value):
        if operator not in ('=', '!=') or value not in (READINESS_OK, READINESS_BLOCKED):
            raise UserError(self.env._('Readiness can only be searched as equal to "ok" or "blocked".'))
        self.flush_model()
        self.env.cr.execute("""
            SELECT id FROM woow_ai_connection
             WHERE active AND COALESCE(btrim(endpoint_url), '') <> ''
               AND (backend_type <> 'openai' OR COALESCE(api_key_secret, '') <> '')
               AND (NOT COALESCE(is_hermes, FALSE) OR COALESCE(hermes_locked_confirmed, FALSE))
        """)
        ready_ids = [row[0] for row in self.env.cr.fetchall()]
        wants_ready = (operator == '=') == (value == READINESS_OK)
        return [('id', 'in' if wants_ready else 'not in', ready_ids)]

    # --- Constraints ---

    @api.constrains('endpoint_url')
    def _check_endpoint_url(self):
        for connection in self.sudo():
            url = (connection.endpoint_url or '').strip()
            if url and not endpoint_url_allowed(url):
                raise ValidationError(self.env._(
                    'The endpoint URL must use https (plain http is only allowed for localhost '
                    'and *.svc.cluster.local).'))

    @api.constrains('timeout_seconds', 'max_download_mb', 'max_retries')
    def _check_limits(self):
        for connection in self.sudo():
            if not 5 <= connection.timeout_seconds <= MAX_TIMEOUT:
                raise ValidationError(self.env._('The timeout must be between 5 and 3600 seconds.'))
            if not 1 <= connection.max_download_mb <= MAX_DOWNLOAD_MB:
                raise ValidationError(self.env._('The maximum file size must be between 1 and 100 MB.'))
            if not 0 <= connection.max_retries <= MAX_MAX_RETRIES:
                raise ValidationError(self.env._('Retries must be between 0 and 2.'))

    # --- Writes ---

    def _target_changes(self, vals, keep_when_empty=False):
        """True when `vals` points this connection at another server (other
        scheme / host / port, endpoint removed) or changes the backend type.
        ``keep_when_empty``: a first endpoint (none before) is not a change."""
        self.ensure_one()
        connection = self.sudo()
        if 'backend_type' in vals and vals['backend_type'] != connection.backend_type:
            return True
        if 'endpoint_url' in vals:
            old = endpoint_origin(connection.endpoint_url)
            if not old and keep_when_empty:
                return False
            return endpoint_origin(vals['endpoint_url']) != old
        return False

    def write(self, vals):
        drop_key = unconfirm = self.browse()
        if {'endpoint_url', 'backend_type'} & set(vals):
            keys = self._get_api_keys()
            if not (vals.get('api_key') or '').strip():
                # a key set while the URL was empty survives filling the URL in (migration)
                drop_key = self.filtered(lambda c: keys.get(c.id) and c._target_changes(vals, keep_when_empty=True))
            if 'hermes_locked_confirmed' not in vals:
                unconfirm = self.filtered(lambda c: c.hermes_locked_confirmed and c._target_changes(vals))
        res = super().write(vals)
        for connection in drop_key:
            connection._set_api_key(False)
            _logger.warning("AI connection %s: saved API key removed because the endpoint host or the backend "
                            "type changed (user %s)", connection.id, self.env.uid)
        if unconfirm:
            unconfirm.write({'hermes_locked_confirmed': False})
        if 'log_payload' in vals and not vals['log_payload']:
            self.env['woow.ai.call.log'].sudo()._erase_payloads(connection_ids=self.ids)
        if {'active', 'timeout_seconds'} & set(vals):
            self.env['woow.ai.job']._runner_cache_clear()
        return res

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        for connection, vals in zip(self, vals_list):
            vals['name'] = self.env._('%s (copy)', connection.name)
        return vals_list

    # --- Test connection (system administrators) ---

    def action_test_connection(self):
        self.ensure_one()
        return self._test_connection()

    def _test_connection(self, contact=None):
        """Check the backend without running the AI: openai ``GET {endpoint}/models``
        (a chat completion would run a Hermes agent and its tools); n8n the
        ping of im_livechat_ai 18.0.1.2.0, ``{"event": "ping", "connection": …,
        "action": "loadPreviousSession", "sessionId": …}`` (plus ``contact``
        when started from an AI assistant), signed only when a signing secret
        is set (a Chat Trigger answers loadPreviousSession without running the
        agent; any HTTP 200 is a success). Only the HTTP status and a short
        sentence are shown, never the upstream answer."""
        self.ensure_one()
        self._check_admin()
        connection = self.sudo()
        _ = self.env._
        api_key = connection._get_api_key()
        endpoint = (connection.endpoint_url or '').strip()
        status = None
        if not endpoint and connection.backend_type == 'n8n':
            message, ok = _('Set the endpoint URL first.'), False
        elif not endpoint or (connection.backend_type == 'openai' and not api_key):
            message, ok = _('Set the endpoint URL and the API key first.'), False
        else:
            try:
                if connection.backend_type == 'openai':
                    response = requests.get(endpoint.rstrip('/') + '/models',
                                            headers={'Authorization': 'Bearer %s' % api_key},
                                            timeout=(CONNECT_TIMEOUT, TEST_TIMEOUT), allow_redirects=False)
                else:
                    ping = {'event': 'ping'}
                    if contact:
                        ping['contact'] = {'id': contact.id, 'name': contact.name or ''}
                    ping['connection'] = {'id': connection.id, 'name': connection.name or ''}
                    ping['action'] = 'loadPreviousSession'
                    ping['sessionId'] = ('woow-ai-ping-%s' % contact.id if contact
                                         else 'woow-ai-ping-connection-%s' % connection.id)
                    body = _json_dumps(ping).encode()
                    headers = {'Content-Type': 'application/json'}
                    if api_key:
                        headers.update(_signature_headers(api_key, body))
                    response = requests.post(endpoint, data=body, headers=headers,
                                             timeout=(CONNECT_TIMEOUT, TEST_TIMEOUT), allow_redirects=False)
                status = response.status_code
                response.close()
            except requests.Timeout:
                message, ok = _('The backend did not answer within %s seconds.', TEST_TIMEOUT), False
            except requests.RequestException:
                message, ok = _('Could not connect to the backend. Check the URL and the network policy.'), False
            if status is not None:
                ok = status == 200
                if ok:
                    message = _('Connection OK (HTTP %s).', status)
                elif status in (401, 403):
                    message = _('The backend refused the key or the signature (HTTP %s).', status)
                elif status == 404:
                    message = _('Endpoint not found (HTTP %s). Check the URL.', status)
                else:
                    message = _('The backend answered HTTP %s.', status)
        _logger.info("AI connection %s: connection test by user %s: HTTP %s", connection.id, self.env.uid, status)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Test Connection'),
                'message': message,
                'type': 'success' if ok else 'danger',
                'sticky': False,
            },
        }

    # --- Assistants and call logs ---

    def _compute_contact_count(self):
        data = self.env['woow.ai.contact'].sudo().with_context(active_test=False)._read_group(
            [('connection_id', 'in', self.ids)], ['connection_id'], ['__count'])
        counts = {connection.id: count for connection, count in data}
        for connection in self:
            connection.contact_count = counts.get(connection.id, 0)

    def _compute_call_log_count(self):
        data = self.env['woow.ai.call.log'].sudo()._read_group(
            [('connection_id', 'in', self.ids)], ['connection_id'], ['__count'])
        counts = {connection.id: count for connection, count in data}
        for connection in self:
            connection.call_log_count = counts.get(connection.id, 0)

    def action_view_contacts(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('woow_ai_contact.action_woow_ai_contact')
        action['domain'] = [('connection_id', '=', self.id)]
        action['context'] = {'default_connection_id': self.id, 'active_test': False}
        return action

    def action_view_call_logs(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('woow_ai_contact.action_woow_ai_call_log')
        action['domain'] = [('connection_id', '=', self.id)]
        return action
