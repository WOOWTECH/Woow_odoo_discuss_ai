# Woow Odoo Discuss AI

Odoo 18 的 **discuss AI** 模組：讓內部用戶與 portal 用戶在 Discuss 裡和「AI 助理」一對一私訊（18.0.2.0.0 以前叫「AI 聯絡人」；技術名稱 `woow_ai_contact`／`woow.ai.contact` 與網址都沒變）。分兩層：

- **AI 連線**：大腦在哪裡。**LiteLLM**（以 OpenAI chat completions API 呼叫）或 **n8n** webhook，加上金鑰與呼叫設定。只有系統管理員看得到、改得了。
- **AI 助理**：使用者對話的對象。名字、頭像、機器人聯絡人、系統提示詞、歡迎訊息與錯誤訊息、誰可以用；選一條 AI 連線（多個助理可以共用一條）。

[English](README.md)

## 三個獨立的 AI 產品

2026-11-24 起，discuss AI、專案 AI、Live Chat AI 是三個獨立產品：各有自己的執行核心，各自下載、各自部署，不共用程式也不共用資料。

| 產品 | 模組 | repo |
|---|---|---|
| Discuss AI（本 repo） | `woow_ai_contact`、`woow_ai_contact_portal_discuss` | Gitea `woow-paas/Woow_odoo_discuss_ai`（GitHub 鏡像 `WOOWTECH/Woow_odoo_discuss_ai`） |
| 專案 AI | `woow_ai_task` | Gitea `woow-paas/Woow_odoo_project_ai` |
| Live Chat AI | `im_livechat_ai` | GitHub `WOOWTECH/Woow_odoo_ai_livechat` |

把 Live Chat 接到本核心的橋接模組 `woow_ai_contact_livechat` 已在 18.0.2.1.0 移除；沒有任何站台安裝過。

| 模組 | 狀態 | 內容 |
|---|---|---|
| `woow_ai_contact` | 可用 | AI 助理與 AI 連線（n8n、LiteLLM）、回覆佇列、雙向檔案、推送 API、像 OdooBot 一樣自動出現在聊天清單、portal `/my/ai`、每月用量 |
| `woow_ai_contact_portal_discuss` | 可用（有 [woow_odoo_portal_discuss](https://github.com/WOOWTECH/woow_odoo_portal_discuss) 時自動安裝） | portal 單一入口：AI 助理變成 `/my/discussions` 的「AI 助理」分頁，`/my/ai` 轉到那裡 |

## 對齊（合約 v1.4）

三個產品靠同一份書面合約 [docs/CONTRACT.md](docs/CONTRACT.md) 維持一致的設定方式與運作方式：連線與助理的欄位、角色與選單、一則訊息怎麼處理、n8n 與 LiteLLM 的請求格式、使用者看到什麼、紀錄與用量、`neutralize.sql`、繁中用詞、升級規則。**這一版（18.0.2.4.0）實作合約 v1.4。**

合約套件一字不差地放在 `woow_ai_contact/tests/contract/`（測試資料、共用檢查、`SHA256SUMS` 與 `READY`；用 `cd woow_ai_contact/tests/contract && sha256sum -c SHA256SUMS` 核對）。`tests/test_contract.py` 用本模組自己的程式跑合約的 15 項檢查（測試標籤 `woow_ai_contract`；請用預設或 info 的 log 等級執行）。不要在這裡改合約套件：合約要改就出新的合約版本。

## 安裝

1. 把這個 repo（或 `woow_ai_contact` 資料夾）放進 addons path。
2. 安裝「AI Assistants for Discuss」（`woow_ai_contact`），只相依 `mail`、`portal`；內含繁體中文翻譯。

## 設定

討論 → 配置（限系統管理員）：「AI 連線」「AI 助理」「回覆工作」「呼叫紀錄」「AI 用量」。

### AI 連線（大腦在哪裡）

- **後端**：「LiteLLM（OpenAI 相容）」或「n8n webhook」（資料庫裡存成 `openai`／`n8n`）。
- **後端網址**：LiteLLM 填以 `/v1` 結尾的基本網址；n8n 填完整的正式 webhook 網址（Chat Trigger 是 `…/webhook/<id>/chat`）。必須是 https（`localhost`、`*.svc.cluster.local` 可用 http）。
- **API 金鑰／簽章金鑰**：只寫不讀，存檔後不再顯示。LiteLLM（必填）：virtual key，以 Bearer 送出；n8n（選填）：HMAC 簽章金鑰（不會送出），留空＝請求不簽章，例如公開的 n8n Chat Trigger。換主機或換後端類型時自動清除。
- **模型**（LiteLLM，必填：LiteLLM 依模型名稱選部署；沒填時連線「未就緒」、「測試連線」不會通過）、**逾時**（整個回覆，重試也算在內；預設 300 秒，新的 n8n 連線 120 秒，n8n 最多 300 秒）。
- **串流回覆**（LiteLLM，預設開）：SSE 串流，連續 30 秒沒有資料才算失敗，避免 Cloudflare 約 100 秒的中斷。
- **重試次數**（0–2，預設 1）：只對連線失敗、HTTP 429、503；讀取逾時與 502／504／524 不重送（後端可能已在執行工具）。
- **使用者傳送的文件**（LiteLLM，「檔案」分頁）：`把檔案送給模型`（預設：PDF、Word、Excel、csv 等原檔以 file 送出，Odoo 不轉換）｜`只給下載連結`（給不收檔案內容、回 HTTP 400 的模型；模型只收到一行檔名、類型、大小與連結的文字，打不開連結）。圖片兩種都內嵌。上限見 [docs/PROTOCOL.md](docs/PROTOCOL.md#documents)。
- **下載網域白名單**（每行一個，可用 `*.example.com`）與**檔案大小上限**（預設 20 MB）：AI 回覆裡的檔案只從這些主機下載成附件。
- **可給客戶使用**：LiteLLM 一律可以（Odoo 只送對話內容，從不送工具）。n8n：確認流程不查公司資料、不呼叫工具、不跨對話保留記憶後，由系統管理員勾選；改了網址或後端類型會自動取消。**portal 客戶只能透過可給客戶使用的連線得到回覆與推送**；內部同事可以用任何「可以使用」的連線。還沒勾選時，連線表單會列出已分享給 portal 客戶的助理，助理表單也會警告。
- **上線檢查**：「可以使用」或「未就緒」，並列出原因：已封存、沒有網址、沒有金鑰或沒有模型（LiteLLM）。表單上顯示、可以搜尋。連線「未就緒」時，它的助理不建立回覆工作、不呼叫後端，只通知對方一次。
- **測試連線**按鈕（連線與助理表單都有）：LiteLLM 送 `GET /models`；n8n 送 `{"event": "ping", ..., "action": "loadPreviousSession", "sessionId": "woow-ai-ping-<id>"}`（有密鑰才簽章），Chat Trigger 不會因此執行 agent。只顯示 HTTP 狀態，不會真的跑 AI。
- **除錯**：「記錄請求內容」平常請關閉。

### AI 助理（對話的對象）

- **名字、頭像、說明**：使用者看到的；機器人聯絡人跟著同步。
- **機器人聯絡人智慧按鈕**：系統管理員在 AI 機器人的聯絡人表單按「AI 助理」，可直接開啟對應的 AI 助理設定；一般聯絡人不顯示此按鈕。
- **AI 連線**：必填；多個助理可以共用一條。
- **系統提示詞**（選填，留空交給後端）、**歷史訊息數**（預設 50）。
- **歡迎訊息**／**錯誤訊息**（後端失敗、或回覆等超過 30 分鐘時送出）。
- **可以在 Discuss 私訊**（預設開）：關閉時不建立任何私訊、「開始對話」與 portal 都不提供、不接受推送，機器人聯絡人保持封存。本產品沒有任何模組會用這種助理回覆，所以它哪裡都不會回覆。
- **可使用的群組**：預設只有內部用戶；留空（且沒有分享給任何人）＝不能私訊，機器人聯絡人保持封存，不會自動建私訊、也搜尋不到。加入 Portal 群組＝所有 portal 用戶都能用，表單會顯示警告。
- **分享給**（存取分頁）：逐一挑選可以使用的使用者，通常是 portal 客戶。加入後對方立刻有這個私訊（附歡迎訊息、算未讀），在後台討論或 portal 討論區直接看得到；移除後（且不在允許的群組裡）私訊從對方清單移除（保留紀錄），對方再傳訊息 AI 只回「您沒有使用這個 AI 助理的權限」、不呼叫後端，portal 也不再列出。封存 AI 助理不算取消分享（對話保留、回封存通知）。
- **推送 API**：按「產生推送金鑰」，金鑰只顯示一次（只存雜湊）。

### 升級到 18.0.2.4.0（合約 v1.4）

從 18.0.2.3.0 升級：用新程式跑一次 `-u woow_ai_contact`。沒有新欄位、沒有 migration、不改資料。改了什麼：模型有時會在回答最後多寫一行只有聊天範本用字的內容，例如 `[Response]`（2026-11-28 在免費模型上看到，原樣貼出）。回答最後一個非空白的行如果只有 `[<字>]` 或 `[/<字>]`，`<字>` 是 `answer`、`assistant`、`context`、`end`、`eos`、`human`、`input`、`inst`、`instruction`、`output`、`question`、`reply`、`response`、`system`、`user` 之一（英文字母大小寫不拘），這一行連同前面的空白就拿掉（開頭的標籤拿掉之前與之後各做一次）。行裡面的、開頭的、中間的，或別的字（`[AI]`、`[注意]`）都留著。n8n 的回覆、LiteLLM 的回答（串流的在整段收完後）與推送的文字都套用。只剩範本行的回答是空的（使用者收到錯誤訊息；推送回 400 `empty_message`）。

### 升級到 18.0.2.3.0（合約 v1.3）

從 18.0.2.2.0 升級：用新映像跑一次 `-u woow_ai_contact`，本 repo 的兩個模組要來自同一個 commit。不搬任何資料：升級只在回覆工作上多一個欄位（「只給下載連結的檔案」，模型無法讀取的檔案，見下面），一開始是空的。

**升級前先看：哪些助理會停止回覆。** 現在會回覆的都不會停：上線檢查、模型與可給客戶使用的規則都沒有改。只有一種情況：回答（或推送的文字）只有一個照抄的發言者標籤（例如只有 `[負責同事 王小明]`、沒有內容），現在算空的，使用者會收到錯誤訊息（推送回 400 `empty_message`），跟其他空的回答一樣。想知道目前時間會用哪個時區，跑這個唯讀查詢（有裝資源模組時，例如裝了專案；沒有就跑第二個）：

```sql
SELECT c.id, c.name, rc.tz AS schedule_tz, p.tz AS partner_tz
  FROM res_company c LEFT JOIN resource_calendar rc ON rc.id = c.resource_calendar_id
  JOIN res_partner p ON p.id = c.partner_id;
SELECT c.id, c.name, p.tz AS partner_tz FROM res_company c JOIN res_partner p ON p.id = c.partner_id;  -- 沒有資源模組
```

看主要公司（回覆時用的公司）那一列：先用 `schedule_tz`，沒有就用 `partner_tz`，再沒有就用每個人自己的時區，最後是 UTC。

改了什麼：

- **目前時間**（合約 v1.3：沒有它時，模型會猜日期，可能在星期六跟客戶說今天是星期三）：每次請求都帶目前時間。LiteLLM：system 訊息裡的一行，放在身分區塊之後、對話事件之前，`Current time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00).`；n8n：`"now": {"utc", "local", "tz", "weekday"}`。時區依序取第一個有設定的：公司的、對話的人自己的（偏好設定）、UTC。公司是主要公司（回覆時用的公司：回覆以超級使用者身分執行）。公司的時區是它工作時間表的「時區」（它的「預設工作時間」；有裝資源模組時才有，例如裝了專案：有裝員工模組時在 設定 → 員工 →「公司的上班時間」；開發者模式在 設定 → 技術 → 資源 →「工作時間表」），沒有就用公司本身那個聯絡人的 `tz`（沒有表單顯示：用匯入更新那個聯絡人的 `tz` 欄，或在 Odoo shell 執行 `env.company.partner_id.tz = 'Asia/Taipei'`）。不是有效時區名稱的當作沒有設定。外掛模組的對話事件區塊也用同一個時區。
- **回答與推送文字裡的標籤**：開頭的 `[真人客服 …]`、`[客戶 …]`、`[負責同事 …]`（或只有種類）標籤，是模型從對話紀錄照抄的，AI 貼出的每一段文字（n8n 回覆、LiteLLM 回答（串流或不串流）、推送的文字）都會連同前後的空白一起拿掉（空白指 Python `str.isspace()` 認得的字元，所以也包括全形空白與不換行空白，以及零寬度的 U+200B、U+FEFF）。標籤後面緊接 `(` 時是 Markdown 連結的文字（`[客戶](https://…)`），會保留；內文後面的方括號、或開頭不是這種標籤的方括號（`[注意] …`、`[客戶服務中心] …`）也保留。討論 AI 的私訊不加標籤；其他模組打開「歷史帶發言者名字」（`_woow_ai_history_names`）時，開頭的 `[<名字>]` 若是對話中被標上的人也會拿掉，但後面還有一行也以這種標籤開頭時（一份誰做什麼的清單）就保留。助理自己的歡迎訊息與錯誤訊息照原樣貼出。
- **模型無法讀取的檔案**（模型或 LiteLLM 選的路由拒絕一份 PDF 時，以前那段對話之後每一輪都會失敗，因為最近幾則訊息的檔案每一輪都會再送）：見「使用」。這幾次不算重試（不等待、不算在「重試次數」裡），全部受這次回答的逾時限制，剩不到一秒就不再送。每次再送之前（和重試之前一樣）都重新檢查工作的條件（連線可以使用、對客戶時可給客戶使用；這個人還能用這個助理；助理還在回答這段對話、沒有暫停；沒有更新的訊息在等）：有一項不符合、或請求組不出來，就不再送（也不寫呼叫紀錄），保留被拒絕的結果，工作照那些檢查的結果結束。每次送出的請求各寫一筆呼叫紀錄（被拒絕的是 `http_error`），也各帶自己的目前時間。都沒有成功時，跟以前一樣失敗，也不記住任何檔案。
- **記住的檔案**存在這段對話的回覆工作上：每個執行的工作都帶整份清單，每天清除超過 30 天的工作時也會留下帶著清單的最新一筆，所以只要對話還在就一直記著，一個月沒有訊息也一樣。換連線或換模型都不會清掉。這種檔案原本會當成檔案送出的地方，模型改收到它的下載連結那一行和說明；其他地方（比最近 3 則訊息更早的圖片、較早訊息或太大的文件、「只給下載連結」模式的文件）照平常顯示。要找出記著檔案的對話：討論 → 配置 →「回覆工作」，用篩選「只給下載連結的檔案」（清單也可以顯示同名欄位）。要讓這些檔案再送給模型（例如換成讀得懂 PDF 的模型後），打開其中一筆回覆工作，按「清除只給下載連結的檔案」：整段對話的清單都會清掉（之後又被拒絕的檔案會再記住）。
- 新欄位與新按鈕的繁中用詞；既有翻譯都沒有改。

退回 18.0.2.2.0：停網頁與 cron，換回 18.0.2.2.0 的映像，跑 `-u woow_ai_contact`，再啟動網頁與 cron。18.0.2.2.0 沒有檔案的備援、時間那一行與標籤規則：模型讀不了檔案的對話又會一直失敗，直到那個檔案離開最近幾則訊息。退回時新欄位會被刪掉（記住的檔案就忘了）；之後再升級時清單從空的開始。

### 升級到 18.0.2.2.0（合約 v1.2）

正式站從 18.0.1.8.1 直接升到 18.0.2.2.0，和專案 AI 同一次換版（18.0.2.1.0 不會單獨上線）。下面 18.0.2.0.0、18.0.2.1.0 的步驟會在同一次 `-u` 裡先跑。

**升級前先看：哪些助理會停止回覆。** 在資料庫跑下面的唯讀查詢，逐一確認：

```sql
-- 1. 連線「未就緒」的有效助理（已封存、沒有網址、LiteLLM 沒有金鑰或模型）：18.0.2.2.0 起只通知一次、
--    不再呼叫後端。18.0.1.8.1 的設定還在助理上：跑第二個查詢。
SELECT c.id, c.name, n.id AS connection_id, n.backend_type
  FROM woow_ai_contact c JOIN woow_ai_connection n ON n.id = c.connection_id
 WHERE c.active AND (NOT n.active OR COALESCE(btrim(n.endpoint_url), '') = ''
       OR (n.backend_type = 'openai' AND (COALESCE(n.api_key_secret, '') = '' OR COALESCE(btrim(n.model), '') = '')));
SELECT id, name, backend_type FROM woow_ai_contact
 WHERE active AND (COALESCE(btrim(endpoint_url), '') = ''
       OR (COALESCE(backend_type, 'openai') = 'openai'
           AND (COALESCE(api_key_secret, '') = '' OR COALESCE(btrim(model), '') = '')));   -- 18.0.1.8.1
-- 2. 逾時超過 90 秒的 n8n 連線（會改成 90 秒：18.0.2.1.0 以前本來就最多等 90 秒）。
--    18.0.1.8.1 的逾時還在助理上：在 18.0.1.8.1 跑第一個查詢，18.0.2.x 跑第二個。
SELECT id, name, timeout_seconds FROM woow_ai_contact
 WHERE backend_type = 'n8n' AND timeout_seconds > 90;                                    -- 18.0.1.8.1
SELECT id, name, timeout_seconds FROM woow_ai_connection WHERE backend_type = 'n8n' AND timeout_seconds > 90;
-- 3. 正是升級會勾選的：開放私訊、portal 客戶在用（允許「網站入口」群組，或分享給有效的 portal 用戶）、
--    接著還沒勾「可給客戶使用」的 n8n 連線的有效助理。升級會把這些連線勾起來讓它們照常回覆；請檢查流程。
--    18.0.1.8.1（還沒有連線，升級後每個助理都開放私訊）：跑第二個查詢。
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

升級前請補上模型（LiteLLM 依名稱選部署）或金鑰，或者封存這些助理。

只有「允許的群組」裡的「網站入口」群組，以及「分享給」裡的 portal 用戶，才算分享給客戶（升級時的勾選與表單警告都看這兩個）。portal 用戶若是透過其他群組使用助理，升級後會收到客戶通知，直到那條 n8n 連線勾選「可給客戶使用」為止。

步驟：先做資料庫與 filestore 快照；停掉網頁和 cron；用新映像（本 repo 兩個模組同一個 commit）跑一次 `odoo -d <db> -u woow_ai_contact --stop-after-init`；啟動網頁和 cron。然後看升級 log 的 INFO 行 `woow_ai_contact 18.0.2.2.0:`（只有編號與數量）：標成可給客戶使用的 LiteLLM 連線、改成 90 秒的 n8n 逾時（附改前改後的最長逾時：排程每趟的時間跟著它）、連線未就緒的助理、翻譯重新載入。

會變的地方：

- **可給客戶使用**（合約 F4）：LiteLLM 連線一律可以；n8n 要系統管理員勾選，改網址或後端類型時自動取消。18.0.2.0.0 的「會查資料或呼叫工具」「會記憶或保存對話紀錄」不再決定任何事，隱藏起來、保留一版（欄位還在）方便回滾。
- **portal 客戶**：只能透過可給客戶使用的連線得到回覆與推送。portal 客戶（有效的帳號是 portal 用戶）傳訊息給接著沒勾選的 n8n 連線的助理，只會收到一次通知「這個 AI 助理目前沒有開放給客戶使用。」、不會有回覆，回覆排隊或執行中才取消勾選也一樣；推送給他們會回 403 `not_customer_safe`。為了不讓正在用的停下來，升級會先把已分享給 portal 客戶（開放私訊）的有效助理所用的 n8n 連線勾成可給客戶使用，並在 log 列出編號；這些連線的表單會掛上「由升級勾選」標籤（說明與「確認」按鈕在「能力」分頁；清單有同名的欄位與篩選），直到系統管理員檢查流程（不查公司資料、不呼叫工具、不跨對話保留記憶）後確認或取消勾選。
- **上線檢查會擋**：連線未就緒的助理不建立回覆工作、不呼叫後端，每段無法回覆的期間只通知對方一次（通知訊息，不算進歷史），AI 再回覆後重新計算。18.0.2.1.0 照樣呼叫後端，每次都回錯誤訊息。助理已封存的提示也改成通知訊息。
- 排隊中的回覆在執行時、以及貼出回答前會再檢查一次：系統管理員在這期間改了連線或助理、AI 無法回覆時，對方收到通知（不呼叫後端、不貼回答）；已經不能使用這個助理的人不會收到回答。送出請求前與每次重試前也會再檢查一次，但在改動存下的那一刻已經送出中的請求，仍可能送出（它的回答不會貼出）。
- 等了超過 30 分鐘的回覆會放棄並送出錯誤訊息（以前是默默丟掉），除非已有較新的訊息接手。
- n8n：新連線等 120 秒，最多 300 秒（以前固定最多 90 秒）；已存的值超過 90 秒的改成 90 秒，實際等待時間不變。
- 送給 LiteLLM 的 metadata 不再含 email。n8n 請求與測試連線的 ping 加上 `assistant`（和 `contact` 相同，`contact` 為了既有流程保留）。
- 身分區塊先寫帳號類型、最後才寫名字，名字一行（見下方「隱私與安全」）；含 `@` 的名字（以 email 命名的聯絡人）當作沒有名字，身分區塊、metadata 與歷史都一樣。呼叫紀錄、工作錯誤與伺服器 log 只記非預期例外的類型（伺服器 log 另記程式行），不記內容：內容可能含金鑰、簽名網址或後端回應。模組裡每個記錄例外的地方都這樣記。
- 訊息與回覆的文字處理改成線性時間：20 萬個空白的訊息，或滿是沒關閉標記的回覆，不會再卡住 worker 好幾分鐘。
- 回覆裡的檔案：同一個回答的所有檔案共用 45 秒與 100 MB，每次下載都有截止時間，下載失敗一律保留連結。引用和清單超過 8 層的部分攤平顯示；含反斜線或 `user@host` 的連結只顯示文字。
- 同一個資料庫裝了專案 AI 時，兩邊的回覆排程會互相計算（見「伺服器需求」）；助理表單建議的 cron 執行緒數是每個 AI 排程一個再加一個。排程時間預算裡的 n8n 連線以存的逾時計算，最多 300 秒（n8n 最多等的時間）。
- AI 用量：總 token 數改成存在資料表（可排序、清單與分組都加總）；推送的訊息也計入用量（提交後才算）。
- 選單：「AI 連線」排在「AI 助理」前面。
- 翻譯：升級會像 18.0.2.1.0 一樣，用附帶的繁中翻譯覆蓋本模組紀錄的舊翻譯（後端網址、未就緒、歡迎訊息⋯⋯）；管理員改過的會被換回。
- `neutralize.sql` 另外把「可給客戶使用」重設成只有 LiteLLM，並清掉推送金鑰；「可以在 Discuss 私訊」保持原樣。
- 解除安裝本模組會刪掉它的資料表：連線與金鑰、回覆工作、呼叫紀錄、用量。

回滾：正式站的前一版是 18.0.1.8.1。停掉網頁和 cron，換回含 18.0.1.8.1 的映像（站上裝的每個 AI 模組都要在裡面），用它跑 `-u woow_ai_contact`，再啟動；下方 18.0.2.1.0 段落裡「回到 18.0.1.8.1」的注意事項都適用（助理上保留的設定、升級後新建的助理、「可以在 Discuss 私訊」、再次升級）。回到 18.0.2.1.0（其他站台）：「可給客戶使用」恢復由兩個能力欄位計算，但在它們改變前保留現值（18.0.2.1.0 只是顯示）；那一版的 n8n 本來就最多等 90 秒。存下來的總 token 欄位會留著，下次升級時重算。

回滾另外要注意：

- n8n 請求的 `assistant` 從 18.0.2.2.0 才有（`surface` 從 18.0.2.0.0；18.0.1.8.1 兩個都沒有，只有 `contact`）。可能回滾的期間，流程請先讀 `assistant`、沒有就讀 `contact`，也要能在沒有 `surface` 時運作。
- 回滾後再升級：第一次升級會記下來（系統參數 `woow_ai_contact.upgrade_18_0_2_2_0`），之後再跑只處理該次升級自己建立的連線（從 18.0.1.8.1 升時每個助理都會有新連線，比照第一次升級處理）。回滾到 18.0.2.1.0 時保留下來的連線，維持系統管理員之後的決定（超過 90 秒的 n8n 逾時、取消勾選的連線）。站台回到 18.0.2.1.0 期間新建的連線，之後再升級也不會處理（不會為客戶勾選、不會改成 90 秒），第一次升級的「由升級勾選」註記在這條路上也會消失：這樣升級後，請手動檢查分享給 portal 客戶的助理所用的 n8n 連線，以及 n8n 逾時。

### 升級到 18.0.2.1.0（只接 n8n 與 LiteLLM）

步驟（沒有任何 SQL 步驟）：

1. 先做資料庫與 filestore 的快照：出問題時還原它就能回去。
2. 如果裝了 `woow_ai_contact_livechat`（沒有站台裝過；它已不在本 repo），先用目前的映像把它解除安裝：它還裝著時，升級會停下並顯示訊息。跑過已關閉的 PR #4 未發布程式的資料庫（版本也叫 18.0.2.1.0，含建在本核心上的 `woow_ai_task`；只有沙盒）不能直接升級：先還原成 18.0.2.0.0 的快照。
3. 停掉服務這個資料庫的所有 Odoo 程序，網頁和 cron 都要停（PaaS：兩者都縮到 0）。舊程式不能跑在升級後的資料表上：18.0.2.0.0 的程式會讀這次升級刪掉的 Hermes 欄位。
4. 用新映像（本 repo 的兩個模組要同一個 commit）跑一次 `odoo -d <db> -u woow_ai_contact --stop-after-init`。`woow_ai_contact_portal_discuss` 會跟著升級。再跑一次不會有任何變化。
5. 用新映像啟動網頁和 cron。
6. 看升級 log 的 INFO 行（log 等級高於 INFO 時不會寫出，請直接看「AI 連線」清單）：
   - `Hermes is not supported any more`：列出原本標成 Hermes agent（18.0.2.0.0），或後端網址的主機名稱含「hermes」（任何版本，包括 18.0.1.x）的每一條連線的編號與後端。
   - `possibly Hermes`：列出設定方式跟 Hermes 連線一樣的 LiteLLM 連線：沒有模型，或「使用者傳送的文件」是「只給下載連結」。主機名稱不含「hermes」的 Hermes（例如 PaaS 上 `paas-cs-…` 主機的 Hermes）靠主機名稱找不到，只有這一行會提示。

   這些連線請改接 LiteLLM 或 n8n，或封存。原本的 Hermes 連線改接 LiteLLM 時，「使用者傳送的文件」改回「把檔案送給模型」、填上模型，並在同一次儲存填入 LiteLLM 金鑰（換主機會清掉已存的金鑰）。

會變的地方：

- 從 18.0.1.x（正式站是 18.0.1.8.1）：先跑下面 18.0.2.0.0 那一步，再跑這一步。指向 Hermes 伺服器的聯絡人會變成一般的 LiteLLM 連線，照樣回覆；填上模型之前顯示「未就緒」。
- 從 18.0.2.0.0：「Hermes agent」與「已確認上鎖設定」連同欄位一起拿掉。原本有勾的連線原樣保留（後端、有效、網址、金鑰、其他設定都不變），之後就是它那個後端的一般連線：上線檢查不再等確認（私訊本來就不看這個確認）。
- LiteLLM 連線一定要有模型：LiteLLM 依模型名稱選部署，沒填時顯示「未就緒」、「測試連線」不會通過。到 18.0.2.1.0 為止私訊不看上線檢查，所以這種連線照舊呼叫後端；18.0.2.2.0 起只通知一次、不呼叫後端（見 18.0.2.2.0 段落）。
- 回覆不再做 Hermes 專用的過濾：連線後面如果還是 Hermes，它印出的 `MEDIA:<路徑>`（傳不出去的檔案）會連同路徑原樣顯示，舊版會換成一句註記。這種連線請盡快改接 LiteLLM 或 n8n。
- 資料庫裡的後端值仍是 `openai`，只有畫面名稱改成 LiteLLM。
- 翻譯：升級會在每個已安裝的語言（英文除外），用本模組附的翻譯覆蓋本模組自己的紀錄現有的翻譯：欄位標籤與說明、選項名稱、畫面、選單、動作、限制條件訊息。Odoo 18 的部分版本（例如 PaaS 映像的 18.0-20250807）對英文改過的標籤與說明會保留舊翻譯，不這樣做的話，繁中畫面會留著提到 Hermes、Live Chat 或「AI 聯絡人」的文字。管理員改過的這些翻譯，會被換回附帶的版本。不會動到：本模組所擴充核心模型（聯絡人、使用者、討論群組）的名稱，包括管理員自己取的名稱；排程動作、機器人標籤這類 noupdate 紀錄。為了回滾保留的 18.0.1.8.1 欄位紀錄（只在「技術 > 欄位」看得到）保留舊文字。

回滾（同樣沒有 SQL 步驟）：只能回到 `woow_ai_contact` 18.0.1.8.1 或更新版本的映像。停掉網頁和 cron，換回前一版映像（整個 repo 都用那一版），用它跑 `odoo -d <db> -u woow_ai_contact --stop-after-init`，再啟動網頁和 cron。這個 `-u` 失敗時，還原第 1 步的快照。不要加 `--i18n-overwrite`：舊版的 `.po` 會把核心的「討論群組」模型在繁中改名成「討論頻道」，而 `-u all` 時這個參數會覆蓋所有模組的翻譯，包括管理員改過的。

- 不能回到 18.0.1.8.1 以前：18.0.1.8.0 的 `-u woow_ai_contact` 會刪掉 Live Chat AI（`im_livechat_ai`）程式碼相同的回復排程。還在 18.0.1.8.0 的站台，先升到 18.0.1.8.1 再做這次升級。
- 回到 18.0.2.0.0：主機名稱含「hermes」的連線會再被標成 Hermes agent、尚未確認，所以顯示「未就緒」直到再確認（只是顯示，私訊照樣回覆）。手動勾的標記不會回來。繁中的欄位標籤、說明、選項名稱維持 18.0.2.1.0 的用字；18.0.2.0.0 之後改過的畫面文字會變回 18.0.2.0.0 的用字。
- 回到 18.0.1.8.1：那一版讀的是升級前留在每個 AI 助理上的後端設定（見下方），升級後在連線上做的事都不在那裡。升級後才新增的助理完全沒有設定；連線換過或移除過金鑰、或被改到別條連線的助理，留著的金鑰已被清掉。這兩種在助理上重新設定之前只會回錯誤訊息，或者先封存。升級後在連線上改的網址、模型等設定也不在那裡：助理會用留著的舊值。
  - 18.0.1.8.1 沒有「可以在 Discuss 私訊」：關掉它的助理會再提供給可使用的人（他們會有一個置頂的私訊）。回滾前先封存這些助理，或清空它們的可使用群組與分享對象。之後再升級時，每個助理的這個設定都是開的。
  - 之後再升級會再跑一次 18.0.2.0.0 那一步，替每個助理再建一條新連線。第一次升級建的連線還在，沒有任何助理（「助理」欄是 0），而且留著回滾前的金鑰：請按「移除 API 金鑰」再封存（有用量紀錄的連線不能刪除）。

18.0.2.1.0 的 `odoo-bin neutralize` 在還停在 18.0.1.x 的資料庫（還沒有 AI 連線，例如還沒 `-u` 就先中性化的正式站副本）也能跑；18.0.2.0.0 的版本會在那裡停住，錯誤是 `relation "woow_ai_connection" does not exist`。

### 從 18.0.1.x 升級（18.0.2.0.0）

- 每個 AI 聯絡人變成 AI 助理，並各自得到一條新的 AI 連線（名稱 `<助理名稱>（AI 連線）`），設定照搬，金鑰由 SQL 欄位直接複製到 SQL 欄位。回覆不需要任何手動設定就能繼續。
- 18.0.2.0.0 到 18.0.2.1.0 時，升級後要在每條連線標明能力（一開始都是「不可給客戶使用」）；18.0.2.2.0 起請看 18.0.2.2.0 段落的「可給客戶使用」。
- 舊的後端欄位保留在 `woow_ai_contact`（18.0.2.1.0 也還保留），所以 18.0.1.8.1 的程式還能在這個資料庫上跑（回滾：換回前一版映像，再 `-u woow_ai_contact`；不跑 `-u` 時舊程式照樣回覆，但因為 `connection_id` 是必填，不能新建 AI 聯絡人）。在連線上換掉或移除金鑰、或把助理改到別的連線時，舊欄位裡的那份金鑰也一起清掉。之後的版本才刪這些欄位。

### 伺服器需求（回覆在哪裡處理）
網頁請求只存訊息並喚醒排程工作；排程動作「AI 助理：執行 AI 回覆」在 **cron 程序**裡等後端回覆、張貼後才結束，網頁程序回收不會再切斷長回覆。AI 助理表單（對話分頁「回覆處理方式」）會顯示目前的模式。

- **排程模式**（正常）：要有 cron（本伺服器 `max_cron_threads` ≥ 1，或同一資料庫的 cron 在別的程序跑），而且 cron 時限夠長：`limit_time_real_cron`（設 `-1` 時看 `limit_time_real`）≥ 使用中 AI 連線的最長逾時＋60 秒，**`workers` > 0 時再加 70 秒**（prefork 的 cron worker 閒置等待也算在看門狗時間內）。預設逾時 300 秒 → `limit_time_real_cron = 430` 以上（例如 600）。cron 在別的程序跑時（網頁伺服器 `max_cron_threads = 0`），模式依 cron 程序回報的伺服器型態與時限判斷，不看網頁伺服器自己的設定。
- 一趟處理期間會占住那個 cron worker：同一個 worker 的其他排程（以及它服務的其他資料庫）要等。`max_cron_threads = 1`、或一個 cron 程序服務多個資料庫時，每趟最多只花 60 秒接新的回覆（表單會顯示警告）；建議 `max_cron_threads` ≥ 2，並且每個有 AI 助理的資料庫各有自己的 cron 程序。cron 程序的 `db_maxconn` 要 ≥ 同時處理數＋5。
- **備援（執行緒）模式**：沒有 cron，或 cron 時限不夠時，回覆在收到訊息的網頁程序背景執行緒處理（18.0.1.0.0 的做法）：長回覆途中該網頁程序重啟，回覆會被切斷並重跑。會記一次警告並顯示在表單上。
- 系統參數：`woow_ai_contact.job_runner` = `auto`（預設）｜`cron`｜`thread`；`woow_ai_contact.max_concurrency`（預設 4，最多 16；另受 cron 程序可用的資料庫連線數限制）。
- **和專案 AI 在同一個資料庫時**：專案 AI（`woow_ai_task`）有自己的優先序 1 回覆排程，每個排程每趟都占住一個 cron worker。建議每個 AI 排程一個 cron 執行緒，再加一個給其他排程：兩個模組都裝時 `max_cron_threads` ≥ 3，助理表單會依它算到的排程數給建議值。AI 排程數和 cron 執行緒一樣多時（例如 2 和 2），兩邊都改成短趟（60 秒），讓其他排程有機會執行。只有一個 cron 執行緒時，`limit_time_real_cron` 要容得下兩邊的一趟，否則回覆改用執行緒模式（表單會說明）。threaded cron 程序的 `db_maxconn` 要 ≥ 兩個模組的同時處理數＋6。Live Chat AI 在網頁執行緒裡回覆，不算在內。

### LiteLLM
AI 連線：後端選「LiteLLM（OpenAI 相容）」，後端網址 `https://<LiteLLM 主機>/v1`（或叢集內完整的 `http://<service>.<namespace>.svc.cluster.local:<port>/v1`，短服務名不接受），API 金鑰填 LiteLLM virtual key（建議限制可用模型；ChatGPT 訂閱池在 LiteLLM 記成 $0，預算擋不住，要用 rpm／tpm 上限），模型填 LiteLLM 模型名稱，串流保持開啟。文件預設「把檔案送給模型」（LiteLLM 會把 PDF、Word、Excel 交給讀得懂的模型），模型不收檔案時選「只給下載連結」。模型（或 LiteLLM 選的路由）拒絕某個檔案時，對話不會壞掉：同一輪會拿掉檔案再送（見上面升級說明）；如果模型什麼檔案都不收，還是選「只給下載連結」比較好（不會先被拒絕一次）。`user`／`metadata` 不會進到模型的提示詞（metadata 也不含 email），使用者身分（姓名、語言、時區、內部或 portal，不含 email）與目前時間放在 system 訊息裡讓模型看得到。LiteLLM 連線一律可給客戶使用：Odoo 從不送工具。

### n8n
n8n 的請求與回覆格式照合約 v1.4，和專案 AI、Live Chat AI 相同，同一個工作流程三個產品都能用（看 `assistant` 與 `surface` 分辨；`now` 是目前時間，請放進 agent 的系統訊息）。

**既有的 Chat Trigger（託管聊天）工作流程**（公開聊天，例如智居顧問）：AI 連線的後端網址填 `https://<n8n>/webhook/<webhookId>/chat`、簽章金鑰留空，按「測試連線」（HTTP 200）即可。Odoo 會帶 Chat Trigger 讀的 `action`、`sessionId`、`chatInput`，agent 回的 `{"output": "..."}` 發成一則訊息（markdown 連結與粗體會顯示）。限制：這種流程用 `sessionId` 自己記憶、不看 Odoo 送的歷史、提示詞與事件，也無法驗證請求來自 Odoo。使用者的圖片／檔案在 `message.attachments`（1 小時簽名網址），流程要用的話自己加 HTTP Request 節點下載。細節見 [docs/PROTOCOL.md](docs/PROTOCOL.md#n8n-chat-trigger-hosted-chat-workflows)。

**新建工作流程**：建立「Webhook（開 Raw Body）→ Code（驗簽）→ AI Agent → Respond to Webhook」流程（見 [docs/PROTOCOL.md](docs/PROTOCOL.md#minimal-n8n-workflow)），把正式 webhook 網址填進 AI 連線的後端網址、隨機產生的密鑰填進「簽章金鑰」。請求的 `surface` 說明助理用在哪裡（一個流程服務多個地方時可以據此分流）。Odoo 不送 `Authorization`；有密鑰時只送 `X-Woow-Timestamp`＋`X-Woow-Signature`（對實際送出的 body 位元組算 HMAC-SHA256，時間窗 300 秒）；驗簽失敗請回非 200。Cloudflare 之類的代理約 100 秒沒有資料就可能切斷（524）：長流程請改用叢集內網址，或先回 `{"skip": true}`，再用推送 API 回覆。n8n 的 Executions 會存 webhook 內容（含對話），請設保留期限。

## 使用

- 像 OdooBot：使用者第一次打開後台（討論／訊息選單，手機版也一樣）時，自動建好與每個他可用的 AI 助理的私訊、置頂在聊天清單，附歡迎訊息（算未讀，訊息圖示有數字）。之後新增或新開放的 AI 助理，下次打開時補上。
- 每人每個 AI 助理只自動建一次：取消置頂／關掉後不會自己回來；AI 主動推送或使用者自己再開（「開始對話」搜尋、portal）時才會再出現。
- 「開始對話」搜尋得到 AI 助理（只列出自己有權限用、而且開放私訊的）；狀態顯示「機器人」（綠色愛心），跟 OdooBot 一樣。
- 回覆在背景由 cron 程序處理：同一段對話一次一則（連發只回最新、帶完整上下文），最多 4 段對話同時進行，處理中顯示「輸入中」，預設逾時 5 分鐘，重啟不掉單。
- portal：第一次進任何 portal 頁面（`/my`、`/my/ai`，或 woow_odoo_portal_discuss 這類 portal 討論模組的對話清單）就自動建好私訊（同樣只建一次）；`/my` 首頁「AI 助理」卡片 → `/my/ai` → 開始對話。有裝 woow_odoo_portal_discuss 時，自動安裝的 `woow_ai_contact_portal_discuss` 把兩者合成單一入口：首頁只留「討論區」卡片，`/my/discussions` 上方分頁「全部｜AI 助理｜私訊｜群組｜頻道」（`?filterby=ai|chat|group|channel`，沒內容的分頁不顯示）。AI 助理分頁列出與 AI 的私訊（私訊分頁不再列 AI），並列出還沒開對話的 AI 助理（「其他 AI 助理」）；`/my/ai` 轉到 AI 助理分頁，聊天頁的返回列回到進來時的分頁。
- AI 私訊不顯示「開始通話」「開始視訊通話」（AI 不會接），跟 OdooBot 一樣；人跟人的通話不受影響。
- **AI 用量**（永久保存、不會自動刪除）：每月（UTC）依助理、連線、使用位置、範圍統計回覆次數與失敗次數，以及後端回報的 token（n8n 不回報，記 0）。給人工開發票參考，不是計費上限；呼叫紀錄只保留 30 天。有用量紀錄的助理或連線不能刪除，只能封存。
- 其他模組可以透過 `discuss.channel` 的掛鉤讓 AI 助理回答別的頻道：發問者以訊息作者為準、歷史帶發言者名字、新問題取代哪些還在等的問題、送給後端的使用位置、用量範圍。見 [docs/PROTOCOL.md](docs/PROTOCOL.md#surface)。本 repo 沒有模組這樣用；專案 AI、Live Chat AI 有自己的核心。
- 測試複本（`odoo-bin neutralize`）不會呼叫真的後端、也不接受推送：AI 連線的網址與金鑰清空並封存，推送金鑰清除。
- 模型知道目前時間（18.0.2.3.0）：每次請求都帶，時區用主要公司的（它工作時間表的，沒有就用公司聯絡人的；再沒有就用對話的人的，最後用 UTC）。回答或推送文字開頭照抄的發言者標籤（`[真人客服 …]`、`[客戶 …]`、`[負責同事 …]`）張貼前會拿掉，不會看起來像是某個人寫的。模型讀不了的檔案不會讓對話壞掉：同一輪拿掉檔案立刻再送，這段對話之後只給那個檔案的下載連結。
- 可傳圖片與檔案（LiteLLM 每次最多內嵌 4 張、約 7 MB；PDF、xlsx、xls、docx、csv、txt、md、json 等文件依「使用者傳送的文件」設定：預設原檔直接送給模型（Odoo 不轉換），模型不收檔案時選「只給下載連結」；其餘給 1 小時簽名網址，`web.base.url` 必須是 Odoo 的對外網址）；AI 回覆支援表格、清單、程式碼，白名單網域的圖片／檔案、n8n base64 檔案、回覆中的 `data:image` 內嵌圖都會存成附件。

## 隱私與安全

- 私訊只有成員看得到（Odoo 標準規則）。系統管理員看得到呼叫紀錄，但看不到內容，除非在 AI 連線上開啟「記錄請求內容」（關閉時會清除已存的內容）。
- AI 連線（網址、金鑰）與提示詞只有系統管理員看得到；API 金鑰不放在一般欄位、也不會送到瀏覽器。推送金鑰只存雜湊；n8n 簽章金鑰不會離開 Odoo。
- 模組在處理訊息或網址時用 sudo 建立的資料（回覆工作、呼叫紀錄、回覆檔案、AI 私訊）只用明確給的值：用戶端送來的 `default_<欄位>` context（`/mail/message/post` 會套用）會先拿掉，沒有人能偽造工作的狀態、執行次數或開始時間。
- LiteLLM 收不到 email（metadata 與 system 訊息都沒有）。名字以整理過的一行放在身分區塊的最後（帳號類型在前）：換行合併、方括號改成圓括號、最多 80 字，含 `@` 的名字當作沒有名字；每個人都能自己改名字，所以名字不能被當成指令。
- 金鑰、標頭、後端的回應內容與例外內容，都不會出現在呼叫紀錄、工作錯誤、通知或伺服器 log 裡（合約 v1：呼叫後端的部分由 `test_contract` 檢查，其他每個記錄例外的地方由 `test_logs` 檢查：除了模組自己的例外（內容是固定句子或主機名稱），不把例外交給 logger）。
- 回覆裡的檔案由伺服器從「下載網域白名單」的主機下載。只檢查主機名稱，不檢查它解析到的位址：只列信得過的主機，萬用字元只用在別人無法自己建主機名稱的網域。
- 後端回覆一律視為不可信：HTML 會跳脫，連結只接受 http／https／mailto，檔案只從白名單主機下載並有大小上限，檔案類型依內容判斷（HTML、SVG、XML、腳本一律改成 `application/octet-stream`）。
- portal 客戶只能透過「可給客戶使用」的連線得到回覆與推送（LiteLLM 一律可以；n8n 要管理員確認流程後勾選）：會查公司資料、呼叫工具或保留記憶的 n8n 流程，不會因為設定疏忽而回覆客戶。分享給客戶的助理用了沒勾選的連線時，表單會警告。

## 協定

兩種後端（LiteLLM、n8n）的請求／回應格式、回覆呈現規則、推送 API、簽名下載網址：[docs/PROTOCOL.md](docs/PROTOCOL.md)。設計說明：[docs/DESIGN.md](docs/DESIGN.md)。

## 授權

LGPL-3.0，見 [LICENSE](LICENSE)。
