# Backend protocol

How `woow_ai_contact` talks to an AI backend, and how a backend talks back
(push API). Everything below uses placeholders: `odoo.example.com`,
`llm.example.com`, `n8n.example.com`, `sk-REPLACE-ME`, `whsec-REPLACE-ME`,
`wpk_REPLACE-ME`.

Each **AI assistant** (the persona users chat with; technical model
`woow.ai.contact`, called "AI contact" before 18.0.2.0.0) uses one **AI
connection** (`woow.ai.connection`, Discuss > Configuration > AI Connections,
system administrators only). The connection says where the brain is and how
it is called; several assistants may share one. Each connection has one
backend:

| `backend_type` | Endpoint URL (AI connection form) | Typical backends |
|---|---|---|
| `openai` | base URL ending in `/v1`; `/chat/completions` is appended | Hermes, LiteLLM, any OpenAI-compatible server |
| `n8n` | full production webhook URL (a Chat Trigger: `<n8n>/webhook/<webhookId>/chat`) | n8n "Webhook" node, or an existing n8n "Chat Trigger" workflow |

The n8n request and answers are the same as `im_livechat_ai` 18.0.1.2.0
(Live Chat), so one n8n workflow works with both modules. Added in
`woow_ai_contact` 18.0.1.5.0 for the Live Chat handoff (owner decision 40,
to be aligned in `im_livechat_ai`): the n8n answer field `handoff` and the
`[[handoff]]` reply marker.

The endpoint must be `https://`. Plain `http://` is accepted only for
`localhost`, `127.0.0.1`, `::1` and in-cluster hosts written in full,
ending in `.svc.cluster.local` (for example
`http://hermes.ai.svc.cluster.local:8642/v1`); a short service name such as
`http://hermes:8642/v1` is refused.

## Keys: three different secrets

| Secret | Direction | Where it is set | How it is used |
|---|---|---|---|
| API key (`openai`) | Odoo → backend | AI connection, *API Key* | `Authorization: Bearer <key>` on every call |
| Signing secret (`n8n`, optional) | Odoo → n8n | AI connection, *Signing Secret* (same field, labelled for n8n) | HMAC key of `X-Woow-Signature`; **never sent**. Empty: requests are not signed (for example a public Chat Trigger) |
| Push key | backend → Odoo | AI assistant, *Generate Push Key* (shown once) | `Authorization: Bearer wpk_…` on `POST /woow_ai/v1/push` |

Use a different random value for the n8n signing secret and the push key.

## Common context

Every call carries:

- **history**: the most recent `max_history` messages of the chat (default 50),
  oldest first. Messages of the AI assistant are `assistant`, everything else is
  `user` (Live Chat: operators are `user` turns starting with
  `[真人客服 <name>] `). Messages without text and without attachments are left out. The text
  of one message is cut at 16,000 characters (`…[truncated]` is appended). In
  channels with several people a surface may add the author's name to every
  turn written by a person (see *Channels with several people*).
- **system prompt**: the AI assistant's prompt, or nothing when it is empty
  (then the backend decides the persona). Bridge modules may supply their own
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

  n8n receives it as `user`. For `openai` backends the model sees a short
  identity block in the system message (name, language, time zone, account
  type, user and partner ids — **not** the email, since prompts may stay in
  the model provider's logs), and the full identity is repeated in
  `metadata` (which LiteLLM and Hermes do not pass to the model). Bridges may
  add fields (Live Chat: `is_guest`, `guest_id`, `visitor_key`).
- **conversation events** (bridges only; the core sends none): facts the model
  must know but did not say itself, for example "handed over to a human, the
  operators were alerted" or "an operator resumed the AI" (Live Chat bridge,
  docs/LIVECHAT.md). Messages that only announce them (notices posted as the
  AI) are left out of the history. `openai`: the last block of the system
  message —

  ```text
  Conversation events recorded by Odoo, oldest first (facts, not messages written by you; times in Asia/Taipei, now 2026-10-31 23:58):
  - 2026-10-31 23:55 訪客要求真人客服（訪客說：「我想找真人客服」）。系統（不是你）已發出轉接通知「已幫您通知客服，請稍候。」，並已通知真人客服人員（客服已收到通知）；AI 暫停回覆 30 分鐘。這是事實：不要否認、更正或為這則通知道歉。
  - 2026-10-31 23:57 客服人員「客服小明」恢復了 AI 回覆：從這之後由你（AI）接手回答訪客；暫停期間沒有人回覆的訪客問題，請直接回答。先前的轉接與通知都是真的。
  ```

  `n8n`: `"events": [{"time": "2026-10-31T15:55:00Z", "kind": "handoff", "text": "…"}]`
  (always present, `[]` when none; put them into the agent's system message).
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
backend (one n8n workflow, one Hermes) can serve several places and route on
it. The object comes from `discuss.channel._woow_ai_surface_info()`: a `type`
plus optional scalar keys. Additive: existing workflows can ignore it.

| Where | `surface` |
|---|---|
| Discuss direct chat (core) | `{"type": "discuss"}` |
| Live Chat (bridge `woow_ai_contact_livechat`) | `{"type": "livechat", "model": "im_livechat.channel", "res_id": 3}` |
| Project task chats (planned, next module) | `{"type": "project_task", "project_id": 7, "task_id": 42, "tab": "internal" \| "customer"}` |

- `n8n`: the top-level `surface` object, as it is.
- `openai`: flat string keys in `metadata`, before the identity keys:
  `"surface_type": "livechat", "surface_model": "im_livechat.channel", "surface_res_id": "3"`
  (booleans become `"true"` / `"false"`; empty values, lists and objects are
  left out; at most 16 metadata keys in all, 512 characters each). LiteLLM
  and Hermes do not pass `metadata` to the model.

### Channels with several people

Direct chats have one person, so nothing below changes them. A surface whose
channels have several people (for example project task chats) uses three
hooks of `discuss.channel`:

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
  prefix when there is none). A bridge's own label (Live Chat operators:
  `[真人客服 <name>] `) is used instead.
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
- `openai` without streaming: the answer must arrive within *Timeout*.
- `n8n`: the answer must arrive within *Timeout*, **at most 90 s** (as
  `im_livechat_ai` 18.0.1.2.0: a public n8n is behind Cloudflare, which cuts
  at about 100 s). Longer workflows answer `{"skip": true}` and push the reply.
- *Retries* (0–2, default 1): only when the connection could not be opened
  (refused, unknown host, connect timeout: the request was not sent) or the
  backend answered **HTTP 429 or 503**, after 3 s and then 10 s, and only while
  the total *Timeout* allows it. A connection reset or closed after the request
  was sent, a read timeout, HTTP 502, 504, 524 or any other answer is **never**
  retried: the backend may already be running tools (a retried Hermes call would
  run them twice).
- Redirects are **not followed**: a 3xx answer is an error (`http_error` in the
  call log, the error message in the chat). Point the endpoint at the final URL.
- The total *Timeout* is enforced even when a proxy sends a non-chunked stream
  with tiny keepalives (the connection is cut at the deadline).
- Any failure posts the AI assistant's error message in the chat and is kept in
  the call log (status, HTTP code, duration; never the upstream body).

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
byte is sent for about 100 s, whatever the AI connection's timeout says. Hermes
tool chains can take minutes. Therefore:

- `openai` backends: keep *Stream Replies* on. Hermes sends a keepalive comment
  every 10 s and LiteLLM streams tokens, so the connection never idles.
- `n8n`: a synchronous webhook cannot stream. For long workflows answer
  `{"skip": true}` at once and send the reply later with the push API; or call
  n8n in-cluster (`http://<service>.<namespace>.svc.cluster.local:5678/webhook/…`)
  when a NetworkPolicy allows it.

### Using Hermes as a backend (checked against a live Hermes, 2026-10-31)

- The Hermes API server listens on port 8642 and wants
  `Authorization: Bearer <API_SERVER_KEY>`; `GET /v1/models` lists one model,
  `hermes-agent`. Streaming, history in the body, `image_url` data URIs and
  markdown tables all worked with this module unchanged.
- A Hermes deployed behind a dashboard login proxy (as on the WoowTech PaaS)
  redirects every path, `/v1` included, to `/login`, even with a valid Bearer
  key. Odoo cannot use the public hostname until the proxy lets `/v1` through
  with Bearer auth; until then reach port 8642 in-cluster (allowed by a
  NetworkPolicy).
- Every request carries Hermes' own system prompt and tool list (about 7,000
  prompt tokens).
- **Tools.** API conversations get the tools loaded in that Hermes (MCP servers
  included, with their write operations). Anyone who can chat with an AI
  assistant using it can ask for them. Point AI connections, above all those of
  assistants open to portal users or Live Chat visitors, at a Hermes (or
  profile) that loads only the read-only tools it needs, never at a staff
  Hermes with write access to company systems. Declare it on the connection
  (*Capabilities*: data tools, memory; Hermes: confirm the locked baseline,
  otherwise the connection is *Blocked*).

## `openai` backend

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
    {"role": "system", "content": "你是 WoowTech 的產品顧問。\n\nYou are chatting in Odoo with this person (information only, no login is delegated):\n- name: 王小明\n- language: zh_TW\n- timezone: Asia/Taipei\n- account: portal user (customer)\n- user_id: 7\n- partner_id: 15"},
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
               "odoo_name": "王小明", "odoo_email": "user@example.com", "odoo_lang": "zh_TW",
               "odoo_tz": "Asia/Taipei", "odoo_is_portal": "true", "odoo_company_id": "1"},
  "stream": true,
  "stream_options": {"include_usage": true}
}
```

- `model` is sent only when the AI connection has one. Hermes ignores it and uses
  its own configured model.
- The `system` message is always there: the prompt (when not empty), the
  identity block, then the conversation events block (only when there are
  events).
- `messages` always **start and end with a `user` turn** (Hermes takes the last
  item as the new input; Anthropic-style models would continue a trailing
  assistant turn): assistant messages before the first user message (the
  welcome message) are dropped; assistant messages posted after the last user
  message (push, refusal or error messages) are moved just before it, and
  when that would put them first they are quoted in one leading user turn.
- Images (`image/png`, `image/jpeg`, `image/gif`, `image/webp`, type checked
  on the content, at most 5 MB each) are inlined as data URIs only for the
  **3 most recent user messages**, newest first, at most **4 images and about
  7 MB of data URIs per request** (Hermes refuses requests over 10 MB).
  Documents (PDF, xlsx, xls, docx, csv, txt, md, json) follow the AI
  connection's *Documents Users Send* setting (see "Documents" below). Every
  other file, and every image over these limits, becomes a text line
  `[附件] <name>（<mimetype>，<size>）：<signed url>`.
- `metadata` holds strings only (at most 16 keys, 512 characters each), as the
  OpenAI API requires; it is informational. The surface keys come first
  (`surface_type`, ...), then the identity (`odoo_*`); keys over 16 are left
  out.
- `stream` and `stream_options: {"include_usage": true}` are sent only while
  *Stream Replies* is on. The option asks LiteLLM / OpenAI for the token usage
  of the streamed answer (without it the call log shows 0 tokens); servers that
  do not know it ignore it (Hermes sends usage in its last chunk anyway).
- No `tools` are sent: tools (e.g. the Odoo MCP server) belong to the backend.

### Documents

Models do not open download links (the acceptance run: a PDF and an xlsx sent
as links were "unreadable"), so for `openai` backends the documents users send
are put into the request **as they are**, depending on the AI connection's
**Documents Users Send** (`document_mode`, *Files* tab). Odoo reads, extracts
or converts nothing (decision 39, 18.0.1.4.0: the Odoo-side text extraction of
18.0.1.2.0 and the `text` mode are removed; the model reads the file).

| `document_mode` | PDF, docx, xlsx, xlsm, xls, csv, tsv, txt, md, json | Use with |
|---|---|---|
| `file` (default) | an OpenAI `file` content part with the document's own type: `{"type": "file", "file": {"filename": "…", "file_data": "data:<mimetype>;base64,…"}}` | LiteLLM, OpenAI. Checked 2026-11-01 against the company LiteLLM (`chatgpt-pool/gpt-6-sol`): PDF, xlsx and docx file parts were read correctly (a code in a PDF, a cell value, docx text; about 4 s each) |
| `link` | the signed link line only | **Hermes**: it answers HTTP 400 `unsupported_content_type` ("Inline image inputs are supported, but uploaded files and document inputs are not supported on this endpoint") to any `file` part; its agent can fetch the signed link with its web tools (`web.base.url` must be the public address of Odoo) |

Images are inlined as `image_url` in both modes (Hermes accepts them).
Upgrading to 18.0.1.4.0 turns `text` into `link`; contacts without a model
(Hermes ones) upgraded from before 18.0.1.2.0 get `link`, the others `file`.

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
other files stay links. Requests stay under Hermes' 10 MB cap.

`n8n` backends are unchanged: every attachment is an `ATT` object with a
signed link (the workflow downloads it and may read it with its own nodes).

### Response

Streamed (`Content-Type: text/event-stream`, the default):

```text
: keepalive

event: hermes.tool.progress
data: {"tool": "odoo.search_read", "status": "running"}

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

Not streamed (or a backend that ignores `stream` and answers JSON): a normal
chat completion; the reply text is `choices[0].message.content` (a string, or a
list of `{"type": "text"}` parts).

```json
{"choices": [{"message": {"role": "assistant",
  "content": "這款目前售價如下：\n\n| 型號 | 價格 |\n|---|---:|\n| A1 | NT$1,200 |\n\n![規格圖](https://files.example.com/a1.png)"}}],
 "usage": {"prompt_tokens": 812, "completion_tokens": 64, "total_tokens": 876}}
```

#### Live Chat: handing the visitor to a human (`[[handoff]]`)

In **Live Chat** conversations (bridge module, owner decision 40) the backend
decides when the visitor wants a person. The model ends its reply with the
marker `[[handoff]]` (on its own line or at the end; case insensitive, spaces
inside, backticks or markdown escapes `\[\[handoff\]\]` are accepted too):

```text
好的，我幫您轉接真人客服，請稍候。
[[handoff]]
```

Odoo removes the marker (the visitor never sees it), posts the rest of the
reply and runs the handoff: the AI pauses for the channel's pause minutes, the
operators get the OdooBot message and the sticky notification, and a
`handoff` conversation event is recorded (sent to the model afterwards as a
fact). A reply that is only the marker posts the channel's *AI Handoff
Message* (default 「已幫您通知客服，請稍候。」).

So the model knows about the marker, the openai request of a Live Chat channel
**that has operators** gets one system line at the end of the system message:

```text
訪客要求真人客服、想跟真人說話時，在回覆最後單獨一行寫 [[handoff]]，系統就會轉接真人客服（不要說無法轉接；只問電話或聯絡方式不算）。When the visitor asks for a human, end your reply with a line [[handoff]] and Odoo hands the conversation to a human operator.
```

This line is the **only** prompt text Odoo adds for the handoff; everything
else (when to offer a person, what to say) belongs to the backend's own
prompt. Direct chats (Discuss DMs) get no such line and their replies are
posted untouched (a `[[handoff]]` there stays in the text). The channel's
*AI Handoff Phrases* are an optional pre-filter (empty by default): a visitor
message containing one of them is handed over at once, without calling the
backend.

`usage` (when given) is stored in the call log (`prompt_tokens`,
`completion_tokens`, `total_tokens`; `input_tokens` / `output_tokens` are
accepted too, the total is their sum when missing; 0 when not given). In a
stream it is read from whichever chunk carries it — usually a last chunk with
empty `choices` (LiteLLM, OpenAI) or the finish chunk (Hermes); a later chunk
with zero counts does not erase real ones.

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
  "action": "sendMessage",
  "sessionId": "woow-ai-0edfec80-42",
  "chatInput": "幫我看這份報價單"
}
```

`action`, `sessionId` and `chatInput` are the fields an n8n **Chat Trigger**
reads (always `"sendMessage"`, the same value as `session_id`, and
`message.text`); a Webhook-node workflow can ignore them. (In the JSON the
keys follow `session_id`; their order carries no meaning.)

`contact` is the AI assistant (its id and name; the name "contact" is kept for
existing workflows). `message` is the newest user message (the one being
answered); `history` holds the earlier context, unchanged (the welcome message
and pushes included).
Several quick messages in a row get **one** call, with all of them in the
context. Live Chat channels (bridge module) send `"type": "livechat"` and a
`livechat` object in `channel` (fields and the visitor identity rows: see
docs/LIVECHAT.md), including `"handoff_available": true` when the channel has
operators to hand the visitor to (see *Live Chat handoff* below). Live Chat visitors are often anonymous: when
`channel.type` is `livechat` or `user.is_guest` is true, give the model public
data tools only.

The *Test Connection* button sends
`{"event": "ping", "contact": {…}, "connection": {"id": …, "name": "…"}, "action": "loadPreviousSession", "sessionId": "woow-ai-ping-<AI assistant id>"}`
from an AI assistant's form, or the same without `contact` and with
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
90 s; see the Cloudflare note above):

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
  Chat Trigger) → one message, text only. When several are present the first
  of `skip`, `replies`, `reply`, `output` wins.
- For convenience a bare string (`{"reply": "text"}`) and an n8n item list
  (`[{"reply": …}]`, `[{"output": …}]`; the first item is used) are accepted too.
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
   system message `{{ ($json.system_prompt || 'You are a helpful assistant.') + ($json.events.length ? '\n\nConversation events (facts, not your words):\n' + $json.events.map(e => '- ' + e.time + ' ' + e.text).join('\n') : '') }}`;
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

### Live Chat handoff (`handoff`)

In Live Chat conversations the workflow decides when the visitor goes to a
human (owner decision 40; Odoo only checks optional admin phrases before
calling it). When `channel.livechat.handoff_available` is true, answer:

```json
{"output": "好的，我幫您轉接真人客服，請稍候。", "handoff": true, "handoff_reason": "訪客要求專人"}
```

- `handoff` must be the JSON boolean `true` (top level, or in the first item
  of an n8n item list `[{…}]`); `handoff_reason` (optional string, at most 300
  characters kept) is shown to the operators and stored on the event.
- The reply text in the same answer (`reply`, `replies` or `output`) is posted
  first; then Odoo pauses the AI, alerts the operators and records a
  `handoff` event. `{"handoff": true}` alone (no text) posts the channel's
  *AI Handoff Message*. With `handoff`, `skip` is ignored.
- A Chat Trigger workflow can only return `output`: end it with the marker
  line `[[handoff]]` instead (same rule as the openai backends, see
  *Live Chat: handing the visitor to a human*); the marker is removed.
- In direct chats (not Live Chat) `handoff` is ignored and the text is posted
  as usual; `{"handoff": true}` without text is an empty reply there.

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
- Agents of this kind take about 20–30 s per answer: the n8n timeout is 90 s
  and a read timeout is never retried.
- **Images and files**: the user's attachments are in `message.attachments`
  (signed 1-hour `url`, `name`, `mimetype`, `size`), not in the Chat Trigger's
  own `files` upload (Odoo sends JSON, not multipart). The Chat Trigger passes
  the request body on to the next node, so a workflow that wants them adds an
  **HTTP Request** node that downloads `{{ $json.message.attachments[0].url }}`
  as a file (binary) before the AI Agent (option *Automatically Passthrough
  Binary Images* sends images to the model), or puts the links into the
  prompt. A workflow that ignores them answers the text only.
- Limits: such a workflow keeps **its own memory per `sessionId`** and ignores
  Odoo's `history`, `system_prompt` and `events`, so it does not see what a
  human operator wrote during a Live Chat handoff, and it cannot verify that
  the request comes from Odoo (no signature). For new workflows prefer a
  **Webhook** node entry with the signature check above.

## Reply rendering

Both backends' text is markdown, rendered to safe HTML by the module (no
external library; everything is escaped first, then sanitized):

- `<think>…</think>` and `<thinking>…</thinking>` blocks (also unclosed, or
  reasoning ending with a lone closing tag) and special tokens such as
  `<|eot_id|>` are removed first
- paragraphs and line breaks, `**bold**`, `*italic*`, `~~strike~~`, `` `code` ``,
  fenced code blocks, headings (`#`…`######` → h3–h5), bullet / numbered lists
  (nested by indentation), `>` quotes, `---` rules
- GFM tables → `<table class="table table-sm table-bordered">`
- links: only `http`, `https` and `mailto`; bare URLs are linked. A bridge may
  restrict clickable links to some hosts (Live Chat: the website's own
  domains, against prompt-injected phishing links); other links then show as
  plain text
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
  `![alt](data:…)` or bare, as Hermes produces for images it generated) are
  decoded and attached **without** the domain allowlist (nothing is
  downloaded), with the same size limit; the content must really be one of
  those image types. Refused or other `data:` URIs are replaced by a short note.
- `MEDIA:<path>` left in the text (a file Hermes could not send) is replaced
  by a note "the AI produced a file that could not be delivered"; the call log
  records it in *Error*.
- `attachments[].data_base64` (n8n) is decoded with the same size limit;
  `attachments[].url` follows the allowlist rule (else it is listed as a link).
- At most 10 files per reply.
- The mimetype is detected from the content, never taken from the backend.
  Active types are stored as `application/octet-stream`: `text/html`,
  `application/xhtml+xml`, `image/svg+xml`, `text/xml`, `application/xml`,
  any `…+xml`, and JavaScript / ECMAScript types. Office files (xlsx, docx,
  pptx) keep their own types.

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
| 403 | `{"ok": false, "error": "direct_chat_disabled"}` | the AI assistant has no direct chats in Discuss (e.g. used by project chats only) |
| 403 | `{"ok": false, "error": "not_allowed"}` | the user is not in the AI assistant's allowed groups nor shared with |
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

- `openai`: `GET {endpoint_url}/models` with the API key (a chat completion
  would start a Hermes agent and its tools).
- `n8n`: the ping `{"event": "ping", "contact": {…}, "connection": {…}, "action": "loadPreviousSession", "sessionId": "woow-ai-ping-<id>"}`
  POST (`contact` only from an assistant's form; signed only when a secret is
  set); any HTTP 200 is a success.

Only the HTTP status and one sentence are shown, never the upstream answer.

## Signed attachment URLs

`GET /woow_ai/attachment/<attachment id>/<token>` where
`token = <expires unix>.<hex HMAC-SHA256(database.secret, "woow_ai|<id>|<checksum>|<expires>")>`.
Valid for one hour, only for attachments of messages in an AI chat, served as a
download (`Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`,
`Cache-Control: private, no-store`). Anything else answers 404.
