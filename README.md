# Woow Odoo Discuss AI

Odoo 18 addons for **discuss AI**: internal and portal users chat
one-to-one with **AI assistants** in Discuss (called "AI contacts" before
18.0.2.0.0; the technical names `woow_ai_contact` / `woow.ai.contact` and the
URLs are unchanged). An AI assistant is the persona people chat with (a bot
partner, its prompt and messages, who may use it); it uses an **AI
connection**: where the brain is, **LiteLLM** (called with the OpenAI chat
completions API) or an **n8n** webhook, with its key and call settings.

[繁體中文說明](README_zh-TW.md)

## Three separate AI products

Since 2026-11-24 discuss AI, project AI and Live Chat AI are three separate
products. Each has its own runtime core and is downloaded and deployed on
its own; they share no code and no data.

| Product | Modules | Repository |
|---|---|---|
| Discuss AI (this repository) | `woow_ai_contact`, `woow_ai_contact_portal_discuss` | Gitea `woow-paas/Woow_odoo_discuss_ai` (GitHub mirror `WOOWTECH/Woow_odoo_discuss_ai`) |
| Project AI | `woow_ai_task` | Gitea `woow-paas/Woow_odoo_project_ai` |
| Live Chat AI | `im_livechat_ai` | GitHub `WOOWTECH/Woow_odoo_ai_livechat` |

The Live Chat bridge `woow_ai_contact_livechat` (Live Chat channels on this
core) was removed in 18.0.2.1.0; it was installed on no site.

| Module | Status | What it does |
|---|---|---|
| `woow_ai_contact` | available | AI assistants and AI connections (n8n, LiteLLM), durable reply queue, files both ways, push API, chats listed like OdooBot's, portal `/my/ai`, monthly usage |
| `woow_ai_contact_portal_discuss` | available (auto-installed with [woow_odoo_portal_discuss](https://github.com/WOOWTECH/woow_odoo_portal_discuss)) | One portal entry: the AI assistants become the "AI Assistants" tab of `/my/discussions`; `/my/ai` leads there |

## Alignment (contract v1.4)

The three products are configured and run the same way through one written
contract, [docs/CONTRACT.md](docs/CONTRACT.md): connection and assistant
fields, roles and menus, how a turn runs, the n8n and LiteLLM wire formats,
what people see, logs and usage, `neutralize.sql`, the zh_TW glossary and the
upgrade rules. **This release (18.0.2.4.0) implements contract v1.4.**

The contract package is copied byte for byte into
`woow_ai_contact/tests/contract/` (fixtures, the shared checks, `SHA256SUMS`
and `READY`; check with `cd woow_ai_contact/tests/contract && sha256sum -c
SHA256SUMS`). `tests/test_contract.py` runs the fifteen contract checks
against this module's own code (test tag `woow_ai_contract`; run it at the
default or info log level). Never edit the
package here: a contract change is a new contract version.

## Features

- Two layers: **AI connections** (system administrators: backend type, URL,
  write-only key, model, timeouts, retries, streaming, documents, files in
  replies, content logging; *Safe for Customers* and a readiness check) and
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
  with *Direct Chats in Discuss* off is never offered and gets no direct
  chat; no module of this product answers with it.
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
  default timeout (2 minutes for n8n), jobs resumed after a restart. While an
  assistant cannot answer (archived, or its connection not ready) no reply job
  is created and no backend is called: the person gets one notice. See
  *Server requirements*.
- LiteLLM answers are streamed (SSE) by default, so long answers are not cut
  by proxies such as Cloudflare (about 100 s without data).
- Bounded retries: only connection failures and HTTP 429/503 (0–2 times,
  default 1); never a read timeout or a 502/504/524 (tools may be running).
- Users can send images and files: up to 4 images (about 7 MB) of the last 3
  messages are inlined for LiteLLM; documents (PDF, xlsx, xls, docx, csv,
  txt, md, json) are sent as they are as file parts, Odoo converts nothing
  (setting *Documents Users Send*: `file`, or `link` for a model that refuses
  file parts); everything else is a signed 1-hour link (`web.base.url` must
  be the public address of Odoo).
- A file the model cannot read does not break the chat (18.0.2.3.0): when
  LiteLLM refuses a request with files (HTTP 400, 413, 415, 422 or 500), the
  same turn is sent again at once without the files of the earlier messages,
  then without any file. The model gets the file's download line and the note
  「模型無法讀取這個檔案，只附下載連結。」, and the conversation remembers it:
  later turns send that file as a link only, so they do not fail first.
- The model knows the current time (18.0.2.3.0): every request carries it,
  in the main company's time zone (its working schedule's, else its
  contact's), else the person's, else UTC. LiteLLM gets one line after the
  identity block, n8n the `now` object.
- A speaker label that a model copies from a history to the start of its
  answer (`[真人客服 …]`, `[客戶 …]`, `[負責同事 …]`) is removed before the
  answer, or a push text, is posted (18.0.2.3.0), so an answer never looks
  written by a person.
- The model knows who it talks to: a short identity block (account type,
  ids, language, time zone, then the name; no email) in the system message.
  The name comes last and is one line, brackets replaced, at most 80
  characters, and a name with an `@` is left out: everybody may choose their
  own name, so it cannot pass for an instruction or carry an address.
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
- Another module can answer other channels through hooks of
  `discuss.channel`: who asked (the message's author), author names in the
  history, which waiting questions a new one supersedes, the surface sent to
  the backend, the usage scope. See
  [docs/PROTOCOL.md](docs/PROTOCOL.md#surface). No module of this repository
  does; project AI and Live Chat AI have their own cores.
- A neutralized copy of the database (`odoo-bin neutralize`) never calls a
  real backend and takes no push: the AI connections lose their URL and key and
  are archived, and the push keys are removed.
- No Odoo-side tool calling: tools (for example an n8n workflow with the
  Odoo MCP client) live in the backend.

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
| Backend | `LiteLLM (OpenAI compatible)` or `n8n webhook` (stored as `openai` / `n8n`) |
| Endpoint URL | LiteLLM: base URL ending in `/v1`. n8n: the production webhook URL (a Chat Trigger: `…/webhook/<id>/chat`). `https` only (plain `http` allowed for `localhost` and `*.svc.cluster.local`) |
| API Key / Signing Secret | write-only; never shown again after saving. LiteLLM (required): the virtual key, sent as bearer key. n8n (optional): the HMAC signing secret (never sent); empty = requests are not signed, e.g. for a public n8n Chat Trigger. Changing the endpoint host or the backend type removes it |
| Model | LiteLLM only, required: the LiteLLM model name (it picks the deployment); without one the connection is *Blocked* and *Test Connection* fails |
| Timeout | the whole answer, retries included: default 300 s; a new n8n connection 120 s, n8n at most 300 s |
| Stream Replies | LiteLLM only, default on: SSE answer, fails after 30 s without any data |
| Retries | 0–2 (default 1), connection failures and HTTP 429/503 only |
| Documents Users Send | LiteLLM only: `file` (default) or `link` (for a model that refuses file parts) |
| Download Domains / Max File Size | hosts whose files in replies are attached (one per line, `*.example.com` allowed) / default 20 MB |
| Safe for Customers | LiteLLM: always (Odoo sends the conversation, never a tool). n8n: tick it after checking that the workflow looks up no company data, calls no tools and keeps no memory across conversations; it is cleared when the URL or the backend type changes. **Portal customers get answers and pushes only through a connection safe for customers**; employees use any ready connection. The connection form lists the assistants shared with portal customers while it is not ticked, and the assistant form warns |
| Readiness | *Ready* or *Blocked* with the reason: archived, no URL, no key or no model (LiteLLM). Shown on the form and searchable. While a connection is *Blocked*, its assistants create no reply job and call no backend: the person gets one notice |
| Debug | *Log Request Content* — keep off except while debugging |

*Test Connection* (connection and assistant forms) checks the backend without
running the AI. Only system administrators can read connections; replies read
them with sudo.

### AI assistants (the persona)

| Field | Meaning |
|---|---|
| Name, image, description | what users see; the bot partner follows them |
| Bot partner smart button | administrators can open the linked AI assistant directly from its bot contact; ordinary contacts have no button |
| AI Connection | required; several assistants may share one |
| System Prompt / History Messages | optional prompt (empty = the backend decides) / default 50 messages |
| Welcome / Error Message | first message of a new chat / reply when the backend fails, or when a waiting reply is given up after 30 minutes |
| Direct Chats in Discuss | default on. Off: no direct chat, not in "Start a conversation" nor on the portal, no push, and its bot partner stays archived. No module of this product answers with such an assistant, so it then answers nowhere |
| Allowed Groups | who may chat with it (default Internal User only); adding Portal opens it to every portal user (the form warns); empty with nobody shared = no direct chats: the bot partner stays archived, no chat is created and nobody finds it |
| Shared With | single users (typically portal customers) who may chat with it in addition to the groups. Added: their chat is created at once (welcome message, unread). Removed (and in no allowed group): the chat leaves their lists (history kept) and the AI only answers "You do not have permission to use this AI assistant" without calling the backend. Archiving the AI assistant is not unsharing |
| Push API | *Generate Push Key* shows the key once |

### Upgrading to 18.0.2.4.0 (contract v1.4)

From 18.0.2.3.0: one `-u woow_ai_contact` with the new code. No field, no
migration, no data change. What changes: a model may end its answer with a
line that is only a chat-template word, for example `[Response]` (seen on a
free model, 2026-11-28, and posted as it was). While the last line of an
answer that is not blank holds only `[<word>]` or `[/<word>]`, with `<word>`
one of `answer`, `assistant`, `context`, `end`, `eos`, `human`, `input`,
`inst`, `instruction`, `output`, `question`, `reply`, `response`, `system`,
`user` in any ASCII case, that line is removed with the white space before
it (before and again after the labels at the start are removed). A word
inside a line, at the start or in the middle, or another word (`[AI]`,
`[注意]`) stays. It applies to n8n replies, LiteLLM answers (streamed: on the
whole answer) and push texts. An answer of template lines only is empty (the
person gets the error message; a push answers 400 `empty_message`).

### Upgrading to 18.0.2.3.0 (contract v1.3)

From 18.0.2.2.0: one `-u woow_ai_contact` with the new image, both modules of
this repository from the same commit. No data is migrated: the upgrade adds
one column to the reply jobs (*Files Sent as Links Only*, the files the model
could not read, see below), empty.

**Before you upgrade: what can stop answering.** Nothing that answers today
stops: no readiness, model or customer rule changes. One edge case: an answer
(or a push text) made only of a copied speaker label (for example
`[負責同事 王小明]` and no text) is now empty, so the person gets the error
message (a push answers 400 `empty_message`), as for any empty answer. To see
which time zone the current time will use, run this read-only query (where the
Resource module is installed, for example with Project; without it, the second
form):

```sql
SELECT c.id, c.name, rc.tz AS schedule_tz, p.tz AS partner_tz
  FROM res_company c LEFT JOIN resource_calendar rc ON rc.id = c.resource_calendar_id
  JOIN res_partner p ON p.id = c.partner_id;
SELECT c.id, c.name, p.tz AS partner_tz FROM res_company c JOIN res_partner p ON p.id = c.partner_id;  -- no Resource
```

The row of the main company (the one replies run under) counts: its
`schedule_tz`, else its `partner_tz`, else each person's own time zone, else
UTC.

What changes:

- **The current time** (contract v1.3: without it a model guesses the date,
  and may tell a customer on a Saturday that it is Wednesday): every request
  carries it. LiteLLM: one line of the system message, after the identity
  block and before the conversation events,
  `Current time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00).`
  n8n: `"now": {"utc", "local", "tz", "weekday"}`. The time zone is the first
  one set of: the company's, the person's own (their preferences), UTC. The
  company is the main company (the one replies run under: replies run as the
  superuser). Its time zone is the *Timezone* of its working schedule (its
  *Default Working Hours*, where the Resource module is installed, for example
  with Project: with Employees installed, Settings → Employees → *Company
  Working Hours*; in developer mode, Settings → Technical → Resource →
  *Working Schedules*), else the `tz` of the company's own contact (no form
  shows it: an import of that contact with a `tz` column, or
  `env.company.partner_id.tz = 'Asia/Taipei'` in an Odoo shell). A name that is not a known time zone counts as none. The
  conversation events block of a bridge uses the same time zone.
- **Labels in answers and push texts**: a leading `[真人客服 …]`, `[客戶 …]` or
  `[負責同事 …]` label (or the kind alone), which a model may copy from a
  history, is removed from every text the AI posts (n8n replies, LiteLLM
  answers streamed or not, and push texts), with the white space around it
  (what Python's `str.isspace()` counts, so also U+3000 and no-break spaces,
  and the zero-width U+200B and U+FEFF). A label directly followed by `(` is
  the text of a Markdown link (`[客戶](https://…)`) and stays; so does a bracket
  later in the text, or another leading bracket (`[注意] …`,
  `[客戶服務中心] …`). Discuss AI labels nobody in direct chats. Where another
  module turns author names on (`_woow_ai_history_names`), a leading
  `[<name>]` of a person it labelled is removed too, unless a later line also
  starts with such a label (a list of who does what stays). The assistant's
  own welcome and error messages are posted as written.
- **A file the model cannot read** (one PDF that the model, or the route
  LiteLLM picks, refused used to make every later turn of that chat fail,
  because the files of the last messages are sent with every turn): see
  *Features*. The extra requests are no retries (no wait, not counted in
  *Retries*); the answer's *Timeout* bounds them all, and none is started
  with less than one second left. Before each one, as before a retry, the
  job's checks run again (the connection ready and, for a customer, safe for
  customers; the person still allowed; the assistant still answering the
  chat, not paused; no newer message waiting): when one fails, or the request
  cannot be built, nothing more is sent (and no call log row is written), the
  refusal stands and the job ends as those checks decide. Each request sent
  has its own call log row (the refused ones `http_error`) and its own
  current time. When none succeeds, the turn fails as before, and nothing is
  remembered.
- **The remembered files** are kept on the conversation's reply jobs: each
  job that runs carries the conversation's whole list, and the daily cleanup
  of jobs older than 30 days keeps the newest job that carries one, so they
  last as long as the conversation, also after a month without messages.
  Changing the connection or the model does not clear them. Where such a file
  would be sent as a file part, the model gets its line and the note instead;
  elsewhere (an image older than the last 3 messages, a document of an older
  message or too large, documents in `link` mode) it is shown as usual. To
  find the conversations that remember files: Discuss → Configuration →
  *Reply Jobs*, filter **Files Sent as Links Only** (the list can show the
  column of that name). To send them as files again (for example after
  switching to a model that reads PDFs), open one of those reply jobs and
  click **Forget Files Sent as Links**: it clears the list of the whole
  conversation (a file that is refused again is remembered again).
- New zh_TW terms for the new field and button; no existing translation
  changes.

Rollback to 18.0.2.2.0: stop web and cron, switch to the 18.0.2.2.0 image, run
`-u woow_ai_contact`, start web and cron. 18.0.2.2.0 has no fallback, no time
line and no label rule: a chat with a file the model cannot read fails again
until the file leaves the last messages. The rollback drops the new column
(the remembered files are forgotten); upgrading again starts with an empty
list.

### Upgrading to 18.0.2.2.0 (contract v1.2)

Production goes from 18.0.1.8.1 straight to 18.0.2.2.0, together with project
AI (18.0.2.1.0 is not deployed on its own). The 18.0.2.0.0 and 18.0.2.1.0
steps below run first, in the same `-u`.

**Before you upgrade: what can stop answering.** Run these read-only queries
on the database and check each id:

```sql
-- 1. Active assistants whose connection is not ready (archived, no URL, LiteLLM without key or model):
--    from 18.0.2.2.0 they answer with one notice and no backend call. On 18.0.1.8.1 the settings
--    are still on the assistant: run the second form.
SELECT c.id, c.name, n.id AS connection_id, n.backend_type
  FROM woow_ai_contact c JOIN woow_ai_connection n ON n.id = c.connection_id
 WHERE c.active AND (NOT n.active OR COALESCE(btrim(n.endpoint_url), '') = ''
       OR (n.backend_type = 'openai' AND (COALESCE(n.api_key_secret, '') = '' OR COALESCE(btrim(n.model), '') = '')));
SELECT id, name, backend_type FROM woow_ai_contact
 WHERE active AND (COALESCE(btrim(endpoint_url), '') = ''
       OR (COALESCE(backend_type, 'openai') = 'openai'
           AND (COALESCE(api_key_secret, '') = '' OR COALESCE(btrim(model), '') = '')));   -- 18.0.1.8.1
-- 2. n8n timeouts above 90 s (they become 90 s: the wait 18.0.2.1.0 and older applied anyway).
--    On 18.0.1.8.1 the timeout is still on the assistant: run the first form there, the second on 18.0.2.x.
SELECT id, name, timeout_seconds FROM woow_ai_contact
 WHERE backend_type = 'n8n' AND timeout_seconds > 90;                                    -- 18.0.1.8.1
SELECT id, name, timeout_seconds FROM woow_ai_connection WHERE backend_type = 'n8n' AND timeout_seconds > 90;
-- 3. Exactly what the upgrade ticks: active assistants with direct chats on that portal customers chat
--    with (Portal group allowed, or an active portal user shared) on an n8n connection not yet safe for
--    customers. The upgrade ticks those connections so they keep answering; check the workflows. On
--    18.0.1.8.1 (no connections yet, every assistant gets direct chats): run the second form.
SELECT DISTINCT c.id, c.name, n.id AS connection_id, n.backend_type, n.customer_safe
  FROM woow_ai_contact c JOIN woow_ai_connection n ON n.id = c.connection_id
  LEFT JOIN woow_ai_contact_res_groups_rel g ON g.contact_id = c.id
  LEFT JOIN woow_ai_contact_shared_user_rel s ON s.contact_id = c.id
 WHERE c.active AND c.discuss_direct_chat AND n.backend_type = 'n8n' AND NOT COALESCE(n.customer_safe, FALSE)
   AND (g.group_id = (SELECT res_id FROM ir_model_data WHERE module = 'base' AND name = 'group_portal')
       OR s.user_id IN (SELECT u.id FROM res_users u JOIN res_groups_users_rel r ON r.uid = u.id
                         WHERE u.active AND r.gid = (SELECT res_id FROM ir_model_data
                                                      WHERE module = 'base' AND name = 'group_portal')));
SELECT DISTINCT c.id, c.name, c.backend_type
  FROM woow_ai_contact c
  LEFT JOIN woow_ai_contact_res_groups_rel g ON g.contact_id = c.id
  LEFT JOIN woow_ai_contact_shared_user_rel s ON s.contact_id = c.id
 WHERE c.active AND c.backend_type = 'n8n'
   AND (g.group_id = (SELECT res_id FROM ir_model_data WHERE module = 'base' AND name = 'group_portal')
       OR s.user_id IN (SELECT u.id FROM res_users u JOIN res_groups_users_rel r ON r.uid = u.id
                         WHERE u.active AND r.gid = (SELECT res_id FROM ir_model_data
                                                      WHERE module = 'base' AND name = 'group_portal')));
                                                                                         -- 18.0.1.8.1
```

Fill in the model (LiteLLM picks the deployment by its name) or the key, or
archive such assistants, before the upgrade.

Only the Portal group under *Allowed Groups* and the portal users under *Shared
With* count as sharing an assistant with customers (for the upgrade's tick and
the forms' warnings). A portal user who reaches an assistant through another
group gets the customer notice after the upgrade until its n8n connection is
ticked *Safe for Customers*.

Order: take a snapshot of the database and the filestore; stop web and cron;
run `odoo -d <db> -u woow_ai_contact --stop-after-init` once with the new
image (both modules of this repository from the same commit); start web and
cron. Then read the upgrade log's INFO lines `woow_ai_contact 18.0.2.2.0:`
(ids and counts only): the LiteLLM connections marked safe for customers, the
n8n timeouts set to 90 s (with the longest timeout before and after: the
dispatcher's time budget follows it), the assistants on a connection that is
not ready, the translations reloaded.

What changes:

- **Safe for Customers** (contract "F4"): a LiteLLM connection is always safe
  for customers; an n8n connection only once an administrator ticks it, and
  the tick is cleared when the workflow URL or the backend type changes. The
  18.0.2.0.0 boxes *Looks Up Data or Calls Tools* and *Keeps Memory or
  Transcripts* decide nothing any more; they are hidden and kept one version
  (their columns) for a rollback.
- **Portal customers**: they get answers and pushes only through a connection
  safe for customers. A portal customer (their active account is a portal
  user) who writes to an assistant on an n8n connection that is not ticked
  gets one notice (「這個 AI 助理目前沒有開放給客戶使用。」) and no answer, also
  when the connection is unticked while the reply waits or runs; a push to them
  answers 403 `not_customer_safe`. So that nothing in use stops, the upgrade
  ticks the n8n connections of the active assistants already shared with
  portal customers (direct chats on) and logs their ids; each such connection
  shows a *Ticked by the Upgrade* ribbon on its form (the note and its Confirm
  button are on the Capabilities tab; the list has a column and a filter of
  that name) until an administrator checks the workflow (no company data,
  no tools, no memory across conversations) and confirms or unticks it.
- **Readiness gate**: an assistant whose connection is not ready gets no reply
  job and no backend call; the person gets one notice per blocked period (a
  notification, never read as history), cleared when the AI answers again.
  18.0.2.1.0 called the backend anyway and posted the error message each time.
  The archived-assistant note is a notification too. A waiting reply checks
  again when it runs and before its answer is posted: when an administrator
  changed the connection or the assistant meanwhile and the AI cannot answer,
  the person gets the notice instead (no call, no answer); a person who may no
  longer use the assistant gets no answer. The check runs again right before
  the request is sent and before each retry, but a request already on its way
  when the change is saved may still go out (its answer is then not posted).
- A reply that waited more than 30 minutes is given up with the error message
  (it was dropped silently), unless a newer message already took over.
- n8n: a new connection waits 120 s, at most 300 s (was a fixed 90 s cap);
  stored values above 90 s become 90 s, so no effective wait changes.
- LiteLLM metadata never carries the email any more. The n8n body and the ping
  add `assistant` (the same value as `contact`, kept for existing workflows).
- The identity block names the kind of account first and the person's name
  last, as one line (see *Features*); a name with an `@` (a partner named
  after an email address) counts as no name, in the identity, the metadata
  and the history. Call logs, job errors and the server log keep the type of
  an unexpected exception (and, in the server log, its code lines), never its
  text: it may hold a key, a signed URL or an upstream answer. Every handler
  of the module logs that way.
- Message and reply text is handled in linear time: a message of 200,000
  spaces, or a reply full of unclosed markers, no longer holds a worker for
  minutes.
- Files in replies: all the files of one answer share 45 s and 100 MB, every
  download has a deadline, and any download failure leaves the link. Quotes and
  lists nested deeper than 8 levels render flat; links with a backslash or
  userinfo (`user@host`) stay plain text.
- With project AI on the same database, each AI dispatcher counts the other
  one (see *Server requirements*); the assistant form recommends one cron
  thread per AI dispatcher plus one. The runner's time budget counts an n8n
  connection at its stored timeout, at most 300 s (the longest an n8n answer
  can take).
- AI Usage: total tokens are stored (sortable, summed in the list and its
  groups); pushes are counted too, once committed.
- Menus: AI Connections now comes before AI Assistants.
- Translations: the upgrade reloads this module's zh_TW translations over the
  old ones, as 18.0.2.1.0 does (後端網址, 未就緒, 歡迎訊息...). A translation an
  administrator changed for this module's records is replaced.
- `neutralize.sql` also resets *Safe for Customers* (LiteLLM only) and removes
  the push keys; *Direct Chats in Discuss* stays as it is.
- Uninstalling the module drops its tables: connections and their keys, jobs,
  call logs and usage.

Rollback: production's previous version is 18.0.1.8.1. Stop web and cron,
switch to the image with 18.0.1.8.1 (every AI module installed on the site in
it), run `-u woow_ai_contact` with it, start web and cron; the 18.0.1.8.1
caveats of the 18.0.2.1.0 section below apply (settings kept on the
assistants, assistants created after the upgrade, *Direct Chats in Discuss*,
a second upgrade). Back on 18.0.2.1.0 (another site): *Safe for Customers* is
computed again from the two boxes but keeps its stored values until they
change (18.0.2.1.0 only shows it); n8n timeouts stay at most 90 s there anyway.
A stored total-token column is left in place and refreshed by the next upgrade.

Two more rollback caveats:

- The n8n body has `assistant` only from 18.0.2.2.0 (`surface` from
  18.0.2.0.0; 18.0.1.8.1 sends neither, only `contact`). Until the rollback
  window is closed, a workflow should read `assistant` and fall back to
  `contact`, and work without `surface`.
- Upgrading again after a rollback: the first upgrade is recorded (system
  parameter `woow_ai_contact.upgrade_18_0_2_2_0`), and a later run settles only
  the connections that upgrade creates itself (from 18.0.1.8.1 every assistant
  gets a new connection, which is set up as on the first upgrade). Connections
  kept by a rollback to 18.0.2.1.0 keep what administrators decided since (an
  n8n timeout above 90 s, an unticked connection). Connections created while
  the site was back on 18.0.2.1.0 are not settled by that later upgrade either
  (no tick for customers, no 90 s clamp), and the "ticked by the upgrade" note
  of the first upgrade is gone on this path: after such an upgrade, check by
  hand the n8n connections of assistants shared with portal customers, and the
  n8n timeouts.

### Upgrading to 18.0.2.1.0 (n8n and LiteLLM only)

Order (there is no SQL step):

1. Take a snapshot of the database and the filestore: restoring it is the
   way back if anything goes wrong.
2. If `woow_ai_contact_livechat` is installed (no site has it; it is no
   longer in this repository), uninstall it with the current image: the
   upgrade stops with a message while it is installed. A database that ran
   the unreleased code of closed PR #4 (also numbered 18.0.2.1.0, with
   `woow_ai_task` on this core; sandboxes only) cannot be upgraded in place:
   restore it from an 18.0.2.0.0 snapshot first.
3. Stop every Odoo process that serves the database, web and cron (on the
   PaaS: both to 0 replicas). Old processes must not run on the upgraded
   schema: 18.0.2.0.0 code reads the Hermes columns that the upgrade drops.
4. With the new image (both modules of this repository from the same
   commit), run `odoo -d <db> -u woow_ai_contact --stop-after-init` once.
   `woow_ai_contact_portal_discuss` is upgraded with it. A second run changes
   nothing.
5. Start web and cron with the new image.
6. Read the upgrade log's INFO lines (with a log level above INFO they are
   not written: check the *AI Connections* list instead):
   - `Hermes is not supported any more` lists the id and backend of each
     connection that was marked as a Hermes agent (18.0.2.0.0) or whose
     endpoint host name contains "hermes" (any version, 18.0.1.x included).
   - `possibly Hermes` lists the LiteLLM connections set up the way Hermes
     ones were: no model, or *Documents Users Send* `link`. A Hermes behind a
     host not named "hermes" (for example a PaaS Hermes on a `paas-cs-…`
     host) is not found by its host name; this line is the only hint.

   Point such connections at LiteLLM or n8n, or archive them. When a former
   Hermes connection moves to LiteLLM, set *Documents Users Send* back to
   `file`, fill in the model, and enter the LiteLLM key in the same save (a
   new host removes the saved key).

What changes:

- From 18.0.1.x (production runs 18.0.1.8.1): the 18.0.2.0.0 step below
  runs first, then this one. A contact that points at a Hermes server
  becomes an ordinary LiteLLM connection and keeps answering; it shows
  *Blocked* until it has a model.
- From 18.0.2.0.0: the *Hermes Agent* flag and *Locked Baseline Confirmed*
  are removed with their columns. A connection that had them is kept as it
  is (backend, active, URL, key, settings) and is an ordinary connection of
  its backend from now on: its readiness no longer waits for the
  confirmation (direct chats never checked it).
- A LiteLLM connection needs a model: without one it shows *Blocked* and
  *Test Connection* does not pass, because LiteLLM picks the deployment by
  the model name. Until 18.0.2.1.0, direct chats did not check readiness, so
  such a connection kept calling its backend; from 18.0.2.2.0 it answers with
  one notice and no call (see the 18.0.2.2.0 section).
- Replies are no longer filtered for Hermes: a `MEDIA:<path>` line that a
  Hermes server still behind a connection prints (a file it could not send)
  is now shown as written, path included, where earlier versions replaced it
  with a note. Move such connections to LiteLLM or n8n soon.
- The stored backend value stays `openai`; only its label reads LiteLLM.
- Translations: the upgrade loads this module's shipped translations, in
  every installed language but English, over the existing ones of this
  module's own records: field labels and helps, option names, views, menus,
  actions and the constraint message. Odoo 18 builds such as the PaaS
  image's 18.0-20250807 keep the old translation of a label or help whose
  English changed, so a zh_TW database would otherwise still show texts
  naming Hermes or Live Chat, or 「AI 聯絡人」. A translation an
  administrator changed for one of these records is replaced by the shipped
  one. Not touched: the names of the core models this module extends
  (Contact, User, Discussion Channel), administrators' own names included,
  and noupdate records (the scheduled actions, the bot tag). The 18.0.1.8.1
  field records kept for a rollback (shown only under Technical > Fields)
  keep their old texts.

Rollback (no SQL step either): roll back only to an image with
`woow_ai_contact` 18.0.1.8.1 or later. Stop web and cron, switch to the
previous image (the whole repository at that version), run
`odoo -d <db> -u woow_ai_contact --stop-after-init` with it, then start web
and cron. If that `-u` fails, restore the snapshot of step 1. Do not add
`--i18n-overwrite`: the older `.po` renames the core Discussion Channel model
to 「討論頻道」 in zh_TW, and with `-u all` the flag overwrites the
translations of every module, administrators' changes included.

- Not below 18.0.1.8.1: the `-u woow_ai_contact` of 18.0.1.8.0 deletes the
  recovery cron of Live Chat AI (`im_livechat_ai`), which has the same code.
  A site still on 18.0.1.8.0 moves to 18.0.1.8.1 before this upgrade.
- Back on 18.0.2.0.0: a connection whose host name contains "hermes" is
  marked as a Hermes agent again, unconfirmed, so it shows *Blocked* until
  it is confirmed (display only: direct chats keep answering). A flag
  ticked by hand does not come back. In zh_TW, field labels, helps and
  option names keep their 18.0.2.1.0 wording; view texts changed since
  18.0.2.0.0 come back in its wording.
- Back on 18.0.1.8.1: that version reads the backend settings kept on each
  assistant from before the upgrade (see below); nothing done on the
  connections afterwards is there. An assistant created after the upgrade
  has no settings at all. An assistant whose connection key was changed or
  removed, or that was moved to another connection, has lost its kept key.
  Both answer only with the error message until you set them again on the
  assistant, or archive them. A URL, model or other setting changed on a
  connection after the upgrade is not there either: the assistant uses its
  kept old value.
  - 18.0.1.8.1 has no *Direct Chats in Discuss*: an assistant that has it
    off is offered to its allowed users again (they get a pinned chat with
    it). Before rolling back, archive such assistants, or clear their
    allowed groups and shared users. After upgrading again the setting is
    on for every assistant.
  - Upgrading again later runs the 18.0.2.0.0 step again and gives every
    assistant a new connection. The connections of the first upgrade stay,
    with no assistant (0 in the *Assistants* column) and the key from before
    the rollback: remove their key (*Remove API Key*) and archive them
    (connections with usage rows cannot be deleted).

`odoo-bin neutralize` with the 18.0.2.1.0 code also works on a database still
on 18.0.1.x (no AI connections yet, for example a production copy
neutralized before `-u`); the 18.0.2.0.0 file stopped there with
`relation "woow_ai_connection" does not exist`.

### Upgrading from 18.0.1.x (18.0.2.0.0)

- Every AI contact becomes an AI assistant with its own new AI connection
  (named `<assistant name> (AI Connection)`), made from its backend settings; the
  key is copied from SQL column to SQL column. Nothing to do for the replies
  to keep working.
- From 18.0.2.0.0 to 18.0.2.1.0 only, each connection's capabilities were then
  declared (they started as "not safe for customers"); from 18.0.2.2.0 see
  *Safe for Customers* in the 18.0.2.2.0 section.
- The old backend columns stay in `woow_ai_contact` (18.0.2.1.0 keeps them
  too), so the 18.0.1.8.1 code still runs on the database (rollback: the previous image,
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

#### Cron workers next to project AI

Project AI (`woow_ai_task`) has its own priority-1 dispatcher cron. Each AI
dispatcher keeps one cron worker for its pass: up to its window, plus the
longest connection timeout, plus 60 s.

- Plan one cron thread per AI dispatcher plus one for every other cron:
  `max_cron_threads` >= 3 with both modules on one database. The assistant
  form gives the number for the dispatchers it counts.
- When the AI dispatchers are as many as the cron threads (for example 2 and
  2), both use short passes (a 60 s window, a 5 s wait), so the other crons get
  a turn between passes.
- With a single cron thread, `limit_time_real_cron` must cover both passes:
  otherwise replies run in thread mode (the assistant form says so).
- A threaded cron process needs `db_maxconn` >= both modules' concurrency + 6.
- Live Chat AI runs its replies in web threads (its cron only recovers lost
  jobs): it is not counted.

### LiteLLM

AI connection: Backend *LiteLLM (OpenAI compatible)*, Endpoint URL
`https://<your-litellm-host>/v1` (or the in-cluster
`http://<service>.<namespace>.svc.cluster.local:<port>/v1`), API Key = a
LiteLLM virtual key (scope it to the models of the assistants using it, with
rpm/tpm limits where a budget cannot cap a subscription pool), Model = a
LiteLLM model name. Keep *Stream Replies* on. *Documents Users Send*: `file`
(LiteLLM passes PDF, Word and Excel files to models that read them), `link`
for a model that refuses file parts. A model (or the route LiteLLM picks)
that refuses one file no longer breaks the chat: the turn is sent again
without the files (see *Features*); a model that refuses every file is still
better served with `link` (no refused request first). Neither `user` nor
`metadata` is part of the model's prompt: the identity and the current time
reach the model through the system message. The metadata never carries the
email.
A LiteLLM connection is always safe for customers: Odoo never sends tools.

### n8n

The n8n request and answers follow contract v1.4, like project AI and Live Chat
AI, so one workflow can serve the three products (it reads `assistant` and
`surface`; `now` gives the current time, put it into the agent's system
message). **Existing Chat Trigger workflow**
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
300 s window). A proxy such as Cloudflare may cut a call that sends no data
for about 100 s: for long workflows use an in-cluster URL, or answer
`{"skip": true}` quickly and reply with the push API.

## Protocol

Request/response formats for both backends (LiteLLM, n8n), reply rendering
rules, the push API and signed attachment URLs:
[docs/PROTOCOL.md](docs/PROTOCOL.md).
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
- Files in replies are fetched by the server from the hosts listed in
  *Download Domains*. Only the host name is checked, not the address it
  resolves to: list exact hosts you trust, and a wildcard only on a domain
  where nobody else can create host names.
- The n8n signing secret never leaves Odoo; the push key is stored hashed.
- Rows the module creates with sudo while it handles a post or a route (the
  reply job, call logs, reply files, the AI chat) take explicit values only: a
  client's `default_<field>` context keys (which `/mail/message/post` applies)
  are dropped first, so nobody can forge a job's state, runs or start.
- LiteLLM never receives the email (neither in the metadata nor in the system
  message), not even as a name: a name with an `@` counts as no name. The
  person's name reaches the model as one cleaned line, last in the identity
  block.
- Keys, headers, upstream answers and exception texts never appear in call
  logs, job errors, notifications or the server log (contract v1, checked by
  `test_logs` for every handler: no exception is passed to a logger except
  the module's own, whose texts are fixed sentences or host names; and for the
  backend call by
  `test_contract`).
- Portal customers get answers and pushes only through connections *Safe for
  Customers* (LiteLLM always; n8n once an administrator checked the workflow):
  an n8n workflow that looks up company data, calls tools or keeps memory never
  answers a customer by mistake. The forms warn while an assistant shared with
  them uses a connection that is not ticked.

## License

LGPL-3.0 — see [LICENSE](LICENSE).
