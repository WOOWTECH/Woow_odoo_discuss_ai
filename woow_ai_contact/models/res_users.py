# -*- coding: utf-8 -*-
"""Onboarding like OdooBot: the chats with the AI assistants a user may chat
with are created (pinned, with an unread welcome message) when the user's
messaging is initialized, once per (user, AI assistant)."""

import logging

import psycopg2

from odoo import models
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from ..tools.logs import log_unexpected

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _init_messaging(self, store):
        # before super: the chats created here are counted in the unread
        # counter (initChannelsUnreadCounter) of this same answer
        self._woow_ai_onboard()
        return super()._init_messaging(store)

    def _woow_ai_onboard(self):
        """Onboard this user to the AI assistants they may chat with; never raises
        (except a write on a read-only cursor, which Odoo retries read/write).

        ``/mail/data`` is a read-only route: when nothing is pending this runs
        one read query; the first write on a read-only replica raises
        ReadOnlySqlTransaction and the request is replayed on the primary.
        """
        self.ensure_one()
        Contact = self.env['woow.ai.contact'].sudo()
        if self.env.cr.readonly:
            if Contact._contacts_to_onboard(self):
                # no failed write ("bad query" error log): ask for the read/write replay at once
                raise psycopg2.errors.ReadOnlySqlTransaction(
                    'woow_ai_contact: creating the AI assistant chats of user %s' % self.id)
            return self.env['discuss.channel'].sudo()
        try:
            with self.env.cr.savepoint():
                return Contact._onboard_user(self)
        except psycopg2.errors.ReadOnlySqlTransaction:
            raise
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            raise  # concurrent onboarding: Odoo retries the request
        except Exception as e:  # noqa: BLE001 - onboarding must never break Discuss
            log_unexpected(_logger, "AI assistants: could not onboard user %s", (self.id,), e)
            return self.env['discuss.channel'].sudo()
