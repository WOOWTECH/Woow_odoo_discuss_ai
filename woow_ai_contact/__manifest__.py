# -*- coding: utf-8 -*-
{
    'name': 'AI Assistants for Discuss',
    'version': '18.0.2.5.1',
    'category': 'Productivity/Discuss',
    'summary': 'Chat with AI assistants (LiteLLM, n8n) in Discuss and the portal; shared AI connections',
    'description': """
AI Assistants for Discuss
=========================

Internal and portal users chat one-to-one with "AI assistants" in Discuss.
An AI assistant is the persona (name, avatar, bot partner, prompt, messages,
who may use it); it points to an AI connection: where the brain is, LiteLLM
(called with the OpenAI chat completions API) or an n8n webhook, with its key
and call settings (system administrators only).

This is the discuss AI product. Project AI (woow_ai_task) and Live Chat AI
(im_livechat_ai) are separate products with their own runtime; the three
follow one contract (docs/CONTRACT.md, version 1.4).

* AI connections: backend type (LiteLLM or n8n), URL, write-only key, model,
  timeouts, retries, streaming, documents; Safe for Customers (always for
  LiteLLM, ticked by an administrator for n8n) and a readiness check (no reply
  is queued while a connection is not ready); Test Connection
* Durable reply queue: replies are produced by a scheduled action in the cron
  process (never in a web worker), one at a time per conversation, several
  conversations in parallel, recovered after a restart
* "typing" indicator while the backend answers, 5 minute default timeout;
  LiteLLM answers streamed (SSE) so proxies do not cut long answers
* Every request carries the current time (the main company's time zone, else
  the person's); a speaker label a model copies to the start of its answer or
  of a push text is removed; a LiteLLM turn whose files the model cannot read
  is sent again at once without them, and the conversation remembers those
  files
* Attachments both ways: user images inlined for LiteLLM, documents (PDF,
  xlsx, xls, docx, csv, txt, md, json) sent as they are as file parts (or as
  links), other files as signed 1-hour download links; Odoo converts
  nothing; files in AI replies are attached from allowlisted domains
* Markdown replies (tables, lists, code) rendered to safe HTML
* Push API: backends can message users first (one push key per AI assistant)
* Like OdooBot: the chats with the AI assistants a user may use are created
  (pinned, unread welcome message) the first time they open Discuss or the
  portal home; "Start a conversation" finds them; "bot" presence. An
  assistant can also be kept out of direct chats (it then answers nowhere)
* Hooks for other modules: who asks, author names in the history, which
  waiting questions a new one supersedes, the surface sent to the backend,
  usage scope
* Portal /my/ai entry; settings under Discuss > Configuration
* Call logs for administrators (no conversation content unless enabled) and
  a permanent monthly usage summary (replies, tokens)

See README.md and docs/PROTOCOL.md in the repository.
    """,
    'author': 'WOOWTECH',
    'website': 'https://github.com/WOOWTECH/Woow_odoo_discuss_ai',
    'license': 'LGPL-3',
    'external_dependencies': {'python': ['requests']},
    'depends': ['mail', 'portal'],
    'data': [
        'security/ir.model.access.csv',
        'security/security.xml',
        'data/data.xml',
        'views/ai_contact_views.xml',
        'views/res_partner_views.xml',
        'views/ai_connection_views.xml',
        'views/ai_job_views.xml',
        'views/ai_call_log_views.xml',
        'views/ai_usage_views.xml',
        'views/menus.xml',
        'views/portal_templates.xml',
    ],
    'assets': {
        'web.assets_backend': ['woow_ai_contact/static/src/**/*'],
        'mail.assets_public': ['woow_ai_contact/static/src/**/*'],
    },
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'auto_install': False,
    'application': False,
}
