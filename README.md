# Woow Odoo Discuss AI

Odoo 18 addons that let internal and portal users chat one-to-one with
**AI assistants** in Discuss (called "AI contacts" before 18.0.2.0.0; the
technical names `woow_ai_contact` / `woow.ai.contact` and the URLs are
unchanged). An AI assistant is the persona people chat with (a bot partner,
its prompt and messages, who may use it); it uses an **AI connection**: where
the brain is, an OpenAI-compatible backend (Hermes, LiteLLM, any
`/v1/chat/completions` server) or an n8n webhook, with its key and call
settings.

[繁體中文說明](README_zh-TW.md)

| Module | Status | What it does |
|---|---|---|
| `woow_ai_contact` | available | AI assistants and AI connections, durable reply queue, files both ways, push API, chats listed like OdooBot's, portal `/my/ai`, monthly usage, hooks for other surfaces |
| `woow_ai_contact_livechat` | available (auto-installed with Live Chat) | Live Chat channels answered by an AI assistant: human handoff, pause, `/ai on` resume, staged migration from `im_livechat_ai` (see [docs/LIVECHAT.md](docs/LIVECHAT.md)) |
| `woow_ai_contact_portal_discuss` | available (auto-installed with [woow_odoo_portal_discuss](https://github.com/WOOWTECH/woow_odoo_portal_discuss)) | One portal entry: the AI assistants become the "AI Assistants" tab of `/my/discussions`; `/my/ai` leads there |

## Features

- Two layers: **AI connections** (system administrators: backend type, URL,
  write-only key, model, timeouts, retries, streaming, documents, files in
  replies, content logging; declared capabilities and a readiness check) and
  **AI assistants** (the persona: name, avatar, bot partner, system prompt,
  welcome and error messages, who may use it). Several assistants may share
  one connection; a key is rotated in one place.
- Like OdooBot: the first time a user opens the web client (Discuss, the
  messaging menu, also on phones) the chats with every AI assistant they may use
  are created, pinned in the chat list, with the welcome message (unread: the
  messaging icon shows a counter). AI assistants added or allowed later are added
  the next time. Once per user and AI assistant: a chat the user unpinned does not
  come back by itself, only when the AI pushes a message or the user opens it
  again (chat search, portal).
- "Start a conversation" finds the AI assistants the user may use (and only
  those); their status is "bot" (green heart), like OdooBot. An assistant
  with *Direct Chats in Discuss* off (for example one used by project chats
  only) is never offered and gets no direct chat.
- Portal users: their chats are created the first time they open any portal
  page (`/my`, `/my/ai`, or the discussion list of a portal Discuss module such
  as woow_odoo_portal_discuss); the `/my` card → `/my/ai` list → chat. With
  woow_odoo_portal_discuss, `woow_ai_contact_portal_discuss` (auto-installed) merges
  both into one entry: the "Discussions" card only, and `/my/discussions` with
  the tabs All / AI Assistants / Direct Message / Group / Channel
  (`?filterby=ai|chat|group|channel`; empty tabs hidden). The AI tab lists the
  chats with AI assistants (no longer under Direct Message) and offers the AI
  assistants without an open chat ("More AI assistants"); `/my/ai` leads to the
  AI tab, and a chat's back bar returns to the tab it was opened from.
- No "Start a Call" / "Start a Video Call" in a chat with an AI assistant (the bot
  never answers), like OdooBot; calls between people are unchanged.
- Replies are produced in the background after the user's message is saved,
  by the scheduled action *AI Assistants: Run AI Replies* in the **cron process**
  (never in a web worker, so web worker restarts do not cut long answers):
  one reply per conversation at a time (quick messages get one answer), up to
  4 conversations in parallel, "typing…" while the backend works, 5-minute
  default timeout, jobs resumed after a restart. See *Server requirements*.
- OpenAI-compatible answers are streamed (SSE) by default, so long Hermes tool
  chains are not cut by proxies such as Cloudflare (about 100 s without data).
- Bounded retries: only connection failures and HTTP 429/503 (0–2 times,
  default 1); never a read timeout or a 502/504/524 (tools may be running).
- Users can send images and files: up to 4 images (about 7 MB) of the last 3
  messages are inlined for OpenAI-compatible backends; documents (PDF, xlsx,
  xls, docx, csv, txt, md, json) are sent as they are as file parts, Odoo
  converts nothing (setting *Documents Users Send*: `file`, or `link` for Hermes,
  which refuses file parts);
  everything else is a signed 1-hour link (`web.base.url` must be the public
  address of Odoo).
- The model knows who it talks to: a short identity block (name, language,
  time zone, account type; no email) in the system message.
- Replies are markdown (tables, lists, code…) rendered to safe HTML; images and
  files from allowlisted domains, n8n base64 files and inline `data:image`
  URIs are attached.
- Push API: a backend can message a user first (`POST /woow_ai/v1/push`,
  one push key per AI assistant, stored hashed).
- Access per AI assistant: user groups (default: internal users only) plus single users it is shared with (typically portal customers).
- Call logs for administrators: status, HTTP code, duration, token usage,
  error, connection, place of use. The conversation content is stored only
  while the connection's "Log Request Content" is on. A *Test Connection*
  button checks a backend without running the AI.
- **AI Usage** (permanent, never deleted): replies and failed replies per
  month (UTC), assistant, connection, place of use and scope, with the tokens
  the backends reported (n8n reports none: 0). A reference for invoicing by
  hand, not a billing limit; the call logs are kept 30 days. An assistant or
  a connection with usage cannot be deleted: archive it.
- Other surfaces plug in through hooks of `discuss.channel` (the Live Chat
  bridge uses them; project task chats come next): who asked (the message's
  author), author names in the history, which waiting questions a new one
  supersedes, the surface sent to the backend, the usage scope. See
  [docs/PROTOCOL.md](docs/PROTOCOL.md#surface).
- A neutralized copy of the database (`odoo-bin neutralize`) never calls a
  real backend: the AI connections lose their URL and key and are archived.
- No Odoo-side tool calling: tools (for example the Odoo MCP server) live in
  the backend.

## Install

1. Put this repository (or the `woow_ai_contact` folder) in your addons path.
2. Python dependency: `requests` (shipped with Odoo).
3. Install **AI Assistants for Discuss** (`woow_ai_contact`); it depends on
   `mail` and `portal` only. Traditional Chinese (`zh_TW`) translations are
   included.

## Configure

Discuss → Configuration (system administrators only): **AI Connections**,
**AI Assistants**, *Reply Jobs*, *Call Logs*, *AI Usage*.

### AI connections (where the brain is)

| Field | Meaning |
|---|---|
| Name, description | for administrators |
| Backend | `OpenAI compatible` or `n8n webhook` |
| Endpoint URL | OpenAI: base URL ending in `/v1`. n8n: the production webhook URL (a Chat Trigger: `…/webhook/<id>/chat`). `https` only (plain `http` allowed for `localhost` and `*.svc.cluster.local`) |
| API Key / Signing Secret | write-only; never shown again after saving. OpenAI (required): the bearer key. n8n (optional): the HMAC signing secret (never sent); empty = requests are not signed, e.g. for a public n8n Chat Trigger. Changing the endpoint host or the backend type removes it |
| Model | OpenAI only, optional |
| Timeout | default 300 s for the whole answer (n8n: at most 90 s) |
| Stream Replies | OpenAI only, default on: SSE answer, fails after 30 s without any data |
| Retries | 0–2 (default 1), connection failures and HTTP 429/503 only |
| Documents Users Send | OpenAI only: `file` (default, LiteLLM/OpenAI) or `link` (Hermes) |
| Download Domains / Max File Size | hosts whose files in replies are attached (one per line, `*.example.com` allowed) / default 20 MB |
| Capabilities | *Looks Up Data or Calls Tools*, *Keeps Memory or Transcripts* (both ticked by default: untick only what you checked); *Safe for Customers* = neither. *Hermes Agent* (ticked by itself for an OpenAI host containing "hermes") and *Locked Baseline Confirmed* |
| Readiness | *Ready* or *Blocked* with the reason: archived, no URL, no key (OpenAI), Hermes not confirmed. Shown on the form; chats with customers will require a ready, customer-safe connection |
| Debug | *Log Request Content* — keep off except while debugging |

*Test Connection* (connection and assistant forms) checks the backend without
running the AI. Only system administrators can read connections; replies read
them with sudo.

### AI assistants (the persona)

| Field | Meaning |
|---|---|
| Name, image, description | what users see; the bot partner follows them |
| AI Connection | required; several assistants may share one |
| System Prompt / History Messages | optional prompt (empty = the backend decides) / default 50 messages |
| Welcome / Error Message | first message of a new chat / reply when the backend fails |
| Direct Chats in Discuss | default on. Off: no direct chat, not in "Start a conversation" nor on the portal, no push; the assistant only answers where a bridge uses it (project chats, Live Chat). Its bot partner stays archived (it still posts and is read there) |
| Allowed Groups | who may chat with it (default Internal User only); adding Portal opens it to every portal user (the form warns); empty with nobody shared = no direct chats (Live Chat only): the bot partner stays archived, no chat is created and nobody finds it |
| Shared With | single users (typically portal customers) who may chat with it in addition to the groups. Added: their chat is created at once (welcome message, unread). Removed (and in no allowed group): the chat leaves their lists (history kept) and the AI only answers "You do not have permission to use this AI assistant" without calling the backend. Archiving the AI assistant is not unsharing |
| Push API | *Generate Push Key* shows the key once |

### Upgrading from 18.0.1.x (18.0.2.0.0)

- Every AI contact becomes an AI assistant with its own new AI connection
  (named `<assistant name> (AI Connection)`), made from its backend settings; the
  key is copied from SQL column to SQL column. Nothing to do for the replies
  to keep working.
- Then declare each connection's capabilities (they start as "not safe for
  customers") and, for a Hermes, confirm the locked baseline.
- The old backend columns stay in `woow_ai_contact` for one version, so the
  18.0.1.8.1 code still runs on the database (rollback: the previous image,
  then `-u woow_ai_contact`; without `-u` the old code still answers but
  cannot create AI contacts, `connection_id` being NOT NULL). Replacing or
  removing a connection's key, or moving an assistant to another
  connection, also removes that old copy of the key. A later version drops
  the columns.

### Server requirements (where replies run)

The web request only saves the message and wakes the cron runner; the cron
"AI Assistants: Run AI Replies" waits for the backend in the cron process and
returns only when its replies are posted. The AI assistant form (Conversation
tab, *Reply Processing*) shows the mode in use.

- **Cron mode** (normal): needs a cron runner (`max_cron_threads` ≥ 1 in this
  server, or crons running in another process of the same database) and a
  cron time limit long enough for the longest *Timeout* of the AI connections
  in use:
  `limit_time_real_cron` (or `limit_time_real` when it is `-1`) ≥ longest
  timeout + 60 s, **+ 70 s with `workers` > 0** (a prefork cron worker's idle
  sleep counts on its watchdog). Default timeout 300 s → `limit_time_real_cron
  = 430` or more (e.g. 600). When crons run in another process (web server
  with `max_cron_threads = 0`), the mode follows what that cron process
  reports (its server type and time limit), not the web server's config.
- A pass holds its cron worker: other scheduled actions of that worker (and
  its other databases) wait. With `max_cron_threads = 1`, or one cron process
  for several databases, each pass starts new replies for at most 60 s (the
  form shows a warning); `max_cron_threads` ≥ 2 and one cron process per
  database with AI assistants are recommended. The cron process needs
  `db_maxconn` ≥ concurrency + 5.
- **Fallback (thread) mode**: without a cron runner, or when the cron time
  limit is too short, replies run in a thread of the web worker that saved the
  message (the 18.0.1.0.0 behaviour): a web worker that restarts during a long
  reply cuts it and the reply is processed again. A warning is logged once and
  shown on the form.
- System parameters: `woow_ai_contact.job_runner` = `auto` (default) | `cron` |
  `thread`; `woow_ai_contact.max_concurrency` (default 4, at most 16; also
  limited by free database connections of the cron process).

### Hermes

AI connection: Endpoint URL `https://<your-hermes-host>/v1` (or the in-cluster
`http://<service>.<namespace>.svc.cluster.local:<port>/v1`), API Key = the
Hermes API server key, Model empty (Hermes ignores it and uses its configured
model), *Documents Users Send* `link`. Keep *Stream Replies* on. Hermes keeps
its own tools and memory (leave both capabilities ticked) and must run the
locked baseline before *Locked Baseline Confirmed* is ticked; the `user`
field carries the session id. Hermes does not read `user` or `metadata`: the
identity reaches the model through the system message.

### LiteLLM

AI connection: Endpoint URL `https://<your-litellm-host>/v1`, API Key = a
LiteLLM virtual key (scope it to the models of the assistants using it, with
rpm/tpm limits where a budget cannot cap a subscription pool), Model = a
LiteLLM model name. A plain LiteLLM model has no tools and no memory: untick
both capabilities to make the connection safe for customers.

### n8n

The n8n request and answers are the same as `im_livechat_ai` 18.0.1.2.0, so
one workflow works with both modules. **Existing Chat Trigger workflow**
(public hosted chat, e.g. the smart-home advisor): AI connection Endpoint URL
`https://<n8n>/webhook/<webhookId>/chat`, Signing Secret empty, then *Test
Connection* (HTTP 200). Odoo sends the Chat Trigger fields `action`,
`sessionId`, `chatInput` and posts the agent's `{"output": ...}` as one
message; such a workflow keeps its own memory per `sessionId` and ignores
Odoo's history, prompt and events (see
[docs/PROTOCOL.md](docs/PROTOCOL.md#n8n-chat-trigger-hosted-chat-workflows)).

**New workflow**: create *Webhook (Raw Body) → Code (verify signature) → AI Agent →
Respond to Webhook* (see
[docs/PROTOCOL.md](docs/PROTOCOL.md#minimal-n8n-workflow)), then put the
production webhook URL in the AI connection's Endpoint URL and a random
secret in Signing Secret. The body's `surface` says where the assistant is
used (route several places in one workflow with it).
Odoo sends no `Authorization` header: with a secret, every call is authenticated only by
`X-Woow-Timestamp` + `X-Woow-Signature` (HMAC-SHA256 over the exact body bytes,
300 s window). Calls through Cloudflare are cut after about 100 s: answer
`{"skip": true}` quickly and reply with the push API for long workflows.

## Protocol

Request/response formats for both backends, reply rendering rules, the push
API and signed attachment URLs: [docs/PROTOCOL.md](docs/PROTOCOL.md).
Design notes (Traditional Chinese): [docs/DESIGN.md](docs/DESIGN.md).

## Privacy and security

- Direct chats are visible only to their members (standard Odoo rules).
  Administrators see call logs, not content, unless they enable content logging
  on an AI connection (turning it off erases the stored content).
- AI connections (URLs, keys) and prompts are restricted to system
  administrators; the API key is kept outside the ORM fields and never sent
  to a browser. `odoo-bin neutralize` clears the URLs and keys and archives
  the connections.
- Backend replies are untrusted: HTML is escaped, links are limited to
  http/https/mailto, files are downloaded only from allowlisted hosts (https,
  or http to in-cluster hosts) with a size limit, and their type is detected
  from the content (HTML, SVG, XML and scripts become
  `application/octet-stream`).
- The n8n signing secret never leaves Odoo; the push key is stored hashed.

## License

LGPL-3.0 — see [LICENSE](LICENSE).
