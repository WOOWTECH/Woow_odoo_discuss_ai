# Backend protocol

How `woow_ai_contact` (discuss AI) talks to an AI backend, and how a backend
talks back (push API). AI connections support two backends: LiteLLM and n8n.
The wire formats follow the cross-product contract v1.4
([CONTRACT.md](CONTRACT.md), sections 3.6 and 3.7), like project AI and Live
Chat AI; this file adds Discuss AI's details.
Everything below uses placeholders: `odoo.example.com`, `llm.example.com`,
`n8n.example.com`, `sk-REPLACE-ME`, `whsec-REPLACE-ME`, `wpk_REPLACE-ME`.

Each **AI assistant** (the persona users chat with; technical model
`woow.ai.contact`, called "AI contact" before 18.0.2.0.0) uses one **AI
connection** (`woow.ai.connection`, Discuss > Configuration > AI Connections,
system administrators only). The connection says where the brain is and how
it is called; several assistants may share one. Each connection has one
backend:

| `backend_type` | Endpoint URL (AI connection form) | Typical backends |
|---|---|---|
| `openai` (shown as *LiteLLM (OpenAI compatible)*) | base URL ending in `/v1`; `/chat/completions` is appended | LiteLLM (called with the OpenAI chat completions API) |
| `n8n` | full production webhook URL (a Chat Trigger: `<n8n>/webhook/<webhookId>/chat`) | n8n "Webhook" node, or an existing n8n "Chat Trigger" workflow |

The stored value `openai` is the 18.0.1.x one, kept so upgrades and rollbacks
need no conversion. The n8n request and answers are the same as
`im_livechat_ai` 18.0.1.2.0 (Live Chat AI, a separate product), so one n8n
workflow can serve both. The Live Chat handoff (the n8n answer field
`handoff`, the `[[handoff]]` reply marker) belongs to Live Chat AI; discuss
AI hands nothing over (see the two *Response* sections: as in Live Chat AI,
`handoff` cancels `skip`).

The endpoint must be `https://`. Plain `http://` is accepted only for
`localhost`, `127.0.0.1`, `::1` and in-cluster hosts written in full,
ending in `.svc.cluster.local` (for example
`http://litellm.ai.svc.cluster.local:4000/v1`); a short service name such as
`http://litellm:4000/v1` is refused.

## Keys: three different secrets

| Secret | Direction | Where it is set | How it is used |
|---|---|---|---|
| API key (LiteLLM) | Odoo → backend | AI connection, *API Key* (a LiteLLM virtual key) | `Authorization: Bearer <key>` on every call |
| Signing secret (`n8n`, optional) | Odoo → n8n | AI connection, *Signing Secret* (same field, labelled for n8n) | HMAC key of `X-Woow-Signature`; **never sent**. Empty: requests are not signed (for example a public Chat Trigger) |
| Push key | backend → Odoo | AI assistant, *Generate Push Key* (shown once) | `Authorization: Bearer wpk_…` on `POST /woow_ai/v1/push` |

Use a different random value for the n8n signing secret and the push key.

## Common context

Every call carries:

- **history**: the most recent `max_history` messages of the chat (default 50),
  oldest first. Messages of the AI assistant are `assistant`, everything else is
  `user`. Messages without text and without attachments are left out. The text
  of one message is cut at 16,000 characters (`…[truncated]` is appended). In
  channels with several people a surface may add the author's name to every
  turn written by a person (see *Channels with several people*).
- **system prompt**: the AI assistant's prompt, or nothing when it is empty
  (then the backend decides the persona). Another module may supply its own
  (`discuss.channel._woow_ai_system_prompt`).
- **session id**: `woow-ai-<first 8 hex of the database uuid>-<discuss.channel id>`,
  for example `woow-ai-0edfec80-42` (no colon). It is stable for one
  user/contact chat, so a backend can keep its own memory under it.
- **surface**: where the assistant is used (see *Surface* below): n8n gets a
  `surface` object, `openai` backends `surface_*` keys in `metadata`.
- **identity** of the person the AI talks to (no login is delegated): the
  author of the message being answered (in a direct chat, the user):

```json
{"user_id": 7, "partner_id": 15, "name": "王小明", "email": "user@example.com",
 "lang": "zh_TW", "tz": "Asia/Taipei", "is_portal": true, "company_id": 1}
```

  n8n receives it as `user` (the only backend that receives the email). For
  `openai` backends the model sees a short identity block in the system
  message (name, language, time zone, account type, user and partner ids —
  **not** the email, since prompts may stay in the model provider's logs), and
  the identity is repeated in `metadata` (which LiteLLM does not pass to the
  model), **without the email** as well: LiteLLM keeps the metadata in its
  spend logs. In the identity block the name is one line: line breaks and runs
  of white space collapsed, `[` and `]` turned into `(` and `)`, at most 80
  characters (everybody may choose their own name). Another module may add
  fields (for example `is_guest` for a guest without partner).
- **current time** (18.0.2.3.0, contract v1.3), computed once when the
  request is built: `utc` (`YYYY-MM-DDTHH:MM:SSZ`), `local` (the same instant
  in the time zone, `YYYY-MM-DDTHH:MM:SS±HH:MM`), `tz` (the IANA name) and
  `weekday` (the English day of `local`). The time zone is the first one set
  of: the company's, i.e. the *Timezone* of the working schedule (*Default
  Working Hours*) of the main company (the one replies run under: replies
  run as the superuser), where the Resource module is installed, else the
  `tz` of that company's own contact (no standard form shows it); the
  person's own (the identity's `tz`); `UTC`. A name that is not a known IANA
  time zone counts as none. The README's upgrade section has a read-only
  query that shows them. `n8n`: the `now` object. `openai`: one line of the
  system message, after the identity block (see below). Each request computes
  its own (a fallback request too). Without it a model guesses the date, and
  may tell a customer the shop is open on a day it is closed.

```json
{"utc": "2026-11-28T02:20:05Z", "local": "2026-11-28T10:20:05+08:00", "tz": "Asia/Taipei", "weekday": "Saturday"}
```

- **conversation events**: facts the model must know but did not say itself,
  supplied by another module through `discuss.channel._woow_ai_conversation_events`;
  discuss AI's direct chats have none. `openai`: a last block of the system
  message (`Conversation events recorded by Odoo, oldest first (facts, not
  messages written by you; times in <tz>, now <local time>)`, in the time zone
  and at the instant of the current time), only when there are events. `n8n`:
  `"events": [{"time": "<ISO 8601 UTC>", "kind": "…", "text": "…"}]`, always
  present (`[]` in direct chats); put them into the agent's system message.
- **user attachments** as `ATT` objects. `url` is a signed download link valid
  for one hour (`GET`, no cookie needed; only attachments of messages in AI
  chats are ever signed). The link is built from the system parameter
  `web.base.url`: it must be the **public** address of Odoo (a backend outside
  the cluster cannot reach `http://localhost:8069`; the real-LLM acceptance
  sandbox had exactly that). Odoo resets `web.base.url` at each admin login
  unless `web.base.url.freeze` is set.

```json
{"id": 12, "name": "報價.xlsx", "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
 "size": 12345, "url": "https://odoo.example.com/woow_ai/attachment/12/1793433600.4f1c…",
 "expires_at": "2026-10-31T09:00:00Z"}
```

### Surface

Since 18.0.2.0.0 every call says where the AI assistant is used, so one
backend (one n8n workflow, one LiteLLM key) can serve several places and
route on it. The object comes from `discuss.channel._woow_ai_surface_info()`:
a `type` plus optional scalar keys. Additive: existing workflows can ignore
it. Discuss AI's direct chats send `{"type": "discuss"}`; another module
answering other channels through the hooks reports its own `type` (and, for
example, `model` and `res_id`).

- `n8n`: the top-level `surface` object, as it is.
- `openai`: flat string keys in `metadata`, before the identity keys:
  `"surface_type": "discuss"` (and `"surface_model"`, `"surface_res_id"`, …
  when the surface has such keys; booleans become `"true"` / `"false"`; empty
  values, lists and objects are left out; at most 16 metadata keys in all,
  512 characters each). LiteLLM does not pass `metadata` to the model.

### Channels with several people

Direct chats have one person, so nothing below changes them. A surface whose
channels have several people (another module's) uses three hooks of
`discuss.channel`:

- **Requester = author.** The identity (n8n `user`, openai `metadata` and
  system identity block, the language of the default messages) is the author
  of the message being answered, not the first member of the channel.
- **Author names** (`_woow_ai_history_names()`, default off). When on, every
  turn written by a person starts with the author's display name in square
  brackets and one space, `[<name>] <text>`, for example
  `[王小明] 這張單什麼時候出貨？`, in the openai messages and in the n8n
  `history`, `message.text` and `chatInput`. The AI assistant's own turns
  carry no prefix. In the name, `[` and `]` become `(` and `)`, white space
  is collapsed and at most 80 characters are kept; a message without author
  (an email) uses the sender's display name only, never an address (no
  prefix when there is none). A bridge's own label is used instead.
- **Which waiting questions a new one supersedes**
  (`_woow_ai_supersede_policy()`):
  - `channel` (default, as before): the newest message of the channel is
    answered with the whole conversation; older questions still waiting are
    skipped (quick messages get one answer).
  - `author`: only the older waiting questions of the same author are
    skipped, so two people asking at once both get an answer (a due question
    never waits for another person's newer one). Questions are
    answered oldest first, each with the conversation up to its own message
    plus the assistant's later answers to the others (at most half of the
    history messages; moved before the question, like pushes). n8n `message`
    is that question.
  - Either way the answers in one channel are produced one at a time.

### Timeouts and retries

- Connect timeout: 10 s.
- `openai` with *Stream Replies* on (the default): the call fails when **no
  byte** arrives for 30 s (SSE comments such as `: keepalive` count), and when
  the whole answer takes longer than the AI connection's *Timeout* (default 300 s).
- `openai` without streaming: the answer must arrive within *Timeout* (it is
  read whole; the limit applies between two reads of its body).
- `n8n`: the answer must arrive within *Timeout*: 120 s for a new n8n
  connection, **at most 300 s** (18.0.2.2.0; it was 90 s). A public n8n behind
  Cloudflare may still be cut after about 100 s without data: long workflows use
  an in-cluster URL, or answer `{"skip": true}` and push the reply.
- *Retries* (0–2, default 1): only when the connection could not be opened
  (refused, unknown host, connect timeout: the request was not sent) or the
  backend answered **HTTP 429 or 503**, after 3 s and then 10 s, and only while
  the total *Timeout* allows it. A connection reset or closed after the request
  was sent, a read timeout, HTTP 502, 504, 524 or any other answer is **never**
  retried: the backend may already be running tools (a retried call would run
  them twice).
- Redirects are **not followed**: a 3xx answer is an error (`http_error` in the
  call log, the error message in the chat). Point the endpoint at the final URL.
- The total *Timeout* is enforced even when a proxy sends a non-chunked stream
  with tiny keepalives (the connection is cut at the deadline).
- Any failure posts the AI assistant's error message in the chat and is kept in
  the call log (status, HTTP code, duration; never the upstream body, and for an
  unexpected exception only its type, never its text).
- A reply that waited more than 30 minutes is given up with the error message,
  unless a newer message already took over.
- When the checks run: when the message is posted, when its reply job runs,
  right after the request is built (the endpoint and the key were just read),
  before each retry (after the 3 s or 10 s wait), and before the answer is
  posted. A request already on its way when an administrator saves a change may
  still go out; its answer is then not posted.
- Customers: only the Portal group under *Allowed Groups* and the portal users
  under *Shared With* count as sharing an assistant with customers (the
  18.0.2.2.0 upgrade's tick, the forms' warnings). A portal user who reaches an
  assistant through another group is blocked after that upgrade until the n8n
  connection is ticked *Safe for Customers*.
- A queued reply checks the conditions below again when it runs and once more
  before it posts the answer, so a change made meanwhile (the connection no
  longer ready, or for a customer no longer safe for customers, for example
  because its URL changed; the assistant moved to another connection; the
  person no longer allowed) stops it: no call, or no answer.
- **No call while the AI cannot answer.** When the assistant is archived or its
  connection is not ready (archived, no endpoint URL, LiteLLM without key or
  model), no reply job is created and no backend is called: the conversation
  gets one notice per blocked period (a notification message, never part of the
  history), and the AI answers again once the connection is ready. The same
  holds for a portal customer when the connection is not *Safe for Customers*
  (an n8n connection an administrator has not ticked): Odoo never sends a
  customer's message to such a workflow.

While the backend works the bot shows "typing…".

Where Odoo waits: the call is made from the cron process (scheduled action
*AI Assistants: Run AI Replies*), never from the web worker that received the
user's message, so a web worker restart does not cut a long answer and the
backend is called once per reply. Odoo must give that cron enough time:
`limit_time_real_cron` (or `limit_time_real` when it is `-1`) at least the
longest *Timeout* + 60 s, plus 70 s with prefork `workers`. When it does not
(or no cron runs), Odoo falls back to a thread in the web worker and says so on
the AI assistant form; a reply cut by a worker restart is then sent again (a
backend that runs tools may see the same request twice). Each conversation is
processed by one caller at a time, up to `woow_ai_contact.max_concurrency`
(default 4) conversations in parallel.

### Cloudflare and other proxies (about 100 s)

Backends reached through Cloudflare (public hostnames) get HTTP 524 when no
byte is sent for about 100 s, whatever the AI connection's timeout says. Long
answers can take minutes. Therefore:

- LiteLLM: keep *Stream Replies* on. LiteLLM streams the tokens, so the
  connection does not idle.
- `n8n`: a synchronous webhook cannot stream. For long workflows answer
  `{"skip": true}` at once and send the reply later with the push API; or call
  n8n in-cluster (`http://<service>.<namespace>.svc.cluster.local:5678/webhook/…`)
  when a NetworkPolicy allows it.

## `openai` backend (LiteLLM)

Request (`POST {endpoint_url}/chat/completions`):

```http
POST /v1/chat/completions HTTP/1.1
Host: llm.example.com
Authorization: Bearer sk-REPLACE-ME
Content-Type: application/json
Accept: text/event-stream
```

```json
{
  "model": "gpt-example",
  "messages": [
    {"role": "system", "content": "你是 WoowTech 的產品顧問。\n\nYou are chatting in Odoo with this person (information only, no login is delegated):\n- account: portal user (customer)\n- user_id: 7\n- partner_id: 15\n- language: zh_TW\n- timezone: Asia/Taipei\n- name: 王小明\n\nCurrent time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00)."},
    {"role": "user", "content": "[附件] 規格.zip（application/zip，120.4 KB）：https://odoo.example.com/woow_ai/attachment/31/1793433600.9be2…"},
    {"role": "assistant", "content": "收到規格書，請問想了解哪個型號？"},
    {"role": "user", "content": [
      {"type": "text", "text": "這個型號多少錢？"},
      {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo…"}}
    ]},
    {"role": "assistant", "content": "這是 A1，售價 NT$1,520。"},
    {"role": "user", "content": [
      {"type": "text", "text": "比較這兩份\n[附件] 型錄.pdf（application/pdf，88.0 KB）：檔案已附在這則訊息\n[附件] 報價.xlsx（application/vnd.openxmlformats-officedocument.spreadsheetml.sheet，9.8 KB）：檔案已附在這則訊息"},
      {"type": "file", "file": {"filename": "型錄.pdf", "file_data": "data:application/pdf;base64,JVBERi0xLjQK…"}},
      {"type": "file", "file": {"filename": "報價.xlsx", "file_data": "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,UEsDBBQ…"}}
    ]}
  ],
  "user": "woow-ai-0edfec80-42",
  "metadata": {"session_id": "woow-ai-0edfec80-42", "surface_type": "discuss", "odoo_user_id": "7", "odoo_partner_id": "15",
               "odoo_name": "王小明", "odoo_lang": "zh_TW",
               "odoo_tz": "Asia/Taipei", "odoo_is_portal": "true", "odoo_company_id": "1"},
  "stream": true,
  "stream_options": {"include_usage": true}
}
```

- `model` is the LiteLLM model name of the AI connection. LiteLLM picks the
  deployment by it, so a LiteLLM connection without a model is *Blocked*: its
  *Test Connection* fails and its assistants call no backend (one notice).
- The `system` message is always there: the prompt (when not empty), the
  identity block, the current time as exactly one line
  `Current time: YYYY-MM-DD HH:MM (<weekday>), time zone <tz> (UTC±HH:MM).`
  (18.0.2.3.0), then the conversation events block (only when there are
  events). The current time is not in the `metadata`.
- `messages` always **start and end with a `user` turn** (some servers take the
  last item as the new input; Anthropic-style models would continue a trailing
  assistant turn): assistant messages before the first user message (the
  welcome message) are dropped; assistant messages posted after the last user
  message (push, refusal or error messages) are moved just before it, and
  when that would put them first they are quoted in one leading user turn.
- Images (`image/png`, `image/jpeg`, `image/gif`, `image/webp`, type checked
  on the content, at most 5 MB each) are inlined as data URIs only for the
  **3 most recent user messages**, newest first, at most **4 images and about
  7 MB of data URIs per request** (requests stay under 10 MB).
  Documents (PDF, xlsx, xls, docx, csv, txt, md, json) follow the AI
  connection's *Documents Users Send* setting (see "Documents" below). Every
  other file, and every image over these limits, becomes a text line
  `[附件] <name>（<mimetype>，<size>）：<signed url>`.
- `metadata` holds strings only (at most 16 keys, 512 characters each), as the
  OpenAI API requires; it is informational. The surface keys come first
  (`surface_type`, ...), then the identity (`odoo_*`, never `odoo_email`);
  keys over 16 are left out.
- `stream` and `stream_options: {"include_usage": true}` are sent only while
  *Stream Replies* is on. The option asks LiteLLM for the token usage of the
  streamed answer (without it the call log shows 0 tokens); servers that do
  not know it ignore it.
- No `tools` are sent: tools (e.g. an n8n workflow with the Odoo MCP client)
  belong to the backend.

### Documents

Models do not open download links (the acceptance run: a PDF and an xlsx sent
as links were "unreadable"), so for `openai` backends the documents users send
are put into the request **as they are**, depending on the AI connection's
**Documents Users Send** (`document_mode`, *Files* tab). Odoo reads, extracts
or converts nothing (decision 39, 18.0.1.4.0: the Odoo-side text extraction of
18.0.1.2.0 and the `text` mode are removed; the model reads the file).

| `document_mode` | PDF, docx, xlsx, xlsm, xls, csv, tsv, txt, md, json | Use with |
|---|---|---|
| `file` (default) | an OpenAI `file` content part with the document's own type: `{"type": "file", "file": {"filename": "…", "file_data": "data:<mimetype>;base64,…"}}` | LiteLLM. Checked 2026-11-01 against the company LiteLLM (`chatgpt-pool/gpt-6-sol`): PDF, xlsx and docx file parts were read correctly (a code in a PDF, a cell value, docx text; about 4 s each) |
| `link` | the signed link line only | a model that refuses file parts (HTTP 400): it gets the `[附件]` line (name, type, size, signed link) and cannot open the link |

Images are inlined as `image_url` in both modes.
Upgrading to 18.0.1.4.0 turns `text` into `link`; contacts without a model
upgraded from before 18.0.1.2.0 get `link`, the others `file`.

What the model sees, in the user turn of the message that carried the file:

- `file`: the line `[附件] <name>（<mimetype>，<size>）：檔案已附在這則訊息`
  in the text part and the `file` part after the text (and images).
- `link`, or a document that cannot be sent as a file: the usual signed link
  line `[附件] <name>（<mimetype>，<size>）：<signed url>`; in mode `file` it
  is followed by `[附件說明] <name>：<reason>`: file over 4 MB, the request's
  data budget used up, more than 5 documents, a document of an older message.

Limits (constants in `models/ai_contact_backend.py`):

| Limit | Value |
|---|---|
| messages whose documents are sent | the 5 most recent **user** messages, newest first (documents of AI / bot messages are never read) |
| documents per request | 5 |
| size of one document | ≤ 4 MB |
| data budget | about 7 MB of data URIs per request, shared with the inlined images (images first); a document that does not fit is a link with a note |

The type is detected from the content (PDF, Office zip, OLE, text); the file
name only tells look-alikes apart (an xlsx or docx from a plain zip, csv / md
/ json from plain text) and gives the precise text type (`text/csv`, …).
Active types (HTML, SVG, XML, JavaScript) are never sent as files and stay
links, whatever the name. Images over the image limits, video, zip, pptx and
other files stay links. Requests stay under 10 MB.

`n8n` backends are unchanged: every attachment is an `ATT` object with a
signed link (the workflow downloads it and may read it with its own nodes).

### When the model cannot read a file

A model, or the route LiteLLM picks, may refuse a file type, and the files of
the last messages are sent again with every turn (images of the last 3 user
messages, documents of the last 5): without a fallback, one such file made
every turn fail until it left the window (the person got the error message
turn after turn). Since 18.0.2.3.0 (contract v1.3):

- When a request that carries file parts (inline images, or documents in mode
  `file`) gets **HTTP 400, 413, 415, 422 or 500** (after the retries of 429 and
  503, unchanged), the same turn is sent again **at once**: first without the
  file parts of the earlier messages; then, when that answer is again one of
  these statuses and file parts are left (those of the message being
  answered), without any file part. When only the message being answered has
  files, the second request is the one without any.
- A file left out becomes its usual line, followed by the note:

```text
[附件] 型錄.pdf（application/pdf，88.0 KB）：https://odoo.example.com/woow_ai/attachment/12/1793433600.4f1c…
[附件說明] 型錄.pdf：模型無法讀取這個檔案，只附下載連結。
```

- These requests are not retries: there is no wait, *Retries* does not count
  them, and the answer's *Timeout* bounds them all: a fallback request is not
  started with less than one second left, and it waits at most the time left
  (to connect too). Each one is built again, its current time too, with the
  same choice of files minus the ones it leaves out.
- Before each fallback request, as before a retry (429, 503, a connection
  that could not be opened), the job's checks run again on fresh data: the
  assistant is active and still answers the chat, the AI may still answer
  the message (the connection ready and, for a portal customer, safe for
  customers), the person may still use the assistant, the AI is not paused,
  and no newer message waits. When one fails, when less than a second is
  left, or when the request cannot be built, no fallback request is sent, it
  leaves no call log, the refusal stands, and the job ends as its checks
  decide (skipped, with the blocked notice where it applies; or failed with
  the refusal's error). A retry that is not sent ends its request as before
  (`error`, "not sent again").
- Each request sent writes its own call log row (the refused ones
  `http_error` with their HTTP code). The answer is the first one that
  succeeds; when none does, the turn fails as before (the error message, the
  reply job `failed`).
- **The conversation remembers.** The files left out of the request that
  succeeded are never sent as file parts again in that conversation: where
  such a file would be a file part (an image of the last 3 user messages
  within the image limits; a document of the last 5 within the size limit,
  in mode `file`), later requests carry its line and the same note instead,
  so a later turn does not fail first; elsewhere it is shown as usual (its
  link line, with the usual note of an older or too large document). They
  take no place in the counts and the data budget of the files that are
  sent. The list is kept on the conversation's reply jobs (*Files Sent as
  Links Only*, attachment ids, on the reply job form, a column and a filter of
  the reply job list); each job that runs carries the whole list, the daily
  cleanup of jobs older than 30 days keeps the newest job that carries one,
  and a reply job that is run again reads it too; it is saved with the call
  logs right after the requests, before the reply's files are downloaded. When no request succeeds, nothing is remembered (a server
  error must not mark the files of a conversation unreadable). The list lasts
  as long as the conversation: changing the connection or the model does not
  clear it. An administrator clears it with **Forget Files Sent as Links** on
  a reply job of that conversation (the whole conversation's list).
- A request without file parts, any other status (401, 404, 502, 504, an
  exhausted 429 or 503, a timeout...) and `n8n` are handled exactly as before.

### Response

Streamed (`Content-Type: text/event-stream`, the default):

```text
: keepalive

event: progress
data: {"status": "running"}

data: {"choices": [{"delta": {"reasoning_content": "…"}}]}

data: {"choices": [{"delta": {"content": "這款目前"}}]}

data: {"choices": [{"delta": {"content": "售價如下…"}, "finish_reason": "stop"}]}

data: {"choices": [], "usage": {"prompt_tokens": 812, "completion_tokens": 64, "total_tokens": 876}}

data: [DONE]
```

- Lines starting with `:` and events other than the default `message` event
  are ignored; `delta.content` pieces are joined; `reasoning_content` is
  ignored; `[DONE]` ends the answer. A stream that ends without `[DONE]` and
  without a `finish_reason` is an invalid response.
- A chunk carrying `error` is an invalid response.
- Speaker labels at the start of the answer are removed from the whole
  streamed text once it has ended, never from each delta (see *Labels in
  answers* under *Reply rendering*), and so are template lines at its end
  (*Template lines at the end of answers*).

Not streamed (or a backend that ignores `stream` and answers JSON): a normal
chat completion; the reply text is `choices[0].message.content` (a string, or a
list of `{"type": "text"}` parts), its speaker labels at the start and its template lines at the end removed.

```json
{"choices": [{"message": {"role": "assistant",
  "content": "這款目前售價如下：\n\n| 型號 | 價格 |\n|---|---:|\n| A1 | NT$1,200 |\n\n![規格圖](https://files.example.com/a1.png)"}}],
 "usage": {"prompt_tokens": 812, "completion_tokens": 64, "total_tokens": 876}}
```

The `[[handoff]]` marker of Live Chat AI gets no special treatment here:
direct chats get no handoff line in the prompt, and a reply is posted as
written (a `[[handoff]]` in it stays in the text).

`usage` (when given) is stored in the call log (`prompt_tokens`,
`completion_tokens`, `total_tokens`; `input_tokens` / `output_tokens` are
accepted too, the total is their sum when missing; 0 when not given). In a
stream it is read from whichever chunk carries it — usually a last chunk with
empty `choices` (LiteLLM), or the finish chunk; a later chunk with zero
counts does not erase real ones.

## `n8n` backend

Request (`POST {endpoint_url}`), JSON body (UTF-8, compact). The two
`X-Woow-*` headers are sent **only when a signing secret is set**; without one
the request carries `Content-Type` only:

```http
POST /webhook/ai-contact HTTP/1.1
Host: n8n.example.com
Content-Type: application/json
X-Woow-Timestamp: 1793430000
X-Woow-Signature: sha256=5d2b…
```

There is **no `Authorization` header**: the signing secret is never sent. (n8n
keeps the headers and body of every execution; a bearer secret would be
readable by everyone who can open the workflow's executions.)

```json
{
  "event": "message",
  "session_id": "woow-ai-0edfec80-42",
  "assistant": {"id": 3, "name": "產品顧問"},
  "contact": {"id": 3, "name": "產品顧問"},
  "user": {"user_id": 7, "partner_id": 15, "name": "王小明", "email": "user@example.com",
           "lang": "zh_TW", "tz": "Asia/Taipei", "is_portal": true, "company_id": 1},
  "channel": {"id": 42, "type": "chat"},
  "surface": {"type": "discuss"},
  "system_prompt": "",
  "message": {"id": 991, "text": "幫我看這份報價單",
              "attachments": [{"id": 12, "name": "報價.xlsx", "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               "size": 12345, "url": "https://odoo.example.com/woow_ai/attachment/12/1793433600.4f1c…",
                               "expires_at": "2026-10-31T09:00:00Z"}]},
  "history": [
    {"role": "assistant", "text": "您好，我是產品顧問。", "attachments": []},
    {"role": "user", "text": "你好", "attachments": []}
  ],
  "events": [],
  "now": {"utc": "2026-11-28T02:20:05Z", "local": "2026-11-28T10:20:05+08:00", "tz": "Asia/Taipei",
          "weekday": "Saturday"},
  "action": "sendMessage",
  "sessionId": "woow-ai-0edfec80-42",
  "chatInput": "幫我看這份報價單"
}
```

`action`, `sessionId` and `chatInput` are the fields an n8n **Chat Trigger**
reads (always `"sendMessage"`, the same value as `session_id`, and
`message.text`); a Webhook-node workflow can ignore them. (In the JSON the
keys follow `session_id`; their order carries no meaning.)

`now` (18.0.2.3.0, contract v1.3) is the current time (see *Common context*):
put it into the agent's system message, for example
`{{ 'Current time: ' + $json.now.local + ' (' + $json.now.weekday + '), ' + $json.now.tz }}`.

`assistant` is the AI assistant (its id and name), the key of contract v1
that project AI and Live Chat AI send too; `contact` holds the same value and
is kept for existing workflows. `assistant` exists from 18.0.2.2.0 and
`surface` from 18.0.2.0.0 (18.0.1.8.1 sends only `contact`): while a rollback
to an older version is possible, read `assistant` and fall back to `contact`,
and work without `surface`. `message` is the newest user message (the one being
answered); `history` holds the earlier context, unchanged (the welcome message
and pushes included).
Several quick messages in a row get **one** call, with all of them in the
context. `channel` is `{"id": …, "type": "chat"}` for a direct chat; another
module answering other channels may send its own `channel` object.

The *Test Connection* button sends
`{"event": "ping", "assistant": {…}, "contact": {…}, "connection": {"id": …, "name": "…"}, "action": "loadPreviousSession", "sessionId": "woow-ai-ping-<AI assistant id>"}`
from an AI assistant's form, or the same without `assistant` and `contact` and with
`"sessionId": "woow-ai-ping-connection-<connection id>"` from the AI
connection's form (signed when a secret is set); answer any HTTP 200 (for example
`{"skip": true}`) to non-`message` events. A Chat Trigger answers
`loadPreviousSession` itself, without running the agent.

### Verifying the call (recommended; required when a secret is set)

`X-Woow-Signature` is `sha256=` + hex HMAC-SHA256 keyed with the AI connection's
signing secret, over the bytes `"<X-Woow-Timestamp>.<raw request body>"`. The
body Odoo sends is exactly the body it signed: verify the **raw bytes**
(enable *Raw Body* on the n8n Webhook node), never a re-serialised JSON.
Reject a timestamp more than **300 s** away from your clock (replay window) and
compare in constant time. When the check fails answer a non-200 status (401):
Odoo records `http_error` and posts the AI assistant's error message.

n8n Code node (needs `NODE_FUNCTION_ALLOW_BUILTIN=crypto`; keep the secret in
an environment variable, never in the workflow):

```js
const crypto = require('crypto');
const SECRET = $env.WOOW_AI_SIGNING_SECRET;
const item = $input.first();
const raw = (await this.helpers.getBinaryDataBuffer(0, 'data')).toString('utf8');
const h = Object.fromEntries(Object.entries(item.json.headers || {}).map(([k, v]) => [k.toLowerCase(), v]));
const ts = String(h['x-woow-timestamp'] || '');
if (!/^\d+$/.test(ts) || Math.abs(Date.now() / 1000 - Number(ts)) > 300) throw new Error('stale');
const expected = 'sha256=' + crypto.createHmac('sha256', SECRET).update(ts + '.' + raw).digest('hex');
const a = Buffer.from(expected), b = Buffer.from(String(h['x-woow-signature'] || ''));
if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) throw new Error('bad signature');
return [{ json: JSON.parse(raw) }];
```

### Response

HTTP 200 with JSON, synchronously (the call waits up to *Timeout*, at most
300 s; see the Cloudflare note above):

```json
{"reply": {"text": "markdown 文字", "attachments": [
  {"name": "報價.pdf", "mimetype": "application/pdf", "data_base64": "JVBERi0xLjQK…"},
  {"name": "圖表.png", "url": "https://files.example.com/chart.png"}
]}}
```

```json
{"replies": [{"text": "第一則"}, {"text": "第二則"}]}
```

```json
{"skip": true}
```

```json
{"output": "markdown 文字"}
```

- `reply` → one message; `replies` → several messages (at most 10); `skip` →
  no message at all; `output` (the default answer of an n8n AI Agent and of a
  Chat Trigger) → one message, text only. Speaker labels at the start of each
  reply text are removed (see *Labels in answers*); a reply left without text
  and without a file is dropped like an empty one. When several are present the first
  of `skip`, `replies`, `reply`, `output` wins (`handoff` cancels `skip`, see
  below).
- For convenience a bare string (`{"reply": "text"}`) and an n8n item list
  (`[{"reply": …}]`, `[{"output": …}]`; the first item is used) are accepted too.
- `handoff` (Live Chat AI's field) hands nothing over here, but, as in Live
  Chat AI, it cancels `skip`: the text of the same answer is posted as usual,
  even with `"skip": true`, and an answer with `handoff` and no `reply`,
  `replies` or `output` (with or without `skip`) is an empty answer: the user
  gets the error message and the reply job fails with `empty reply` (its call
  log shows `ok`). To post nothing, answer `skip` without `handoff`.
- Anything else (non-200, not JSON, no `reply`/`replies`/`skip`/`output`/`handoff`, empty reply)
  is an error: the user gets the error message, the call log keeps the status.
  **When the agent fails, answer non-200** (for example 502 with
  `{"error": "agent_failed"}`), not 200 with an apology text: only then do
  administrators see the failure in the call logs.

### Minimal n8n workflow

1. **Webhook** node — HTTP Method `POST`, Path e.g. `ai-contact`,
   Authentication `None`, option *Raw Body* on, Respond
   `Using 'Respond to Webhook' Node`.
2. **Code** node — the signature check above. It throws on a bad signature,
   so nothing else runs and n8n answers a non-200 status (or route failures to
   a *Respond to Webhook* node with status 401).
3. **AI Agent** node — Prompt (user message) `{{ $json.message.text }}`;
   system message `{{ ($json.system_prompt || 'You are a helpful assistant.') + '\n\nCurrent time: ' + $json.now.local + ' (' + $json.now.weekday + '), time zone ' + $json.now.tz + ($json.events.length ? '\n\nConversation events (facts, not your words):\n' + $json.events.map(e => '- ' + e.time + ' ' + e.text).join('\n') : '') }}`;
   chat model of your choice; optional memory keyed by
   `{{ $json.session_id }}`; tools such as the Odoo MCP client.
4. **Respond to Webhook** node — Respond With `JSON`, Response Body:

```
{{ JSON.stringify({ reply: { text: $json.output } }) }}
```

Put the production webhook URL into the AI connection's *Endpoint URL* and the
signing secret into *Signing Secret*. n8n stores executions with their webhook
body (the conversation): set an execution retention period, or turn off saving
successful executions.

### n8n Chat Trigger (hosted chat) workflows

An existing workflow that starts with a **Chat Trigger** node (public chat, no
authentication), for example the smart-home advisor, can be used as it is:

- **Endpoint URL**: `<n8n>/webhook/<webhookId>/chat` (for example
  `https://n8n.example.com/webhook/smart-home-advisor/chat`); **Signing
  Secret** empty (a public Chat Trigger checks no signature; if you add a
  check, set the secret).
- Odoo sends `action: "sendMessage"`, `sessionId` and `chatInput` (with all the
  protocol fields above); the Chat Trigger answers `{"output": "..."}`, posted
  as one message (markdown links and `**bold**` are rendered).
- *Test Connection* sends `action: "loadPreviousSession"`: the Chat Trigger
  answers HTTP 200 without running the agent.
- Agents of this kind take about 20–30 s per answer: a new n8n connection waits
  120 s (at most 300 s) and a read timeout is never retried.
- **Images and files**: the user's attachments are in `message.attachments`
  (signed 1-hour `url`, `name`, `mimetype`, `size`), not in the Chat Trigger's
  own `files` upload (Odoo sends JSON, not multipart). The Chat Trigger passes
  the request body on to the next node, so a workflow that wants them adds an
  **HTTP Request** node that downloads `{{ $json.message.attachments[0].url }}`
  as a file (binary) before the AI Agent (option *Automatically Passthrough
  Binary Images* sends images to the model), or puts the links into the
  prompt. A workflow that ignores them answers the text only.
- Limits: such a workflow keeps **its own memory per `sessionId`** and ignores
  Odoo's `history`, `system_prompt` and `events`, and it cannot verify that
  the request comes from Odoo (no signature). For new workflows prefer a
  **Webhook** node entry with the signature check above.

## Reply rendering

Both backends' text is markdown, rendered to safe HTML by the module (no
external library; everything is escaped first, then sanitized):

- `<think>…</think>` and `<thinking>…</thinking>` blocks (also unclosed, or
  reasoning ending with a lone closing tag) and special tokens such as
  `<|eot_id|>` are removed first, then the speaker labels at the start of the
  text (*Labels in answers* below)
- paragraphs and line breaks, `**bold**`, `*italic*`, `~~strike~~`, `` `code` ``,
  fenced code blocks, headings (`#`…`######` → h3–h5), bullet / numbered lists
  (nested by indentation), `>` quotes, `---` rules
- quotes and lists nested deeper than 8 levels render flat (their text); a
  bold, italic or struck-through span longer than 500 characters, and an
  inline code span longer than 1,000 characters (or with more than 8
  backticks), is left as written; a reply longer than 100,000 characters is
  cut (with a marker). Rendering takes time linear in the reply's length.
- GFM tables → `<table class="table table-sm table-bordered">`
- links: only `http`, `https` and `mailto`; bare URLs are linked. An `http(s)`
  link with a backslash or with userinfo (`https://user@host/…`) stays plain
  text (the browser and the host check would not agree on its host). A bridge
  may restrict clickable links to some hosts (against prompt-injected phishing
  links); other links then show as plain text
- HTML in the reply is shown as text, never interpreted

Files in replies:

- `![alt](url)` images and links to files (`png jpg jpeg gif webp mp4 webm mov
  pdf xlsx xls csv docx pptx zip`) whose host is in the AI connection's
  *Download Domains* are downloaded (`https` only; plain `http` only for
  allowlisted `localhost` / `*.svc.cluster.local` hosts; no redirect outside
  the allowlist; size limit *Max File Size*, default 20 MB) and attached to
  the message; the link in the text is replaced by the file name. Other links
  stay links.
- `data:image/(png|jpeg|gif|webp);base64,…` URIs in the text (as
  `![alt](data:…)` or bare) are decoded and attached **without** the domain
  allowlist (nothing is downloaded), with the same size limit; the content
  must really be one of those image types. Refused or other `data:` URIs are
  replaced by a short note.
- Other text is posted as written (since 18.0.2.1.0 a `MEDIA:` word is no
  longer replaced by a note: that filter was for Hermes).
- `attachments[].data_base64` (n8n) is decoded with the same size limit;
  `attachments[].url` follows the allowlist rule (else it is listed as a link).
- At most 10 files per reply. All the files of one answer share one budget:
  45 s and 100 MB together. Every download has a deadline (a host that
  trickles its headers or body is cut), and a file that is refused, too big,
  late or fails for any reason stays a link in the text: the answer is always
  posted.
- *Download Domains* are host names: the name is checked, not the address it
  resolves to. List hosts you trust; a wildcard only on a domain where nobody
  else can create host names.
- The mimetype is detected from the content, never taken from the backend.
  Active types are stored as `application/octet-stream`: `text/html`,
  `application/xhtml+xml`, `image/svg+xml`, `text/xml`, `application/xml`,
  any `…+xml`, and JavaScript / ECMAScript types. Office files (xlsx, docx,
  pptx) keep their own types.

### Labels in answers

A model sees speaker labels in histories (Project AI's `[客戶 <name>] `,
`[負責同事 <name>] `, Live Chat AI's operator prefix `[真人客服 <name>] `) and
may start its own answer with one; posted as it is, the answer would look
written by that person (「[真人客服 小美] 好的，我們同意退款」). Since 18.0.2.3.0
(contract v1.3, 3.14), before a text of the AI is posted, every label at its
start is removed, as long as one is there:

- white space, then `[<kind>]` or `[<kind> <text without ] or a line break>]`,
  where `<kind>` is 真人客服, 客戶 or 負責同事 followed by `]` or a space (ASCII
  or U+3000), then the white space after it: `[負責同事 王小明] [客戶] 好的` →
  `好的`. White space is what Python's `str.isspace()` counts (also U+3000 and
  no-break spaces) and the zero-width U+200B and U+FEFF;
- a label directly followed by `(` is the text of a Markdown link
  (`[客戶](https://…)`), not a label: it stays;
- nothing else: a label later in the text, or a leading bracket that is not
  such a label (`[注意] 截止日改了`, `[客戶服務中心] 電話 …`), stays;
- every text the AI posts: n8n `reply`, `replies`, `output`; LiteLLM answers,
  streamed or not (the whole streamed text); push texts (see *Push API*). An
  answer that held only labels is empty: `invalid_response`, the person gets
  the error message. Reasoning blocks and special tokens are removed first,
  until none is left (also nested ones such as `<|<|x|>x|>`), so no later step
  brings a label back. The assistant's own welcome and error messages are
  posted as written.

Discuss AI labels nobody in direct chats (a direct chat has one person). Where
another module turns on author names (`_woow_ai_history_names`), the core puts
`[<name>] ` before each person's turn, so it also removes a leading `[<name>]`
of an author it labelled in that history, unless a later line of the answer
also starts with such a label (a list of who does what stays as it is).

### Template lines at the end of answers

A model may end its answer with a line that is only a chat-template word
(`[Response]`, `[/INST]`). Since 18.0.2.4.0 (contract v1.4, 3.14), while the
last line of a text of the AI that is not blank holds only `[<word>]` or
`[/<word>]`, with `<word>` one of `answer`, `assistant`, `context`, `end`,
`eos`, `human`, `input`, `inst`, `instruction`, `output`, `question`, `reply`,
`response`, `system`, `user` in any ASCII case (look-alike letters and
full-width brackets do not count), that line is removed with the white space
before it, before and again after the labels at the start. Nothing else
changes: a template word inside a line, at the start or in the middle, or
another word (`[AI]`, `[[handoff]]`) stays. It applies to n8n `reply`,
`replies`, `output`, LiteLLM answers (streamed: the whole text) and push
texts; an answer of template lines only is empty (`invalid_response`).

## Push API (AI writes first)

```http
POST /woow_ai/v1/push HTTP/1.1
Host: odoo.example.com
Authorization: Bearer wpk_REPLACE-ME
Content-Type: application/json
```

```json
{"to": {"user_id": 7},
 "text": "**提醒**：您的訂單已出貨。",
 "attachments": [{"name": "出貨單.pdf", "data_base64": "JVBERi0xLjQK…"}]}
```

The text is cleaned like an answer (18.0.2.3.0, contract v1.3, 3.14):
reasoning blocks, special tokens and a leading speaker label go (see *Labels
in answers*); a text left without anything else, and no attachment, is
refused like an empty one (400 `empty_message`, with its call log).

`to` is exactly one of `{"user_id": 7}` (recommended: take it from the webhook
payload's `user.user_id`), `{"partner_id": 15}` (the user's partner) or
`{"email": "user@example.com"}` (exact, case-insensitive; must match exactly one user). The push key is
per AI assistant: *Generate Push Key* on the AI assistant form shows it once; only
its SHA-256 is stored. The text follows the reply rendering rules above (files
in it: the assistant's AI connection's *Download Domains*). A push goes to the
user's direct chat with the assistant: an assistant whose direct chats are off
refuses pushes.

| Status | Body | Meaning |
|---|---|---|
| 200 | `{"ok": true, "channel_id": 42, "message_id": 1001}` | posted (the chat is created when needed) |
| 400 | `{"ok": false, "error": "invalid_json"}` | the body is not JSON |
| 400 | `{"ok": false, "error": "invalid_body"}` | not an object, or `to` / `text` / `attachments` of the wrong type |
| 400 | `{"ok": false, "error": "too_large"}` | body over 80 MB |
| 400 | `{"ok": false, "error": "empty_message"}` | no text and no usable attachment |
| 400 | `{"ok": false, "error": "invalid_recipient"}` | `to` is not exactly one valid key |
| 400 | `{"ok": false, "error": "ambiguous_recipient"}` | the email matches several users |
| 401 | `{"ok": false, "error": "invalid_key"}` | missing / wrong key, or the AI assistant is archived |
| 403 | `{"ok": false, "error": "direct_chat_disabled"}` | the AI assistant has *Direct Chats in Discuss* off (it then answers nowhere) |
| 403 | `{"ok": false, "error": "not_allowed"}` | the user is not in the AI assistant's allowed groups nor shared with |
| 403 | `{"ok": false, "error": "not_customer_safe"}` | the user is a portal customer and the assistant's AI connection is not *Safe for Customers* (an n8n workflow an administrator has not ticked) |
| 404 | `{"ok": false, "error": "user_not_found"}` | no active user matches `to` (a partner without user included) |

The route uses `auth='none'`: the database must be resolvable from the host
(single database or `dbfilter`), as on WoowTech PaaS tenants. A push never
triggers an AI reply. There is no rate limit.

```bash
curl -sS https://odoo.example.com/woow_ai/v1/push \
  -H 'Authorization: Bearer wpk_REPLACE-ME' -H 'Content-Type: application/json' \
  -d '{"to": {"user_id": 7}, "text": "您好，這是一則測試推送。"}'
```

## Test Connection (administrators)

The AI connection form and the AI assistant form have a *Test Connection*
button (system administrators only). It never runs the AI:

- LiteLLM: `GET {endpoint_url}/models` with the API key (a chat completion
  would run the model).
- `n8n`: the ping `{"event": "ping", "assistant": {…}, "contact": {…}, "connection": {…}, "action": "loadPreviousSession", "sessionId": "woow-ai-ping-<id>"}`
  POST (`assistant` and `contact` only from an assistant's form; signed only
  when a secret is set); any HTTP 200 is a success.
- Connect timeout 10 s, read timeout 15 s, redirects not followed.

Only the HTTP status and one sentence are shown, never the upstream answer.

## Signed attachment URLs

`GET /woow_ai/attachment/<attachment id>/<token>` where
`token = <expires unix>.<hex HMAC-SHA256(database.secret, "woow_ai|<id>|<checksum>|<expires>")>`.
Valid for one hour, only for attachments of messages in an AI chat, served as a
download (`Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`,
`Cache-Control: private, no-store`). Anything else answers 404.
