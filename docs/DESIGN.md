# Woow_odoo_discuss_ai 設計

Odoo 18 的 discuss AI。讓內部用戶與 portal 用戶在 Discuss 裡和「AI 助理」一對一私訊；AI 助理經由「AI 連線」接公司 LiteLLM（以 OpenAI chat completions API 呼叫）或 n8n webhook。

> 18.0.2.1.0（2026-11-24 定案）起：discuss AI、專案 AI、Live Chat AI 是三個獨立產品，各有自己的執行核心，各自下載、各自部署，沒有共用核心（見下方「三個產品」）。AI 連線只接 n8n 與 LiteLLM，Hermes 拿掉；Live Chat 橋接 `woow_ai_contact_livechat` 從本 repo 移除（見「18.0.2.1.0：只接 n8n 與 LiteLLM」）。

> 18.0.2.0.0（2026-11-23 定案）起，畫面名稱「AI 聯絡人」改為「AI 助理」，後端設定拆到「AI 連線」（見下方「18.0.2.0.0：AI 連線與 AI 助理分層」）。技術名稱（`woow_ai_contact`、`woow.ai.contact`、xmlid、網址）不變。下文較早的段落仍寫「AI 聯絡人」＝現在的 AI 助理；其中的後端欄位現在都在 AI 連線上。

定案來源：負責人的定案紀錄（2026-10-31，定案 1–28；第二批 21–28 見文末「負責人第二批定案」；2026-11-01 定案 30–37 見「入口」與「18.0.1.3.0」，定案 38（n8n 對齊 im_livechat_ai 18.0.1.2.0）見「n8n」，定案 39（文件原檔直送）見「document_mode」與「文件」，皆 18.0.1.4.0）。線路格式的完整說明在 [PROTOCOL.md](PROTOCOL.md)（英文，給 LiteLLM／n8n 串接者）。

## 三個產品（2026-11-24 定案）

| 產品 | 模組 | repo | 執行核心 |
|---|---|---|---|
| Discuss AI（本 repo） | `woow_ai_contact`、`woow_ai_contact_portal_discuss` | Gitea `woow-paas/Woow_odoo_discuss_ai`（GitHub 鏡像 `WOOWTECH/Woow_odoo_discuss_ai`） | `woow_ai_contact` |
| 專案 AI | `woow_ai_task` | Gitea `woow-paas/Woow_odoo_project_ai` | 自帶，不相依 `woow_ai_contact` |
| Live Chat AI | `im_livechat_ai` | GitHub `WOOWTECH/Woow_odoo_ai_livechat` | 自帶，之後自己升級 |

三者不共用程式也不共用資料，可以同時安裝。n8n 的請求與回覆格式和 `im_livechat_ai` 18.0.1.2.0 相同，所以同一個 n8n 流程可以同時服務 discuss AI 與 Live Chat AI。11-23 定案的「三種 AI 共用一個核心、專案和 Live Chat 用橋接接上」已取消：PR #4（專案 AI 接共用核心）關閉未合併，Live Chat 橋接移除。

## 模組

| 模組 | 相依 | 安裝 | 內容 |
|---|---|---|---|
| `woow_ai_contact` | `mail`, `portal` | 手動 | AI 助理、AI 連線（n8n、LiteLLM）、回覆佇列、多媒體、推送 API、像 OdooBot 的自動私訊與搜尋、portal 入口、呼叫紀錄、每月用量、使用位置掛鉤 |
| `woow_ai_contact_portal_discuss` | `woow_ai_contact`, `woow_odoo_portal_discuss` | `auto_install` | portal 單一入口（定案 44）：AI 助理併入 `/my/discussions` 的「AI 助理」分頁 |

`woow_ai_contact` 不相依 `woow_odoo_portal_discuss`（11-02 定案 46 起取代外購的 `cs_portal_discuss`，兩者不能同時安裝）；兩者的整合全在橋接 `woow_ai_contact_portal_discuss`（相依兩者，所以在組合後的 portal controller 裡排在最前面，覆寫一定生效；核心不再檢查 cs 有沒有裝）。

## portal 單一入口（woow_ai_contact_portal_discuss，定案 44）

- 首頁：隱藏核心的「AI 聯絡人」卡片（繼承 `portal.portal_my_home`，以 `url = '/my/ai'` 找到 `portal_docs_entry` 後 replace），「討論區」卡片說明改成「與 AI 助理和我們的團隊聊天」。
- `/my/discussions` 的分頁由 woow_odoo_portal_discuss 的擴充點 `_portal_discussion_filters()` 提供（每項 label／domain／sequence；沒內容的分頁不顯示，開著的除外）。橋接加 `ai`（sequence 10，排在「全部」後）：`channel_type = 'chat'` 且有成員是 AI 聯絡人的 partner（含封存的聯絡人，保留歷史）；「私訊」加上 `channel_member_ids not any` 同一條件，只剩人跟人。列的類型標籤改「AI 助理」（覆寫 `_prepare_portal_discussion_rows`）。
- AI 分頁另列「其他 AI 助理」：使用者可用、但沒有開著（未建或已關掉）的 AI 聯絡人，連到 `/my/ai/<id>/open`（會重新置頂）。用 lazy response 的 `qcontext` 加值，不改 cs 的路由。
- `/my/ai` 轉到 `/my/discussions?filterby=ai`；`/my/ai/<id>/open` 經核心掛勾 `_woow_ai_portal_chat_url(chat)` 加 `?discussions=1&back=/my/discussions%3Ffilterby%3Dai`。woow_odoo_portal_discuss 的返回列接受 `/my` 路徑加簡單查詢字串，清單裡每一列也帶目前分頁的 `back`，所以返回列回到進來時的分頁（從「全部」進來就回清單本身）。

## 資料模型（woow_ai_contact）

### 18.0.2.4.0：合約 v1.4（2026-11-29）

測試台在正式前的測試站看到免費模型在回答最後多寫一行 `[Response]`（246 則成功回答裡 1 則），原樣貼出。`strip_template_lines`（`TEMPLATE_WORDS` 十五個字）：最後一個非空白的行如果只有 `[<字>]` 或 `[/<字>]`（ASCII 大小寫不拘；全形括號、長得像的字母不算）就連同前面的空白拿掉，反覆到不是為止，每一步只看最後一行，所以是線性時間。`clean_answer` 順序：反覆 `strip_think`、拿範本行、拿開頭標籤、再拿一次範本行（標籤後面可能只剩一行）。n8n、LiteLLM（串流的在整段收完後）與推送文字都經過 `clean_answer`；沒有新欄位、不搬資料。

### 18.0.2.3.0：合約 v1.3（2026-11-28）

實測找到三個缺陷，三個產品一起修，行為照合約 v1.3（`tests/test_contract.py` 跑 15 項檢查，第 15 項是檔案備援）：

- **一個讀不了的檔案讓對話壞掉**：模型或 LiteLLM 選的路由拒絕一份 PDF（HTTP 500）後，每一輪都再送那份 PDF（最近 5 則使用者訊息的文件、最近 3 則的圖片），全部失敗，使用者只看到錯誤訊息。現在帶檔案的請求（內嵌圖片、`file` 模式的文件）收到 HTTP 400、413、415、422、500 時（429、503 的重試照舊先做），同一輪立刻再送：先拿掉較早訊息的檔案，再被拒絕且還有檔案（正在回答的這則訊息的）就全部拿掉。拿掉的檔案改成它的 `[附件]` 下載連結那一行，加上 `[附件說明] <名稱>：模型無法讀取這個檔案，只附下載連結。`。不等待、不算重試次數，全部受同一個回答的逾時限制：剩不到一秒就不再送（FILE_FALLBACK_MIN_SECONDS），送的時候連線與讀取最多等剩下的時間。每次再送之前，和 429、503 重試之前一樣（`_may_send_again`），在新的資料上重跑工作的檢查：助理有效且還在回答這段對話、AI 還能回答這則訊息（`_woow_ai_blocked_reason`）、發問的人還能用（`_woow_ai_check_author`）、沒有暫停、沒有更新的工作（`_has_newer_job`），之後 `before_call` 結束讀取的交易。不再送時（檢查不過、剩不到一秒、或請求組不出來）不寫呼叫紀錄、拒絕的結果保留，工作照它自己的檢查結束。送出的每次請求各寫一筆呼叫紀錄、各算自己的目前時間。實作：`_call_backend` 是一輪回答的迴圈，`_backend_request` 是一次請求（原本 `_call_backend` 的內容，再送的請求不送時回 None）；`_openai_messages` 第一次選好的圖片與文件（`files['prepared']`）原樣沿用，只把要拿掉的（`files['drop']`）改成連線那一行和說明，所以不會因為額度空出來又多送別的檔案。
- **對話會記住**：成功那次請求拿掉的檔案存在回覆工作的新欄位 `link_only_attachments`（附件 ID，逗號分隔，`copy=False`、唯讀，建立時明確給空值），讀的時候取這段對話所有工作的聯集（`_link_only_attachment_ids`；不是 ASCII 數字的部分略過，例如 `²`），之後的請求在這些檔案原本會當成檔案送出的地方（最近 3 則訊息裡、圖片大小以內的圖片；最近 5 則訊息裡、大小以內、`file` 模式的文件）只給連結和同一句說明（`_inline_images`／`_inline_documents` 的 `linked`，照專案 AI 的做法），其他地方照平常（較早或太大的文件有原本的說明）；也不占檔案的數量與額度。`_call_backend` 一回來就寫入並提交（`_remember_link_only`，和呼叫紀錄一起，在下載回覆的檔案之前），每個執行的工作都寫入整份清單，每天清除超過 30 天的工作時也留下每段對話帶著清單的最新一筆（`_cleanup_old_jobs`，照專案 AI），所以只要對話還在就記著，工作重跑時也讀得到；回覆工作清單有同名欄位（預設隱藏）與篩選。沒有任何請求成功時不記。換連線或模型不會清掉；系統管理員在回覆工作表單按「清除只給下載連結的檔案」（`action_forget_link_only_attachments`）清掉整段對話的清單。選工作模型而不是 `discuss.channel`：只動本模組自己的資料表（解除安裝一起刪），執行中的工作只寫自己那一列，不去寫使用者發訊息時也會更新的頻道那一列。
- **沒有目前時間**：模型會猜日期，可能在星期六跟客戶說今天是星期三。`_current_time` 每次組請求時算一次 `{utc, local, tz, weekday}`；時區（`_time_zone`）依序取第一個有設定的：目前公司（工作用的公司，回覆以超級使用者執行所以是主要公司）工作時間表的 `tz`（有裝資源模組時才有 `resource_calendar_id`），公司聯絡人的 `tz`，對話的人自己的（身分的 `tz`），UTC；不是 pytz 認得的名稱就當作沒有。n8n 收 `now`；LiteLLM 在 system 訊息的身分區塊之後、對話事件之前加一行 `Current time: YYYY-MM-DD HH:MM (<weekday>), time zone <tz> (UTC±HH:MM).`（`_time_line`），metadata 不放。外掛的對話事件區塊改用同一個時區與時刻。時間來源是 `ai_contact_backend.utc_now`，測試把它凍結。
- **AI 用別人的標籤發言**：Live Chat 把客服人員的話加上 `[真人客服 <名字>] `，模型照抄後原樣貼出；專案 AI 也會標人。討論 AI 在貼出前拿掉回答開頭的標籤：`strip_answer_labels` 只要開頭（前面可有空白）是 `[真人客服]`、`[客戶]`、`[負責同事]` 或 `[<種類> <不含 ] 與換行的文字>]`（種類後面要是 `]` 或半形／全形空白，所以 `[客戶服務中心]` 不是標籤），就連同後面的空白一起拿掉，一直到不是為止；空白是 `str.isspace()` 認得的字元加上 U+200B、U+FEFF；標籤後面緊接 `(` 是 Markdown 連結的文字，保留。`clean_answer` 先反覆 `strip_think` 到不再變（最多 MAX_CLEAN_PASSES 次；特殊字元一次掃描就能拿掉巢狀的 `<|<|x|>x|>`，拿掉思考區塊可能拼出新的特殊字元），再拿標籤，所以結果再經過 `strip_think` 也不會變。n8n 的 `reply`／`replies`／`output`、LiteLLM 的回答都套用，串流的在整段收完後才套用；張貼時 `_prepare_reply(answer=True)` 再清一次（歡迎與錯誤訊息照原樣）。推送 API 的文字也照樣清（在 `empty_message` 檢查之前），只剩標籤就回 400 `empty_message`。只有標籤的回答變成空的，照空回答處理。外掛打開 `_woow_ai_history_names` 時，核心替每個人的話加 `[<名字>] `（歷史的 `label`），所以也拿掉回答開頭這些人的 `[<名字>]`；但後面還有一行也以這種標籤開頭時（一份誰做什麼的清單）就不拿。
- **回覆工作只用明確的值**：`ir.default`（全域的，或發訊息的人自己設的）也會填 `create` 沒給的欄位，清掉 context 擋不住。`_create_for_message` 改用 `_new_job_values` 給齊每一個欄位（含新欄位），測試檢查「每個 stored 欄位都有給」並設了全域與個人的 `ir.default`。
- **升級**：只多一個欄位（空的），不搬資料、沒有 migration；新欄位與按鈕的繁中用詞，既有翻譯不變。回滾到 18.0.2.2.0 時欄位被刪，記住的檔案就忘了。

### 18.0.2.2.0：對齊三產品合約 v1.2（2026-11-25）

三個 AI 產品（Discuss AI、專案 AI、Live Chat AI）各有自己的核心，靠同一份合約 [CONTRACT.md](CONTRACT.md) 對齊設定方式與運作方式；合約套件（測試資料、共用檢查、`SHA256SUMS`、`READY`）一字不差地放在 `woow_ai_contact/tests/contract/`，`tests/test_contract.py` 用本模組的程式跑 14 項檢查（合約 v1.2：v1 的規則不變；v1.1 補上 v1 只寫在測試資料裡的規則、發話者標籤、執行時再查一次，檢查證明得更多；v1.2 加上第 14 項：為訊息建立的工作只用明確的值）。這一版的改動：

- **可給客戶使用（F4）**：`customer_safe` 從「沒有查資料工具且沒有記憶」的 stored compute 改成一般的 stored Boolean，規則照專案 AI：LiteLLM 一律 True（限制條件、create、write、copy、表單 onchange 都強制），n8n 預設 False、要系統管理員勾，換網址或後端類型時清除。`has_data_tools`、`has_memory` 保留一版（隱藏、不再使用）：現在刪掉會丟掉欄位，回滾到 2.1.0 時又會以預設勾選重建。升級時 LiteLLM 連線改成 True，n8n 保留原值。連線表單在還沒勾選時列出分享給 portal 客戶的助理，助理表單也警告。
- **portal 客戶只走可給客戶使用的連線（獨立的 commit）**：portal 客戶（`account_user`：夥伴的有效使用者裡先取內部使用者，那個帳號是 portal）傳訊息時，連線沒勾「可給客戶使用」就只發一次通知「這個 AI 助理目前沒有開放給客戶使用。」、不建立工作；條件在 `_woow_ai_blocked_reason`，所以工作執行時與貼出回答前也會再查（排隊中被取消勾選就不呼叫、不貼）。推送給 portal 用戶回 403 `not_customer_safe`。升級先把已分享給 portal 客戶（允許網站入口群組，或分享給 portal 用戶，且開放私訊）的有效助理所用的 n8n 連線勾起來，log 列出編號，並設 `customer_safe_by_upgrade`：表單掛「由升級勾選」標籤（「能力」分頁有說明與「確認」按鈕）、清單有同名欄位（預設顯示）與篩選，系統管理員確認或改了勾選就清掉。回滾後再升級只處理那次升級自己建的連線。內部同事不受影響；LiteLLM 一律可以。
- **上線檢查會擋（合約 3.5 第 2 步）**：連線未就緒的助理不建立回覆工作、不呼叫後端，每段無法回覆的期間只發一次通知訊息（`message_type='notification'`，歷史不讀），再次排入回覆時清掉 `woow_ai_inactive_notice_sent`。助理封存、沒開私訊的提示也改成通知訊息（原本是機器人留言，會進歷史）。升級在 log 列出連線未就緒的有效助理。
- **執行時再查一次**：條件集中在 `discuss.channel._woow_ai_blocked_reason`，訊息進來時、工作執行時（`_skip_reply` → `_stopped_for_message`，在 `_has_newer_job` 之前）、回答回來貼出之前各查一次：排隊期間系統管理員改了連線、助理改接別條連線，就發通知、不呼叫或不貼回答；發問的人已經不能用這個助理（`_woow_ai_check_author` 回 denied）就直接略過。
- **太舊的回覆**：超過 30 分鐘的工作先看是否已不需要回答（`_skip_reply`，例如有較新的訊息），否則送錯誤訊息（照專案 AI；原本默默丟掉）。
- **兩個產品的回覆排程互相計算**：`_active_dispatchers` 算 `woow.ai.job` 與 `woow.project.ai.job` 的有效排程；cron 執行緒和排程一樣多時兩邊都改短趟，只有一個 cron 執行緒時要容得下兩邊的一趟。Live Chat AI 在網頁執行緒回覆，不算。
- **n8n 逾時**：一次回答最多 300 秒（原 90 秒），新連線預設 120 秒（create 與 onchange；改回 LiteLLM 時 120 變回 300）。升級把超過 90 秒的 n8n 連線改成 90 秒，實際等待不變，並記錄改前改後的最長逾時（排程每趟的時間跟著它）。
- **請求格式**：LiteLLM metadata 不含任何帶 email 的鍵；n8n body 與 ping 加 `assistant`（`contact` 保留，值相同）。身分區塊的名字用歷史名字的規則（`one_line_name`：一行、方括號換成圓括號、最多 80 字，含 `@` 的名字算沒有名字），放在最後：帳號類型、user_id、partner_id、語言、時區、名字。身分的使用者（帳號類型、語言）用 `account_user`：夥伴的有效使用者裡先取內部使用者，封存的使用者不算。
- **錯誤文字**：非預期例外在呼叫紀錄、工作錯誤只記類型，伺服器 log 記類型與程式位置（traceback 的 frame），不記例外內容（可能含金鑰、簽名網址、後端回應或 SQL 的值）。模組裡每個記錄例外的地方都走 `tools/logs.log_unexpected`（可指定等級），沒有 `_logger.exception` 或 `exc_info=True`；`tests/test_logs.py` 掃原始碼並實際觸發幾條路徑檢查。
- **線性時間的文字處理**：`html_to_text` 每則訊息都會跑（含沒有 AI 的頻道，現在沒有 AI 的非私訊頻道直接返回），去掉行尾空白改成逐行 `rstrip`，`<br>` 與標籤的樣式也改成不會重掃；回覆的 Markdown：標題、程式碼圍欄改成線性的寫法，粗體、斜體、刪除線限 500 字、行內程式碼限 1000 字與 8 個反引號，引用標記一次去掉；`strip_think` 改成逐一找標籤。都和舊寫法在隨機輸入上逐一比對過（`tests/test_linear_text.py`）。
- **排程**：cron 時間預算裡 n8n 連線以 `LEAST(timeout, 300)` 計算（實際最多等 300 秒）；助理表單的警告會算 AI 排程數，建議 `max_cron_threads` ＝排程數＋1。
- **穩健性（從專案 AI 移植）**：Markdown 引用與清單超過 8 層攤平；含反斜線或 userinfo 的 http(s) 連結不成為連結，下載白名單 `url_allowed` 也一樣；下載有截止時間（逾時把 socket 關掉），任何失敗都變成 `DownloadRefused`；同一個回答的所有檔案共用 45 秒與 100 MB；Markdown 轉換失敗時以跳脫後的純文字貼出。
- **用量**：`total_tokens` 改成 stored，由 upsert 一起寫（升級補值），清單底部也加總；推送在提交後另開 READ COMMITTED cursor 計入。
- **只用明確的值建立資料**：`/mail/message/post` 會把用戶端的 context 套到請求上，`create` 沒給的欄位會讀 `default_<欄位>`（sudo 也一樣）。回覆工作（`_create_for_message`）、呼叫紀錄、回覆檔案與 AI 私訊（`_get_or_create_chat` 的 `channel_get`）都先用 `clean_context` 拿掉這些鍵。Odoo 18 的 `sudo()` 只在從一般模式切進超級使用者模式時清掉它們，已經在該模式的呼叫者會保留，所以模組自己清。`tests/test_forged_context.py` 從一般與超級使用者模式偽造，也走真的 `/mail/message/post`。
- **升級只做一次**：post-migrate 第一次跑完記下系統參數 `woow_ai_contact.upgrade_18_0_2_2_0`；回滾後再升級時，只處理這次升級自己建立的連線（`create_date` 等於這個交易開始的時間：從 18.0.1.x 升時 18.0.2.0.0 那一步建的新連線），回滾到 18.0.2.1.0 時留下的連線維持系統管理員的決定（n8n 逾時、取消勾選）。
- **neutralize.sql**：另外重設 `customer_safe = (backend_type = 'openai')`、清掉推送金鑰，每個敘述都包在 `to_regclass`／`information_schema` 檢查裡；「可以在 Discuss 私訊」保持原樣。
- **用詞與選單**：後端網址、`<strong>未就緒：</strong>`、歡迎訊息；選單順序 AI 連線、AI 助理、回覆工作、呼叫紀錄、AI 用量。升級照 2.1.0 的做法重新載入本模組翻譯。

### 18.0.2.1.0：只接 n8n 與 LiteLLM（2026-11-24 定案）

- **Hermes 拿掉**：`woow.ai.connection` 的 `is_hermes`、`hermes_locked_confirmed` 連同計算、上線檢查原因、`_search_readiness` 條件、換主機／類型時取消確認、表單「能力」分頁右欄、neutralize 那一行一起刪除。上線檢查只剩「已封存、沒網址、LiteLLM 沒金鑰」（其他連線本來就是這樣），再加下面的「LiteLLM 沒模型」。
- **OpenAI 相容後端一律稱 LiteLLM**：選項標籤「LiteLLM（OpenAI 相容）」（連線與呼叫紀錄）、欄位說明、表單與動作說明、manifest、zh_TW。**資料庫裡的值維持 `openai`**：它是 18.0.1.x 的值，改名會讓 1.8.x → 2.x 的搬移與回滾多一次轉換，所以只改標籤。
- **Hermes 專用的回覆處理拿掉**：`MEDIA:<路徑>` 換成「（AI 產生了檔案，但無法傳送。）」的過濾。它也會誤改任何後端的一般文字（例如「SOCIAL MEDIA: Facebook」被換成那句註記）。程式註解不再提 Hermes。
- **LiteLLM 一定要填模型**：LiteLLM 依 `model` 選部署，沒填時除非 proxy 另外設了預設模型，每次對話都會失敗，可是 18.0.2.0.0 的上線檢查與「測試連線」（只送 `GET /models`）都會通過。現在 `openai` 連線沒模型（空白也算）就是「未就緒」，原因「Set the model: LiteLLM picks the deployment by its name.」，`_search_readiness` 加同一條件；「測試連線」直接回失敗、不呼叫後端，表單上的按鈕也藏起來。私訊照舊不看上線檢查，請求照舊在沒模型時不送 `model`。
- **說明文字**不再拿 Live Chat、專案對話當「沒有私訊的助理在哪裡回覆」的例子。關掉「可以在 Discuss 私訊」的助理：本產品沒有任何模組會用它回覆（唯一用它的 Live Chat 橋接已移除，專案 AI、Live Chat AI 有自己的核心），所以欄位說明、表單提示、README 都直說它哪裡都不會回覆（只改文字，不改行為）。
- **Live Chat 橋接 `woow_ai_contact_livechat` 移除**（沒有站台安裝；它的 5 個 TestMigration 舊失敗一起消失）。`discuss.channel` 的掛鉤保留不動（核心的 handoff、暫停分支現在沒有模組會走到，也沒有測試，列為後續）。還裝著橋接的資料庫不能升級：`migrations/18.0.2.1.0/pre-migrate.py` 在橋接是 installed、to upgrade、to remove 時丟出 UserError，請先用舊映像解除安裝。不擋的話 Odoo 只記 ERROR、照樣升級，橋接的 view 留著卻沒有程式，AI 助理與 Live Chat 頻道的表單會打不開。
- **neutralize.sql**：第一段 `UPDATE woow_ai_connection` 包在 `to_regclass('woow_ai_connection')` 檢查裡（取自關閉的 PR #4 b8cd22c）。`odoo neutralize` 用同一個 cursor 依序跑所有已安裝模組的檔案、遇到第一個錯誤就停，所以還停在 18.0.1.x 的資料庫（例如還沒 `-u` 就先中性化的正式站副本）用 2.x 映像中性化會失敗（沙盒：2a16054 的檔案 exit 1 `relation "woow_ai_connection" does not exist`，新檔 exit 0）。
- **升級**（`migrations/18.0.2.1.0/post-migrate.py`：不改資料，只回報 Hermes 連線並重新載入翻譯）：18.0.2.0.0 標成 Hermes agent 的連線原樣保留（後端、有效、網址、金鑰、設定都不變），之後就是它那個後端的一般連線（通常是 LiteLLM；18.0.2.0.0 也允許管理員把 n8n 連線勾成 Hermes）；升級在 log 記一行 INFO `Hermes is not supported any more`，列出這些連線的編號與後端；任何升級路徑（包括 18.0.1.x，那時沒有標記）也一併列出後端網址主機名稱含「hermes」的連線，因為回覆不再過濾 `MEDIA:` 行（欄位刪掉後，這行是唯一的紀錄；log 等級高於 INFO 時不會寫出，要直接看連線清單的網址）。PaaS 上的 Hermes 用一般的 `paas-cs-…` 主機名稱，靠名稱找不到，所以另一行 INFO `possibly Hermes` 列出其餘設定方式跟 Hermes 一樣的 LiteLLM 連線（18.0.1.2.0 判斷 Hermes 的規則：沒模型，或文件只給連結）。兩個欄位由 Odoo 在 `-u` 結束時刪除（`_process_end` 刪掉欄位的 `ir.model.fields`，`unlink` 執行 `DROP COLUMN`；沙盒 log 是兩行 INFO「Deleting …ir.model.fields」）。私訊從來不看 Hermes 確認，所以照樣回覆；原本「未就緒」的未確認連線不再等確認：有模型的變成「可以使用」，沒模型的（Hermes 連線通常沒有）仍是「未就緒」，原因改成沒模型（只是顯示）。從 18.0.1.x 升級時沒有任何標記（18.0.2.0.0 才有這個欄位）。同一個腳本也用本模組附的 .po 覆蓋本模組自己的紀錄的現有翻譯（`_update_translations(filter_lang=已安裝的非英文語言, overwrite=True)`）：欄位標籤與說明、選項名稱、畫面、選單、動作、限制條件訊息。PaaS 映像的 Odoo 18.0-20250807 的 `ir_model.upsert_en` 只換掉 en_US、保留其他語言（較新的 Odoo 18 版本改成英文一變就丟掉其他語言，那時覆蓋只是多做一次），接著 Odoo 載入 .po 時又不覆蓋，所以英文改過的欄位標籤、說明、選項名稱會留著舊翻譯（沙盒：2.0.0 升級後繁中的後端選項仍是「OpenAI 相容（Hermes、LiteLLM）」，1.8.1 升級後助理表單仍有「AI 聯絡人」）；覆蓋後兩條路徑的畫面（表單、動作、現有欄位的標籤與說明、選項）都沒有提到 Hermes、Live Chat 或「AI 聯絡人」的繁中文字；為了回滾保留的 18.0.1.8.1 欄位紀錄是 noupdate、不在 .po 裡，保留舊文字，只在「技術 > 欄位」看得到。本模組 .po 也帶三個和核心共用的 ir.model 紀錄（聯絡人、使用者、討論群組；`woow_ai_contact.model_*` 的 xmlid 不是 noupdate），覆蓋會把它們換成 .po 的名稱，連管理員自己取的名稱也換掉。所以載入前先記下本模組和其他模組共用的紀錄（同一筆紀錄在別的模組也有 xmlid）的翻譯欄位，載入後原樣寫回：核心模型的名稱不變。.po 裡這三個名稱也和 Odoo 自己的翻譯相同（`discuss.channel` 原本是「討論頻道」，已改成 mail 的「討論群組」），以免有人用 `--i18n-overwrite` 載入 2.1.0 時改掉核心名稱。兩者都有測試把關。代價是管理員自己改過的本模組欄位標籤、說明、選項、畫面、選單、動作、限制條件訊息的翻譯，會被換回附帶的版本（noupdate 紀錄，例如兩個排程動作與機器人標籤，Odoo 不覆蓋，名稱不變；它們的繁中名稱已由 18.0.2.0.0 的搬移設好，沙盒兩條路徑都是「AI 助理：…」）。連線表單「檔案」分頁的說明也改寫到和舊句相似度低於 0.9，因為 view 的詞條會依 0.9 相似度把舊翻譯搬到新句。選擇保留而不是封存：沒有站台跑 18.0.2.0.0，而封存會讓還在用的私訊直接回錯誤訊息。後面還是 Hermes 的連線照樣回覆，但回覆不再過濾 `MEDIA:<路徑>`（會連同路徑原樣顯示），所以要盡快改接。
- **升級步驟**（沒有 SQL 步驟）：1. 資料庫與 filestore 快照；2. 有裝 `woow_ai_contact_livechat` 就先用舊映像解除安裝（沒有站台裝過；還裝著時 pre-migrate 擋下升級）；跑過已關閉的 PR #4 未發布程式的資料庫（版本號也是 18.0.2.1.0，Odoo 會當成同版不跑搬移；它的 `woow_ai_task` 讀 `is_hermes`、它的用量表多了 `surface_tab`）不能直接升級，先還原成 18.0.2.0.0 快照（只有沙盒）；3. 停掉服務這個資料庫的所有 Odoo 程序（網頁與 cron；舊程式會讀被刪的 Hermes 欄位）；4. 用新映像（本 repo 兩個模組同一個 commit）跑一次 `-u woow_ai_contact --stop-after-init`，portal 橋接跟著升級；5. 用新映像啟動網頁與 cron；6. 看 log 的兩種 INFO 行（`Hermes is not supported any more`、`possibly Hermes`），把列出的連線改接 LiteLLM 或 n8n，或封存；原本的 Hermes 連線改接 LiteLLM 時，文件改回 `file`、填模型，並在同一次儲存填入金鑰（換主機會清掉金鑰）。
- **回滾**（同樣沒有 SQL 步驟）：只能回到 `woow_ai_contact` 18.0.1.8.1 以後的映像。停掉網頁與 cron，換回前一版映像（整個 repo 用那一版），跑 `-u woow_ai_contact --stop-after-init`，再啟動；`-u` 失敗就還原快照。不要加 `--i18n-overwrite`：舊版 .po 會把核心 `discuss.channel` 的繁中名稱改成「討論頻道」，`-u all` 時還會覆蓋所有模組的翻譯（包括管理員改過的）。不能回到 18.0.1.8.0：它的 data.xml 用沒限定模型的 `<delete>` 刪程式碼是 `model._cron_recover_jobs()` 的排程，`im_livechat_ai` 同程式碼的補救排程也會被刪（18.0.1.8.1 起限定 `woow.ai.job`）；還在 18.0.1.8.0 的站台先升到 18.0.1.8.1。回到 18.0.2.0.0：兩個欄位重新建立，`is_hermes` 依主機名稱重新計算（含「hermes」的才勾，手動勾的不會回來），確認欄是空的，所以這些連線顯示「未就緒」直到再確認（只是顯示，私訊照樣回覆）；繁中的欄位標籤、說明、選項名稱維持 18.0.2.1.0 的用字（`upsert_en` 保留其他語言），18.0.2.0.0 之後改過的畫面文字變回 18.0.2.0.0 的用字（view 詞條相似度低於 0.9 不搬舊翻譯，接著 Odoo 載入 2.0.0 的 .po 補上）。回到 18.0.1.8.1：讀升級前留在每個助理上的舊欄位，升級後在連線上做的事都不在那裡：升級後才新增的助理沒有任何設定；連線換過／移除過金鑰、或被改到別條連線的助理，留著的金鑰已清掉（這兩種回滾後只會回錯誤訊息，要在助理上重新設定或封存，沙盒已驗證）；在連線上改過的網址、模型等，助理用的是留著的舊值。18.0.1.8.1 沒有「可以在 Discuss 私訊」（`_contacts_to_onboard` 只看群組與分享），關掉私訊的助理會再替可使用的人建置頂私訊：回滾前封存這些助理，或清空群組與分享對象；之後再升級時這個欄位重新建立，每個助理都是開的。之後再升級會再跑一次 18.0.2.0.0 的搬移：回滾的 `-u` 刪掉了 `woow_ai_contact.connection_id` 欄位，但連線與用量資料表留著（模型不在 1.8.1 的 registry，Odoo 不刪表），`_migrate_legacy_contacts` 選 `connection_id IS NULL` 的助理，所以每個助理再得到一條新連線；第一次升級建的連線還在，沒有助理、留著回滾前的金鑰：要「移除 API 金鑰」再封存（有用量紀錄就不能刪）。
- **沙盒驗證**：全部測試 288 項 0 失敗（woow_ai_contact 284＋portal 橋接 4）；1.8.1 → 2.1.0、2.0.0 → 2.1.0 兩條升級都 exit 0、log 沒有 WARNING／ERROR、資料不變、第二次 `-u` 不變、`im_livechat_ai` 的補救排程 id 與啟用狀態不變，`possibly Hermes` 列出一般主機上沒模型的連線；裝了繁中的資料庫兩條升級後，畫面上都沒有提到 Hermes、Live Chat 或「AI 聯絡人」的繁中文字，管理員自己取的核心模型名稱不變、本模組選單換回附帶的翻譯；裝著橋接時升級停下（exit 255，資料沒動），用舊映像解除安裝後升級 exit 0；回滾到 2.0.0 與 1.8.1 都 exit 0、私訊照樣回覆；回滾到 1.8.1 時關掉私訊的助理又自動建置頂私訊，之後再升級每個助理多一條連線（舊的沒有助理、留著金鑰，有用量的刪不掉，移除金鑰並封存可以）；回滾到 1.8.0 刪掉了 `im_livechat_ai` 的補救排程；回到 2.0.0 時改過的畫面文字是 2.0.0 的用字，加 `--i18n-overwrite` 則把 `discuss.channel` 改成「討論頻道」。

### 18.0.2.0.0：AI 連線與 AI 助理分層（2026-11-23 定案）

分兩層（11-23 原本是為了三種 AI 共用；11-24 起只屬於 discuss AI）：

- **AI 連線**（`woow.ai.connection`，新）：大腦在哪裡、怎麼呼叫。只有 `base.group_system` 有 ACL（讀寫建刪都只有系統管理員；其他群組沒有任何 ACL，所以不需要 record rule），執行時一律 sudo 讀。
- **AI 助理**（`woow.ai.contact`，原 AI 聯絡人）：人格與誰可以用；`connection_id`（必填、`ondelete='restrict'`、`groups='base.group_system'`）指向一條連線，多個助理可共用。
- **使用位置**：本 repo 只有 Discuss 私訊。`discuss.channel` 的掛鉤留給其他模組讓助理回答別的頻道（見「使用位置掛鉤」），本 repo 沒有模組這樣用。

`woow.ai.connection` 欄位：
| 欄位 | 說明 |
|---|---|
| `name`（必填）、`active`、`description` | |
| `backend_type`、`endpoint_url`、`api_key`／`api_key_set` | 從聯絡人搬來，規則不變：https（http 只給 localhost、`*.svc.cluster.local`）；金鑰只寫不讀，存在只用 SQL 存取的 `woow_ai_connection.api_key_secret`；換主機／類型（同一次寫入沒給新金鑰）自動清除 |
| `model`、`timeout_seconds`、`max_retries`、`openai_stream`、`document_mode`、`log_payload` | 從聯絡人搬來，預設與範圍不變 |
| `download_domains`、`max_download_mb` | **放在連線**：規則是「怎麼呼叫後端、怎麼處理它的回應」屬於連線，「人格與誰能用」屬於助理。回覆裡的檔案來自後端自己的檔案主機（推送 API 的檔案也是），所以白名單跟著連線 |
| `has_data_tools`、`has_memory` | 18.0.2.0.0～18.0.2.1.0：管理員宣告的能力，預設都勾。18.0.2.2.0 起不再使用（隱藏，保留一版） |
| `customer_safe` | 18.0.2.0.0～18.0.2.1.0：stored compute ＝ 沒有查資料工具且沒有記憶。18.0.2.2.0 起是一般欄位：LiteLLM 一律 True，n8n 由管理員勾選（見上面 18.0.2.2.0） |
| `readiness`、`readiness_reason` | 非 stored compute（有 `_search_readiness` 可下 domain）：`blocked` ＝ 已封存、沒網址、LiteLLM（`openai`）沒金鑰（18.0.2.1.0 起再加：沒模型）；否則 `ok`。18.0.2.1.0 以前只顯示與計算；18.0.2.2.0 起擋住回覆（不建立工作、不呼叫後端，見上面「上線檢查會擋」） |

「測試連線」沿用原邏輯（openai `GET /models`、n8n ping），連線表單與助理表單都有；從助理表單按時 ping 帶 `assistant`（18.0.2.2.0 起）、`contact`（與 18.0.1.x 相同，值一樣）＋ `connection`。

AI 助理新增 `discuss_direct_chat`（「可以在 Discuss 私訊」，預設 True）。關閉時：不自動建私訊（`_contacts_to_onboard` 多一個條件）、「開始對話」搜不到、`channel_get` 拒絕、portal `/my/ai` 不列且 `/my/ai/<id>/open` 404、推送 API 回 403 `direct_chat_disabled`、既有私訊取消置頂、在私訊裡發言只收到一次「這個 AI 助理不提供私訊。」、機器人聯絡人保持封存。`_user_allowed`（誰可以用：群組或分享）不變，私訊另外看 `_direct_chat_allowed`。**封存的機器人聯絡人**（Odoo 18 原始碼查證）：張貼時作者照設；`mail.message._author_to_store` 與 `discuss.channel.member._to_store` 都用 sudo 讀作者與成員，頭像用 `limited_field_access_token`，所以內部與 portal 成員都看得到名字與頭像；`_add_members`／`discuss.channel.member` 不檢查 active，可以當頻道成員（「輸入中」照常）；只有通知對象與 @ 提及建議排除未啟用的 partner。所以沿用「沒有私訊就封存機器人」的規則，並以測試證明綁到頻道後能發言、被讀到。

呼叫紀錄 `woow.ai.call.log` 新增 `connection_id`、`surface_type`、`scope_model`／`scope_res_id`（使用位置可填，例如專案）；30 天保留不變，`log_payload` 關閉時依連線清除內容。

**每月用量** `woow.ai.usage.month`（新，永久保存、只有系統管理員可讀、沒有人能用 ORM 改）：鍵＝（助理、連線、`scope_model`、`scope_res_id`、`surface_type`、月份＝UTC 當月第一天），值＝`replies_ok`、`replies_failed`、`prompt_tokens`、`completion_tokens`。在張貼回覆的同一交易裡用一句 SQL upsert（`ON CONFLICT` 對 COALESCE 唯一索引），失敗只記 log、不影響回覆。`replies_ok`＝後端的回覆已張貼；`replies_failed`＝使用者收到錯誤訊息（`_give_up`）；skip、被取代、暫停都不算。n8n 不回報 token，記 0。助理與連線 `ondelete='restrict'`（有用量就只能封存）。這是「回覆次數給人工開發票參考」，不是計費上限。

**使用位置掛鉤**（`discuss.channel`，都不帶參數，私訊預設值＝原行為）：
- `_woow_ai_surface_info()` → `{"type": "discuss"}`；其他模組回自己的 `type`（可加 `model`、`res_id` 等純量）。n8n 帶頂層 `surface`；openai 放在 `metadata` 的 `surface_<key>`（字串值，排在 `odoo_*` 身分前面，總數 16 個上限）。
- `_woow_ai_usage_scope()` → `(False, False)`；其他模組可回 `(模型, id)`。
- `_woow_ai_history_names()` → False。開啟時，人寫的每一輪前面加 `[<顯示名稱>] `（名字裡的 `[`、`]` 換成 `(`、`)`，空白合併，最多 80 字；沒有作者的 email 訊息只用寄件人的顯示名稱，絕不放信箱（定案 27）；橋接自己的前綴優先）。
- `_woow_ai_supersede_policy()` → `channel`（原行為：頻道最新的工作回答全部、較舊的跳過）或 `author`（只有同一作者較新的工作會取代較舊的；同頻道依時間先後回答，每個工作的上下文到它自己的訊息為止，再加上助理之後已經給別人的回覆（最多占歷史訊息數的一半，問題本身一定在裡面）；`context_message_id` 記成它自己的訊息；`_already_answered` 也只看同一作者；dispatcher 判斷到期時，最新一筆還在防抖或延後、但有別人較舊的問題已到期，就先處理那段對話）。頻道的 advisory lock 不變，同一頻道一次只回一則。
- `_woow_ai_requester(contact, message=None)`／`_woow_ai_identity(contact, message=None)`：傳入觸發訊息，發問者＝訊息作者（私訊裡就是那位使用者，跟以前一樣）；沒有訊息時退回「第一位不是機器人的成員」。錯誤訊息與回覆內註記的語言也跟著發問者。

**升級 18.0.1.8.1 → 18.0.2.0.0**（`migrations/18.0.2.0.0/post-migrate.py` → `woow.ai.connection._migrate_legacy_contacts()`）：
- 每個還沒有連線的聯絡人建一條連線（名稱 `<聯絡人名稱>（AI 連線）`，依管理員語言），欄位照搬（數值夾在合法範圍、`document_mode` 只收 file／link），**網址與金鑰用 SQL 從 `woow_ai_contact` 欄位直接複製到 `woow_ai_connection` 欄位**（不經 ORM、不進 Python 變數、不寫 log），再用 SQL 設 `connection_id`；舊呼叫紀錄補上 `connection_id`；名稱還是舊預設值的 noupdate 紀錄（兩個 cron、機器人標籤）改名。可重跑（只處理 `connection_id IS NULL`）。
- **舊欄位保留**（18.0.2.1.0 也還保留）：Odoo 18 在 `-u` 結束時（`ir.model.data._process_end`）會刪掉程式裡已移除欄位的 `ir.model.fields`，`ir.model.fields.unlink()` 會執行 `DROP COLUMN`（規格原以為不會；原始碼 `odoo/addons/base/models/ir_model.py` `_drop_column`／`_process_end` 已查證）。所以升級時把這些欄位（及 selection 值）的 reflection xmlid 設成 `noupdate`，`_process_end` 就跳過它們；`_check_removed_columns` 會自動拿掉舊欄位的 NOT NULL。之後的版本把它們改回 `noupdate = False`（或直接刪 `ir.model.fields`）就會正式刪欄位。
- `connection_id` 的 NOT NULL：`init_models` 時還有空值，套用失敗會排進 `post_constraint`，在 post／end 腳本之後的 `finalize_constraints` 才成功（log 會先出現一次 INFO「unable to set NOT NULL」）。
- 回滾：換回 18.0.1.8.1 映像再 `-u woow_ai_contact`，舊程式讀保留的舊欄位（沙盒實測：有 `-u` 與只換程式兩種都能回覆）。只換程式不 `-u` 時，新建聯絡人會撞到 `connection_id` NOT NULL，所以回滾請 `-u`。在連線上換掉或移除金鑰、或把助理改到別的連線時，舊欄位裡那份金鑰也一起清掉（舊金鑰不留在資料庫）。版本早於 18.0.1.2.0 的資料庫（沒有 `document_mode` 欄）直接升級時，18.0.1.2.0／18.0.1.4.0 的舊腳本會跳過，由這次的搬移套用同樣規則。
- 測試複本：`data/neutralize.sql`（Odoo 18 的 neutralize 機制，`odoo-bin neutralize` 會執行）清空所有連線的網址與金鑰並封存（18.0.2.1.0 起先檢查連線資料表在不在）；有舊欄位時也清掉 `woow_ai_contact.api_key_secret`、`endpoint_url`。封存的連線不呼叫後端（使用者收到錯誤訊息）。


### `woow.ai.contact`（AI 助理，原 AI 聯絡人）
18.0.2.0.0 起，下表的 `backend_type`、`endpoint_url`、`api_key`、`model`、`timeout_seconds`、`openai_stream`、`max_retries`、`document_mode`、`download_domains`、`max_download_mb`、`log_payload` 都在 `woow.ai.connection`（規則不變）；助理新增 `connection_id` 與 `discuss_direct_chat`。

| 欄位 | 說明 | 可見 |
|---|---|---|
| `name`、`image_1920`、`description` | 顯示用；`partner_id` 同步名稱與頭像 | 有權使用者 |
| `partner_id` | 機器人 partner（建立時自動產生，無 user，標籤「AI Contact」）。`active`＝AI 聯絡人有效**且** `allowed_group_ids` 不是空的；AI 聯絡人封存，或群組清空（18.0.2.1.0 起沒有模組會用這種助理回覆），partner 就保持封存，一般「開始對話」搜尋找不到 | 有權使用者 |
| `active`、`sequence` | | |
| `allowed_group_ids` | 可使用的群組；預設 `base.group_user`（18.0.1.5.0 起，QA C）。加 `base.group_portal`＝所有 portal 用戶都能用（`portal_open_to_all` 計算欄位，表單顯示警告）。**群組空且沒有分享對象＝不能私訊**（不自動建私訊、「開始對話」搜不到、portal、推送都不列；18.0.2.1.0 起本產品沒有模組會用這種助理回覆） | 系統管理員 |
| `shared_user_ids` | 18.0.1.8.0（定案 45：分享給個別 portal 用戶，不要全部預設開放）。可使用者＝在 `allowed_group_ids` **或**在這裡。`write`／`create` 時：新加入的人立即 `_get_or_create_chat`（建私訊＋招呼語，或把取消置頂的重新置頂）；群組或分享變動後 `_hide_chats_without_access()` 把不再有權的人的私訊取消置頂（`unpin_dt` 設成最後活動之後 1 秒，因為 Odoo `is_pinned` 用 `>=` 比到秒；並送 `discuss.channel/unpin` 給對方已開的畫面）。封存不算失去權限（走封存通知）。record rule 也改成「群組有交集 **或** 在 `shared_user_ids`」 | 系統管理員 |
| `backend_type` | `openai`（LiteLLM，畫面顯示「LiteLLM（OpenAI 相容）」）或 `n8n` | 系統管理員 |
| `endpoint_url` | openai：base URL（…/v1）；n8n：webhook 完整網址 | 系統管理員 |
| `api_key` | 只寫不讀：非儲存 compute／inverse 欄位，實際值存在只用 SQL 存取的欄 `woow_ai_contact.api_key_secret`（不是 ORM 欄位，任何 read／export／表單都拿不到）；另有 `api_key_set` 顯示是否已設定。**端點換到另一台伺服器（scheme／主機／埠不同，或清空）或換後端類型、同一次寫入又沒給新金鑰 → 已存的金鑰自動移除**（不會把公司 LiteLLM 金鑰送到新主機，也不會把 n8n 簽章金鑰當 Bearer 送出；原本沒網址、之後才填的不算，給搬移用）；表單沒有金鑰時顯示提示。openai：Bearer 金鑰；**n8n：HMAC 簽章金鑰，表單標籤「簽章金鑰」，永遠不送出** | 系統管理員 |
| `model` | LiteLLM 用；空白就不送（18.0.2.1.0 起沒模型的 LiteLLM 連線是「未就緒」、測試連線不通過） | 系統管理員 |
| `system_prompt` | 可空；空白＝完全交給後端角色 | 系統管理員 |
| `max_history` | 預設 50，1–200（同 `im_livechat_ai`） | 系統管理員 |
| `timeout_seconds` | 預設 300（5–3600）；整個回覆的總時限（串流時另有 30 秒空閒逾時） | 系統管理員 |
| `openai_stream` | 預設 True；openai 型要求 SSE 串流（定案 21） | 系統管理員 |
| `max_retries` | 預設 1，0–2；只對連線失敗、HTTP 429、503（定案 26） | 系統管理員 |
| `welcome_message`、`error_message` | 第一次開對話的招呼語、失敗時的回覆 | 系統管理員 |
| `document_mode` | 18.0.1.2.0 起；openai 型的使用者文件怎麼給模型：`file`（預設，每個文件原檔以 OpenAI `file` 內容送出、帶自己的類型，Odoo 不讀也不轉換）、`link`（只給簽名網址，給不收檔案內容、回 400 的模型）。18.0.1.4.0（定案 39）拿掉 `text`（Odoo 擷取文字）與 `tools/documents.py`，升級時 `text`→`link`；細節與上限見 PROTOCOL.md「Documents」 | 系統管理員 |
| `download_domains` | AI 回覆中可下載成附件的網域白名單（每行一個，精確主機名或 `*.example.com`） | 系統管理員 |
| `max_download_mb` | 預設 20 | 系統管理員 |
| `push_key_hash`、`push_key_hint` | 推送 API 金鑰（只存 sha256；「產生推送金鑰」按鈕只顯示一次） | 系統管理員 |
| `onboarded_user_ids` | 18.0.1.3.0 起；已自動建過（或找到過）私訊的使用者（表 `woow_ai_contact_onboarded_user_rel`，主鍵 contact＋user）。不在清單內、又有權使用的使用者，下次打開討論／portal 首頁時才自動建私訊 | 系統管理員 |
| `log_payload` | 預設 False；開了才在呼叫紀錄存請求／回應內容（除錯用，會提示隱私） | 系統管理員 |

### `woow.ai.job`（回覆工作）
沿用 `im_livechat_ai` 1.1.0 C 包的設計並一般化；**定案 29（18.0.1.1.0）起，等 AI 回覆的工作移出 HTTP 網頁程序**：
- 使用者訊息與 job 在同一交易建立（pending，`run_after`＝debounce 1.5 秒後）；HTTP 請求只做 `ir.cron._trigger()`（呼叫時間＝現在：Odoo 在 commit 後送 `NOTIFY cron_trigger`，閒置的 cron worker／cron thread 立刻醒來；未來時間的 trigger 不送 NOTIFY，最慢要等 cron 的 60 秒輪詢，所以 debounce 由 dispatcher 依 `run_after` 自己等）。**HTTP 程序不再起任何執行緒**。
- 排程動作「AI Contacts: Run AI Replies」（`ir_cron_run_ai_jobs`，每 1 分鐘，priority 1；原本 2 分鐘的復原 cron 併入，18.0.1.0.0 的 `ir_cron_recover_ai_jobs` 在升級時刪除）的回呼 `_cron_run_jobs` 是 dispatcher（`tools/dispatcher.py`，不含 Odoo 的純 Python，單元測試）：
  - 抓到期的對話（`_dispatch_candidates`：每個頻道取最新一筆 pending 或「running 超過 60 秒」的 job；到期＝`run_after` 已到；channel 的 advisory lock 有人握著＝主人還活著，不碰），每段對話一條執行緒、各自的 READ COMMITTED cursor，**在 cron 程序內**跑（`_channel_worker`：最新那筆先跑，舊的被 supersede；跑完再看同頻道有沒有新到期的，**但只在接單時窗還開著、伺服器沒在關閉時才接下一筆**，否則留給下一趟，由這趟結束時的 retrigger 接手）。
  - **被別的程序鎖住的對話不算「等一下就到期」**：只有 `run_after` 還沒到的 job（debounce、`_defer`）會讓 dispatcher 留在這一趟等；鎖住的對話由鎖的主人自己接續（備援模式的執行緒、另一個 dispatcher 都會 chain），每分鐘的 cron 是保底。以前鎖住會回報「5 秒後到期」，整趟預算期間每 2 秒空查一次。
  - **公平分配**：同時處理數依 AI 聯絡人輪流分配（目前執行中最少的聯絡人先、同聯絡人內最舊的先）；有兩個以上啟用中的 AI 聯絡人、且同時處理數 ≥ 2 時，同一個聯絡人不會占走最後一個空位（慢的後端不會把其他聯絡人全部擋住）。只有一個 AI 聯絡人時不保留。
  - 同時最多 `woow_ai_contact.max_concurrency`（預設 4，上限 16）段對話；另依本程序連線池剩餘連線限制：每段回覆只握一條 cursor，「輸入中」改由全程序共用的一條執行緒（`_TypingHub`，每 20 秒一條短 cursor 刷新所有進行中的回覆），所以上限是「剩餘連線 − 2」（一條給 dispatcher 查詢、一條給輸入中）。cron pod 的 `db_maxconn` 至少要「同時處理數＋cron 自己用的 3 條（LISTEN、cron_cr、回呼的 cursor）＋2」。
  - 回覆進行中每 2 秒查一次有沒有新的到期對話（一個查詢；實測 150 秒回覆 79 次＝約 0.5 次／秒）；沒有執行中、但 20 秒內有 job 會到期（debounce、延後的 job）就等它，不然結束。不用 LISTEN（多佔一條連線，平台 cron pod 連線很少）。查詢失敗（連線池滿、DB failover）只記 log、當作沒有工作，不讓 cron 失敗（失敗會讓 `failure_count` 增加、這個排程被排到所有排程後面）。
  - 單段對話的 unit 丟例外（或剛跑完的 job 仍到期＝它當掉了）時，那段對話退避 5 秒、連續失敗加倍（最多 60 秒），不會忙迴圈（審查實測舊版 3 秒 17321 次）。
  - 時間預算（接單時窗）：`limit_time_real_cron`（prefork：`-1`＝`limit_time_real`、`0`＝不限；threaded：>0 才用，否則 `limit_time_real`）減去本趟已用的時間、減最長逾時與 60 秒餘裕，最多 300 秒。已用時間：threaded 用 cron thread 的 `start_time`（同一 db 前面跑的排程也算進去）；prefork 量「WorkerCron 上次回報看門狗到現在」：模組載入時把 `PreforkServer.pipe_ping` 包一層只記時間（原樣轉呼叫），所以閒置等待和同一輪排在前面的排程（例如 Email Queue）都算進去；這個 worker 還沒在載入後回報過（registry 剛載入的第一趟）時，用 70 秒＋載入以來的時間。預算用完就不再接新的（unit 內也不再接續）、**等執行中的全部 join 完**、有剩餘工作就再 `_trigger()` 自己後返回。所以一趟最長＝接單時窗＋最長逾時＋60 秒，cron worker 只會在兩趟之間回收（`limit_request`、記憶體、`limit_time_worker_cron` 都是在 `process_work` 之後才檢查），不會帶著進行中的 AI 呼叫被回收。
  - **共用的 cron worker**（cron 程序的 `max_cron_threads` ≤ 1，或同一個 cron 程序服務多個 db：`--database` 有多個、threaded 已載入多個 registry、prefork 沒指定 db 時 `list_dbs` 有多個）：一趟期間這個 worker 不能跑其他排程、也不能換別的 db（Odoo 18：prefork 一次 `process_work` 只處理一個 db、threaded 的 cron thread 依序跑所有 registry），所以接單時窗降到 60 秒、閒置等待降到 5 秒（`_defer` 15 秒的 job 改由到期時間的 trigger 接手，最慢要等 cron 的 60 秒輪詢）。一趟上限變成 60＋最長逾時＋60 秒。表單會顯示警告；建議 `max_cron_threads` ≥ 2，並且每個有 AI 聯絡人的 db 各有自己的 cron 程序。
  - **伺服器關閉**：每次醒來檢查 SIGINT handler 綁定的物件——threaded 的 `ThreadedServer.quit_signals_received > 0`、prefork worker 的 `alive == False`（master 送 SIGINT）——為真就不再接新工作，也不再接續，只等執行中的。prefork 的 master 優雅關閉最多等 `limit_time_real` 秒才送 SIGTERM；threaded 的 `stop()` 只等非 daemon 執行緒 1 秒就關閉連線池，所以 threaded 關閉時進行中的回覆仍會被切斷（job 留在 running，重啟後 60 秒被復原、後端會再被呼叫一次），只是不會再多接新的。
  - 鎖忙的對話（別的程序在處理）不碰；unit 剛好搶輸鎖（BUSY）時 5 秒後再試；job 可以 `_defer(秒數, 原因)` 延後自己，dispatcher 在閒置等待內就同一趟等它，並在到期時間 `_trigger` 一次當備援（以前要等 2 分鐘的復原 cron）。
  - 同一個 cron 不會兩個 worker 同時跑（ir.cron 的 `FOR NO KEY UPDATE SKIP LOCKED`）；跨程序（備援模式的執行緒、另一個 dispatcher）靠每個頻道的 advisory lock：拿不到就不跑，拿到後重讀狀態（READ COMMITTED），已 done 的不會再呼叫後端。「Run Manually」從網頁按下時只 `_trigger`，不在網頁程序等回覆。
  - 回呼開始時先 commit 回呼自己的交易（job_cr），等回覆期間它不留 snapshot。**Odoo 的 cron_cr 沒辦法提早 commit**：整趟都是 idle in transaction，保留 REPEATABLE READ snapshot（VACUUM 清不掉這段期間的 dead tuple），並用 `FOR NO KEY UPDATE` 鎖住這個排程的 ir_cron 列；所以一趟期間在表單修改／停用這個排程、按「Run Manually」、解除安裝本模組都會得到「This cron task is currently being executed」，要等這趟結束。這是 Odoo 長時間 cron 本來的行為，只能靠縮短一趟（時窗後不接續、共用 worker 的短時窗）控制。
- **模式**（`_job_runner`，每個資料庫快取 60 秒，改變時記一次 log，AI 聯絡人表單「回覆處理方式」顯示）：系統參數 `woow_ai_contact.job_runner` = `auto`（預設）／`cron`／`thread`。auto：有 cron 執行者**且** cron 時限 ≥ 最長逾時＋60 秒（prefork 再＋70 秒）→ `cron`；否則 `thread`（備援：commit 後在建立 job 的程序起非 daemon 執行緒，就是 18.0.1.0.0 的做法，cron 只做復原、交給執行緒後立刻返回）。強制 `cron` 但時限不夠時表單警告（長回覆會在 cron worker 被看門狗砍掉時中斷並重跑）。
  - 本程序 `max_cron_threads` > 0（且不是 `--stop-after-init`／測試）：用本程序的設定判斷。
  - 本程序沒有 cron thread（例如平台 web pod `max_cron_threads = 0`、cron 在獨立 pod）：**用 cron 程序回報的設定判斷，不用本程序的**。cron 程序每趟開始、以及一趟進行中每 60 秒（在 dispatcher 的查詢裡），把自己的伺服器型態（prefork／threaded）、實際套用的 cron 時限、cron thread 數、服務的 db 數寫進系統參數 `woow_ai_contact.dispatcher_state`（JSON，用 SQL upsert，不清 ormcache；解除安裝時刪除）。10 分鐘內有回報＝有 cron 執行者，依它回報的型態與時限算 `required` 與是否夠用；沒有回報（全新安裝第一趟之前、cron 停了）→ 備援。以前用 `ir_cron.lastcall`，它要等一趟結束才更新，一趟超過 10 分鐘就會在中途被判斷成沒有 cron；而且 web pod 用自己的 prefork／`limit_time_real_cron` 算，同一份設定兩邊結論不同（審查實測 cron pod 判 cron、web pod 判 thread）。
- **部署注意**：PaaS 租戶 chart 預設 `workers = 2`、`limit_time_real = 120`、`limit_time_real_cron = -1`（＝120 秒），不夠 300 秒逾時 → auto 會留在備援模式（行為與 18.0.1.0.0 相同，不會更差）。要用排程模式須把 `limitTimeRealCron` 設到至少 430（建議 600）；平台 cron pod（threaded、`limit_time_real_cron = 1800`）已足夠。
- 每個 `discuss.channel` 一把 PostgreSQL advisory lock；同頻道只處理最新一筆（較舊的 skipped），最新那筆帶完整歷史。
- 每筆最多 3 次；超過 30 分鐘放棄；處理中當掉（還沒 claim 就例外）的 job 60 秒後才再試，不會被同一趟一直撿起來。
- 呼叫後端前與張貼前都再檢查一次（是否有更新的 job、使用位置是否暫停）。
- 欄位：`channel_id`、`contact_id`、`message_id`（觸發訊息）、`kind`（reply／handoff）、`state`、`run_count`、`run_after`、`error`、`reply_message_id`。
- 預設訊息（錯誤、回覆內註記、無權限）的語言：身分語言沒安裝時退回目前語言或 en_US（`woow.ai.contact._installed_lang`；以前會丟「Invalid language code」讓 `_give_up` 中斷、job 卡在 running）。
- 查詢數（沙盒實測，`sbx/live/measure_queries.py`）：建歷史＋組請求與歷史長度無關（約 12 個查詢）；整筆 job（openai，每則 2 個附件）4 則 83→76、20 則 122→75（附件的 prefetch 在 commit 清快取後失效，改成整段上下文共用一組 id）；張貼回覆 3 個檔案 32→30（附件一次 create）。系統參數（`database.uuid`／`secret`、`web.base.url`）本來就是 ormcache，每個 job 0 查詢。

### `woow.ai.call.log`（呼叫紀錄，只有系統管理員可讀）
`contact_id`、`channel_id`、`job_id`、`backend_type`、`status`（ok／http_error／timeout／invalid_response／error）、`http_status`、`duration_ms`、`prompt_tokens`／`completion_tokens`／`total_tokens`（openai 回應的 `usage`，沒有就是 0）、`error`（截斷；內嵌圖被拒也記在這裡，狀態仍是 ok）、`request_payload`／`response_payload`（只有 `log_payload` 開時才存，data URI 與 base64 只留長度）。每日清除 30 天前的紀錄。

## 觸發

`discuss.channel` 覆寫張貼後的鉤子（與 `im_livechat_ai` 相同位置 `_notify_thread`，或 `message_post` 後）：
- `channel_type == 'chat'`，成員中有一位是 AI 聯絡人的 `partner_id`，作者不是該機器人 partner；
- 作者的 user 屬於 `allowed_group_ids`（否則回一句「您沒有使用這個 AI 聯絡人的權限」，不呼叫後端）；
- AI 聯絡人已封存時（18.0.1.5.0 起，QA C）：私訊裡有人寫訊息，機器人每段對話張貼一次固定訊息「這個 AI 聯絡人已停用。」（依作者語言翻譯，不呼叫後端，`discuss.channel.woow_ai_inactive_notice_sent`；聯絡人恢復有效時清掉，再封存會再提示一次）；
- `message_type == 'comment'`，有文字或附件。
- 建 job（kind=reply）。

「輸入中」：job 開始呼叫後端時，機器人成員 `discuss.channel.member._notify_typing(True)`，結束（成功或失敗）時 `False`；長時間呼叫每 20 秒重送一次 True（前端約 60 秒會自動清除）。

## 後端協定

兩種後端都送同樣的上下文：系統提示詞（可空，`discuss.channel._woow_ai_system_prompt(contact, history)`，預設＝`contact.system_prompt`）＋最近 `max_history` 則（同 livechat：使用者→user，機器人→assistant；每則文字上限 16,000 字，超過截斷並加「…[truncated]」），另附固定 `session_id = "woow-ai-<db uuid 前 8 碼>-<channel_id>"`（定案 22，不用冒號），後端想自己做長期記憶可用。

身分（不代登入）：`discuss.channel._woow_ai_identity(contact)`，預設＝`contact._identity(_woow_ai_requester(contact))`：`user_id`、`partner_id`、`name`、`email`、`lang`、`tz`、`is_portal`、`company_id`（橋接可加 `is_guest`、`guest_id`、`visitor_key`）。n8n 的 `user` 照帶全部；openai 型在 system 訊息加一段模型看得到的身分區塊（姓名、語言、時區、帳號種類、user_id／partner_id，**不含 email**，定案 27），`metadata` 照帶（含 email）。預設訊息（錯誤、拒絕、回覆內註記）的語言也取自這裡的 `lang`。

逾時與重試（兩種後端共用）：連線 10 秒；openai 串流時 30 秒沒收到任何位元組就失敗，另外整個回覆不超過 `timeout_seconds`（requests 的 read timeout 只算單次讀取，所以總時限自己檢查）；非串流的讀取逾時＝`timeout_seconds`；n8n＝`min(timeout_seconds, 90)`（同 im_livechat_ai 18.0.1.2.0，Cloudflare 約 100 秒會切）。`max_retries`（0–2，預設 1）只對連線失敗、HTTP 429、503，退避 3 秒、10 秒，總時間不超過 `timeout_seconds`；讀取逾時、502、504、524 與其他回應一律不重送（後端的工具可能已經執行一半，定案 26）。

**Cloudflare 100 秒**：經對外網址的請求約 100 秒沒有位元組會被回 524。對策（定案 21）：LiteLLM 預設串流（持續送 token）；n8n 長流程先回 `{"skip": true}` 再用推送 API 回覆，或在 NetworkPolicy 允許時改走叢集內 `*.svc.cluster.local`。

### openai（LiteLLM）
```
POST {endpoint_url}/chat/completions
Authorization: Bearer {api_key}
Accept: text/event-stream                 # 串流時
{
  "model": "{model}",            # 空白則不送
  "messages": [{"role": "system", "content": "<提示詞>\n\n<身分區塊>"}, ...],
  "user": "{session_id}",
  "metadata": {"session_id": "...", "odoo_user_id": "7", "odoo_email": "...", ...},   # 全部字串值、最多 16 鍵
  "stream": true                 # openai_stream 開時
}
```
- **messages 正規化**：一定以 user 開頭、以 user 結尾（有些伺服器把最後一項當這次的輸入；Anthropic 類模型會把尾端 assistant 當預填續寫）。第一則 user 之前的 assistant（歡迎訊息）丟掉；最後一則 user 之後的 assistant（推送、拒絕、錯誤訊息）移到它前面；若因此變成 assistant 開頭（只有一則 user），把那幾則包成一則 user 前言「[Messages you (the assistant) sent before this user message]」。
- 歷史中的使用者附件：圖片（每張 ≤5 MB，**內嵌前用 `guess_mimetype(raw)` 再確認**是 image/png|jpeg|gif|webp，不信上傳時的 mimetype）只在**最近 3 則**使用者訊息內嵌為 `image_url` data URI，從最新的開始，**每次請求最多 4 張、data URI 總長約 7 MB**（讓請求維持在 10 MB 以下；不然一則訊息傳 10 張，之後每次請求都會失敗直到滑出最近 3 則）。其餘附件、超出上限的圖片改成文字行 `[附件] 檔名（類型，大小）：簽名網址`。
- 文件（18.0.1.2.0 真 LLM 驗收發現模型不會開簽名網址；18.0.1.4.0 定案 39 改成原檔直送）：`file` 模式在最近 5 則使用者訊息內，從最新的開始，最多 5 個文件（PDF、docx、xlsx／xlsm、xls、csv、tsv、txt、md、json），每個 ≤4 MB、和圖片共用約 7 MB 的 data URI 額度（圖片先），原檔以 `{"type": "file", "file": {"filename", "file_data": "data:<類型>;base64,…"}}` 送出；類型看內容（`media.document_mimetype`，檔名只用來分辨 zip／純文字的同類），HTML／SVG／XML／JS 永遠不當檔案送。放不下、太大、太多或太舊時加一行 `[附件說明]` 並保留簽名網址。公司 LiteLLM 實測 PDF／xlsx／docx 都讀得到；模型不收檔案內容（回 400）時用 `link`。只讀附件時用單筆 prefetch 讀 `raw`（`raw` 是 compute 欄位，經整段上下文共用的 prefetch 讀會把所有附件的檔案都讀進來）。
- 回覆：串流（`text/event-stream`）時略過 `:` 開頭的行（keepalive）與 `event:` 不是預設 message 的事件（如工具進度事件），累積 `delta.content`、忽略 `reasoning_content`，讀到 `[DONE]` 結束；沒有 `[DONE]` 也沒有 `finish_reason` 就斷了 → invalid_response；chunk 帶 `error` → invalid_response。後端不理 `stream` 而回 JSON 也接受。非串流取 `choices[0].message.content`（字串，或 content parts 中的 text）。`usage` 記進呼叫紀錄（串流時送 `stream_options: {"include_usage": true}`，LiteLLM 才會在最後一塊附上用量）。
- 不送 `tools`；工具全部由後端自己處理（例如 n8n 流程接 Odoo MCP）。`user`、`metadata` 不會進到模型的提示詞，身分只能靠 system 區塊。

### n8n（webhook，同步回應）
定案 38（11-01）：格式與 L1 `im_livechat_ai` 18.0.1.2.0 完全相同，同一個 n8n 工作流程兩邊都能用（含既有的公開 Chat Trigger，例如智居顧問）。
```
POST {endpoint_url}
X-Woow-Timestamp: <unix>           # 只有設了簽章金鑰才送這兩個 header；
X-Woow-Signature: sha256=<hex HMAC-SHA256(api_key, "<timestamp>.<raw body>")>   # 金鑰留空＝不簽章
                                   # 不送 Authorization（P0：n8n Executions 會存 headers）
{
  "event": "message",
  "session_id": "...",
  "action": "sendMessage",          # n8n Chat Trigger 讀的三個欄位（值同 session_id、message.text）
  "sessionId": "...",
  "chatInput": "...",
  "contact": {"id": 3, "name": "產品顧問"},
  "user": {...},
  "channel": {"id": 42, "type": "chat"},
  "system_prompt": "...",
  "message": {"id": 991, "text": "...", "attachments": [ATT, ...]},
  "history": [{"role": "user|assistant", "text": "...", "attachments": [ATT]}]
}
ATT = {"id": 12, "name": "報價.xlsx", "mimetype": "...", "size": 12345,
       "url": "https://<odoo>/woow_ai/attachment/12/<token>", "expires_at": "<ISO8601>"}
```
回應（HTTP 200，JSON）：
```
{"reply": {"text": "markdown 文字", "attachments": [{"name": "...", "mimetype": "...", "data_base64": "..."} | {"name": "...", "url": "https://..."}]}}
或 {"replies": [ {同上}, ... ]}      # 多則
或 {"skip": true}                   # 不回覆
或 {"output": "markdown 文字"}       # n8n AI Agent／Chat Trigger 的預設回覆，一則（只有文字）
```
也接受 n8n 的 item 陣列 `[{...}]`（取第一個）。同時有多個時依序取 `skip`、`replies`、`reply`、`output`。`handoff`（Live Chat AI 的欄位）在這裡不轉人工，但和 Live Chat AI 一樣會取消 `skip`：同一個回答的文字照樣張貼，沒有文字就是空回答（使用者收到錯誤訊息，回覆工作失敗 `empty reply`）。
`url` 型附件同樣受白名單與大小限制。

- 簽章是對**實際送出的原始 body 位元組**算的（Odoo 送出的就是簽的那份），n8n 要開 Webhook 的 Raw Body 驗原始位元組；時間窗 **300 秒**；驗簽失敗回非 200（Odoo 記 http_error 並貼出 error_message）。AI Agent 失敗也要回非 200，不要回 200 加道歉文字（呼叫紀錄才看得到失敗）。
- 「測試連線」送 `{"event": "ping", "contact": {...}, "action": "loadPreviousSession", "sessionId": "woow-ai-ping-<id>"}`（有密鑰才簽章），回任何 200 都算成功；Chat Trigger 自己回 loadPreviousSession、不會跑 agent；n8n 範例對非 message 事件回 `{"skip": true}`。
- 金鑰：`api_key`（Odoo→n8n 簽章，選填）和推送金鑰（n8n→Odoo Bearer）是兩把不同的金鑰。n8n 聯絡人沒有簽章金鑰也能用（表單顯示提示、測試連線照常可按）；openai 型仍必須有 API 金鑰。
- Chat Trigger 的限制：流程用 `sessionId` 自己記憶，不看 Odoo 的 `history`／`system_prompt`／`events`，也驗不了來源；使用者的圖片／檔案只在 `message.attachments`（簽名網址），流程要用得自己下載（PROTOCOL.md「n8n Chat Trigger」一節）。

## 回覆呈現（兩種後端共用）

1. 文字當 markdown 子集轉成安全 HTML：段落、換行、粗體、斜體、刪除線、行內程式碼、程式碼區塊、標題（h3–h5）、清單（可巢狀）、引言與分隔線、連結（只允許 http/https/mailto，裸網址自動連結）、**GFM 表格**（轉 `<table class="table table-sm table-bordered">`）。先跳脫再組標籤，最後 `html_sanitize`。不用外部套件。先移除 `<think>…</think>`、`<thinking>…</thinking>`（含未閉合的開頭，以及只有結尾標籤的推理）與 `<|eot_id|>` 這類特殊 token（`<\|[a-z0-9_]{1,40}\|>`）。引言／分隔線輸出成有樣式的 `div`：`<blockquote>`、`<hr>` 會被 Odoo 標成郵件引文（`data-o-mail-quote`），Discuss 會把它摺疊起來。
   連結網域鉤子：`markdown_to_html(text, link_hosts=None)`；None＝維持現狀，有清單時只有主機在清單內的 http(s) 連結輸出 `<a>`，其餘只留文字。`discuss.channel._woow_ai_link_hosts(contact)` 預設 None（面對匿名訪客的使用位置可回傳自己網站的網域，防提示注入釣魚）。`_prepare_reply(reply, channel=None)`、`_post_text`、`_post_prepared` 都帶 channel；推送 API 在建好 chat 之前就整理回覆，走預設值。
2. markdown 圖片 `![alt](url)` 與看起來是檔案的連結（副檔名 png/jpg/jpeg/gif/webp/mp4/webm/mov/pdf/xlsx/xls/csv/docx/pptx/zip）：網域在白名單內 → 下載（https；純 http 只限白名單內的內網主機 localhost／`*.svc.cluster.local`；不跟隨轉址到白名單外、串流計量、超過 `max_download_mb` 就停）存成 `ir.attachment` 掛在回覆訊息上，文字中那段換成檔名；不在白名單 → 保留成連結。
   **data URI**（定案 24）：文字中的 `![alt](data:image/(png|jpeg|gif|webp);base64,…)` 與裸 `data:image/…` 不經網域白名單（不連網），解碼後受 `max_download_mb` 限制、用實際內容確認是那四種圖片，存成附件（檔名 `<alt>.png` 或 `image-N.png`）並從文字移除；被拒的或其他 `data:` 型別換成一句「（回覆中的一張圖片無法附加。）」並記在呼叫紀錄 error。
   **MEDIA 文字**：18.0.2.1.0 起照原樣張貼（以前把 `MEDIA:<path>` 換成註記，是 Hermes 專用的處理，也會誤改一般文字）。
   每則回覆最多 10 個檔案（以上各種合計）。
3. 附件 mimetype 以實際內容判斷（`odoo.tools.mimetypes.guess_mimetype`；沙盒映像有 python-magic），不信後端宣稱的類型。危險類型用**精確清單**改成 `application/octet-stream`：`text/html`、`application/xhtml+xml`、`image/svg+xml`、`text/xml`、`application/xml`、所有 `+xml` 結尾、javascript／ecmascript。不用子字串比對 `xml`（否則 xlsx／docx／pptx 的 OOXML 類型會被誤殺）。
4. 機器人以 `author_id = contact.partner_id`、`message_type='comment'`、`subtype mail.mt_comment` 張貼；`body_is_html` 由 `Markup` 處理。

## 使用者附件的簽名網址

`GET /woow_ai/attachment/<int:id>/<token>`，`auth='public'`：
- `token = <exp>.<hex HMAC-SHA256(database.secret, "woow_ai|<id>|<checksum>|<exp>")>`，有效 1 小時；
- 只簽發「該私訊頻道內的訊息附件」；驗章通過才 sudo 串流檔案（`ir.binary`），`Content-Disposition: attachment`，`X-Content-Type-Options: nosniff`。

## 推送 API（主動發訊）

```
POST /woow_ai/v1/push           auth='none', csrf=False, type='http'（JSON body）
Authorization: Bearer <push key>      # 對應到某個 AI 聯絡人
{"to": {"user_id": 7} | {"partner_id": 15} | {"email": "a@b.c"},
 "text": "markdown", "attachments": [同 n8n 回應格式]}
→ 200 {"ok": true, "channel_id": 42, "message_id": 1001}
  401 invalid_key；404 user_not_found；403 not_allowed；
  400 invalid_json／invalid_body／too_large／empty_message／invalid_recipient／ambiguous_recipient
```
- 找或建該使用者與 AI 的私訊頻道，以機器人身分張貼（同上呈現規則）。
- 金鑰以常數時間比對 sha256。不限速（負責人定案：不限用量）。
- `email` 是精確、不分大小寫的比對（`=ilike` 前先跳脫 `\`、`%`、`_`，地址裡的底線不是萬用字元）。
- 實作補充：`auth='none'` 的路由在 Odoo 18 預設用唯讀 cursor，所以明確設 `readonly=False`；資料庫必須能由網域判斷（單一資料庫或 dbfilter，PaaS 租戶即是）。收件人必須是有效使用者（只有 partner、沒有 user → 404）；`email` 對到多個使用者 → 400 `ambiguous_recipient`。推送也寫一筆呼叫紀錄（`backend_type = push`，不存內容）。推送不會觸發 AI 回覆。

## 入口

- **後台：像 OdooBot（定案 30–35，18.0.1.3.0）**。手機版 Discuss 是底部分頁（郵箱／聊天／群組／線上客服），沒有側欄，原本的側欄區塊「AI 聯絡人」在手機上看不到，所以拿掉（連同 `/woow_ai/contacts`、`/woow_ai/open` 兩條只給它用的 JSON 路由），入口一律是聊天清單：
  - **自動建私訊**：覆寫 `res.users._init_messaging(store)`（網頁前端每次載入時 `/mail/data` 的 `init_messaging`；OdooBot 是在 `_on_webclient_bootstrap` 建，同一個時機），在 `super()` **之前**呼叫 `woow.ai.contact._onboard_user(user)`：找出「有效、有機器人 partner、`allowed_group_ids` 與使用者群組有交集、使用者不在 `onboarded_user_ids`」的 AI 聯絡人；對每個先 `INSERT … ON CONFLICT DO NOTHING RETURNING` 記成已建（同一使用者兩個分頁同時載入時只有一個請求拿到，另一個等前者 commit 後拿不到或得到序列化錯誤由 Odoo 重試，不會建兩個私訊或兩則招呼語），已有私訊（之前開過、可能已取消置頂）就只記錄、不動它，沒有才 `_get_or_create_chat`（置頂、`allow_public_upload`、張貼招呼語）。因為在 `super()` 之前，同一次回應的 `initChannelsUnreadCounter` 就算進去（定案 32：招呼語算未讀，訊息圖示有數字；新成員的 `new_message_separator` 是 0，機器人的訊息就是未讀）。
  - `/mail/data` 是唯讀路由：沒有待建時只多一個讀取查詢；有待建而 cursor 是唯讀（有 replica 時）就主動丟 `ReadOnlySqlTransaction`，Odoo 用讀寫 cursor 重跑這個請求（不留「bad query」錯誤 log）。其他錯誤在 savepoint 裡記 log 後吞掉（不影響討論載入；整批回復，下次再試）。
  - **只自動建一次**（定案 34）：`onboarded_user_ids`（每人每個 AI 聯絡人一筆）。使用者取消置頂／關掉後不會自己回來；`_get_or_create_chat`（推送、portal、搜尋開啟都經過它）會重新置頂並送 `Store` 給使用者，也會記成已建。升級到 18.0.1.3.0 的搬移把「已經有私訊」的使用者都記成已建（不會有第二則招呼語）。
  - **搜尋**（定案 31）：Odoo 18 的「開始對話」（`ChannelSelector`，手機版聊天分頁的按鈕也是它）與指令面板都呼叫 `res.partner.im_search`，原生只搜內部使用者；擴充後另外加上「名稱符合、目前使用者有權使用（`_user_allowed`）」的 AI 聯絡人機器人 partner（`Store` 結果合併）。群組為空或沒權限的永遠搜不到。選了之後前端呼叫 `discuss.channel.channel_get(partners_to=[機器人])`：覆寫後只要對象是 AI 聯絡人的機器人，就先檢查權限（沒權限丟 `AccessError`「您沒有權限使用這個 AI 聯絡人」，不建頻道），再走 `_get_or_create_chat`（招呼語、上傳旗標、已建記錄、`force_open` 設 `fold_state = open`）；其他對象照原生。`_get_or_create_chat` 自己建頻道時帶 `woow_ai_channel_get` context 略過這段。
  - **狀態**（定案 35）：`res.partner._compute_im_status` 對 AI 聯絡人的機器人（含沒有私訊、封存的機器人）回 `bot`，前端顯示綠色愛心（同 OdooBot，`mail` 的 `res.partner` 對 `base.partner_root` 的做法）。
- **設定選單**（定案 37）：AI 聯絡人、回覆工作、呼叫紀錄從「設定」（`base.menu_administration`）搬到「討論 › 配置」（`mail.menu_configuration`，與通知、語音及視訊、預設回應同一層，sequence 30–32），各自 `groups = base.group_system`（權限照舊）；舊的上層選單 `menu_woow_ai_root` 升級時刪除。18.0.1.5.0 起（QA C：內部使用者用網址 `/odoo/action-woow_ai_contact.action_woow_ai_contact` 看得到名稱與說明）視窗動作也設 `groups_id = base.group_system`，且 `woow.ai.contact` 的 `web_search_read`／`web_read`／`web_read_group`（網頁清單與表單的讀取）只給系統管理員（`_woow_ai_ui_allowed`；橋接可以另外開放）。私訊、portal、推送都走 ORM，不受影響；讀取權限（ACL＋record rule）不變。
- **portal**：第一次進任何 portal 頁面就呼叫同一個 `_woow_ai_onboard`（定案 36，同樣只建一次）。18.0.1.6.0 起掛在 `CustomerPortal._prepare_portal_layout_values`（之前只覆寫 `/my` 的 `home`）：`/my`、`/my/ai` 與其他 `/my/*` 頁都會走到，cs_portal_discuss 18.0.1.0.0 的 `/my/discussions` 也改用它，所以登入後直接進清單（書籤、通知連結）第一次就看得到 AI 私訊，又不必相依 cs_portal_discuss；卡片與 `/my/ai` 不變。不由核心自己做聊天頁（不採用 E2E 的建議）：Odoo 18 原生就有 `/discuss/channel/<id>`（`auth=public`，沙盒映像 `mail/controllers/discuss/public_page.py` 已確認）。`/my` 首頁卡片「AI 聯絡人」（portal 計數器 `woow_ai_contact_count`，沒有可用的 AI 聯絡人就不顯示）→ `/my/ai`（卡片清單）→ `/my/ai/<contact_id>/open` 找或建私訊後導到 `/discuss/channel/<id>`（Odoo 原生公開 Discuss 畫面，附件上傳／圖片預覽皆為 Odoo 原生）。18.0.1.7.0 起核心不再判斷 cs_portal_discuss 有沒有裝：聊天網址由 `_woow_ai_portal_chat_url(chat)` 決定，有 cs 時由橋接 `woow_ai_contact_portal_discuss` 加返回列參數、並把 `/my/ai` 併進 `/my/discussions`（見上方「portal 單一入口」）。
- **AI 私訊不能通話**（18.0.1.6.0）：`static/src/thread_model_patch.js` 改 `Thread.allowCalls`，對方 `im_status = 'bot'` 的 chat 不顯示「開始通話」「開始視訊通話」「通話設定」（Odoo 對 OdooBot 也是這樣做）；後台（`web.assets_backend`）與 portal 公開討論頁（`mail.assets_public`）都載入。只藏按鈕：AI 本來就不會接，伺服器端不擋。內部用戶改導到後台 `/odoo/discuss?active_id=discuss.channel_<id>`。
- AI 私訊一律設 `allow_public_upload = True`：Odoo 的 `/mail/attachment/upload` 對非內部用戶只允許在有開這個旗標的頻道上傳（沙盒實測：沒開時 portal 上傳回 403「本頻道不允許上載附件」）。私訊只有兩個成員，開了不擴大存取範圍。
- 「開始對話」搜尋只列出自己有權使用的 AI 聯絡人（見上）；權限另外仍以 `allowed_group_ids` 在開啟與觸發回覆時把關。

## 權限

- `woow.ai.contact`：系統管理員全權；其他人只能讀（record rule：自己在 `allowed_group_ids` 內或在 `shared_user_ids`），且敏感欄位都有 `groups='base.group_system'`。
- `woow.ai.job`、`woow.ai.call.log`：只有系統管理員。
- 私訊內容：只有成員看得到（Odoo 原生）；呼叫紀錄預設不存內容。
- 後端網址只有系統管理員能改；`endpoint_url` 必須是 https（`localhost`／叢集內完整寫出的 `*.svc.cluster.local` 例外，給 PaaS 內網用；短服務名不接受）。
- 「測試連線」按鈕只限系統管理員：LiteLLM `GET {endpoint}/models`（不送 chat completion，否則會真的跑一次模型）、n8n 的 ping（有密鑰才簽章）；畫面只顯示 HTTP 狀態和一句說明，不顯示上游回應內容。

## 解除安裝

- 解除安裝核心 `woow_ai_contact`：`uninstall_hook` 封存所有 AI 聯絡人的機器人 partner（保留，舊訊息的作者）、把 AI 私訊對其他成員取消釘選並關掉 `allow_public_upload`，免得還能私訊一個不會回答的聯絡人。
- Live Chat 橋接 `woow_ai_contact_livechat` 在 18.0.2.1.0 從本 repo 移除（沒有站台安裝）；Live Chat AI 是獨立的 `im_livechat_ai`。

## 測試計畫（沙盒，不碰正式站）

- 單元：觸發條件、權限、markdown→HTML（含表格與惡意輸入）、白名單下載（轉址、超大、假 mimetype）、簽名網址（過期、竄改）、推送 API（401／403／404）、佇列（連發只回最新、重啟恢復、逾時）。
  審查後補：SSE 串流（keepalive、工具進度事件、reasoning_content、跨 chunk 的多位元組字、空閒逾時、總時限、沒有 [DONE]）、重試範圍（429／503 重試，502／504／524／讀取逾時不重試、總時限內）、messages 正規化、內嵌張數與總量、假圖片不內嵌、身分／提示詞鉤子、data URI、`<thinking>`／特殊 token、連結網域鉤子、OOXML 類型、純 http 只限內網、測試連線、機器人 partner 封存規則、換聯絡人跳過、`visitor_told`。沙盒實測（sbx/live）：25 秒串流（每 2 秒 keepalive）、n8n 不帶 Authorization＋300 秒時間窗、測試連線。
- 整合：n8n 用沙盒內的假 webhook（簡單 HTTP 伺服器）＋正式 n8n 的測試 workflow；LiteLLM 用測試金鑰。
- 瀏覽器：內部用戶聊天清單（含手機版）看到自動建好的 AI 私訊、「開始對話」搜尋開 AI、portal 用戶 `/my/ai` 開對話、上傳圖片／PDF、收到表格與圖片附件。

## 實作補充與差異（18.0.1.0.0）

- **Bridge 掛勾**（給其他模組；18.0.1.x 時是給已移除的 Live Chat 橋接）：`discuss.channel._woow_ai_channel_contact()`（這個頻道由哪個 AI 聯絡人回答；核心＝含機器人成員的 chat）、`_woow_ai_check_author()`（ok／denied／ignore）、`_woow_ai_message_kind()`（reply／handoff／None）、`_woow_ai_is_paused()`、`_woow_ai_author_role()`（歷史角色與前綴）、`_woow_ai_requester()`（身分要送誰）、`_woow_ai_identity(contact)`（身分 dict，預設 `contact._identity(requester)`）、`_woow_ai_system_prompt(contact, history)`（預設 `contact.system_prompt`）、`_woow_ai_link_hosts(contact)`（預設 None）、`_woow_ai_channel_info()`（n8n 的 `channel` 物件）、`_woow_ai_conversation_events(contact, history)`（18.0.1.2.0；模型要知道、但不是它說的事實，例如轉真人、恢復 AI；預設空。openai 放在 system 訊息最後一段、n8n 是 `events`；只宣告事件的通知訊息由橋接在 `_woow_ai_author_role` 回 None 拿掉）。`_woow_ai_handle_new_message(message)` 的契約：回傳建立的 `woow.ai.job` 或 False；**先算 kind 再檢查暫停**（kind 鉤子看得到每一則允許的訊息，暫停中就不建 job；橋接要在 `super()` 回傳 handoff job 之後才暫停）。`woow.ai.job` 的 `_process_handoff()`、`_notify_failure(reason, visitor_told=True)` 也是掛勾（太舊放棄傳 `visitor_told=False`，`_give_up` 傳 True）；核心版 handoff 直接 skipped、失敗只記 log（1 對 1 私訊裡使用者已看到錯誤訊息，沒有客服要通知）。`_skip_reply` 與張貼前都檢查 `channel._woow_ai_channel_contact() == job.contact_id`，不同就 `skipped`「AI turned off or contact changed」。
- **觸發的保護與併發**：`_notify_thread` 在 savepoint 裡建 job，其他錯誤記 log 後吞掉（不影響使用者的訊息）；但 PostgreSQL 併發錯誤（`PG_CONCURRENCY_EXCEPTIONS_TO_RETRY`：serialization failure、lock not available、deadlock）一律往上丟，讓 Odoo 重試整個請求。savepoint 進入時會先 flush Odoo 自己待寫的欄位（例如頻道的 `last_interest_dt`），兩個人同一瞬間在同一頻道發言就會在這裡撞到；以前吞掉後交易已中止，發訊者拿到 500（`InFailedSqlTransaction`，搭配 cs_portal_discuss 的群組實測 10 輪壞 10 則）。onboarding（`res.users`）與橋接的 `_woow_ai_log_event` 同樣處理。
- **佇列**：見上方 `woow.ai.job`（18.0.1.1.0 起在 cron 程序內處理；備援模式與 1.1.0 相同：postcommit 非 daemon thread）。每頻道 advisory lock、READ COMMITTED cursor、張貼前鎖頻道列再檢查一次、每筆最多 3 次、30 分鐘放棄。檔案下載在鎖頻道列**之前**做（不寫資料庫），鎖住後才建附件並張貼，避免長時間擋住使用者發訊。HTTP 呼叫期間沒有開著的交易（逾時秒數等設定在 commit 前先讀好）。
- **輸入中**：開始呼叫時 `True`、張貼前 `False`；另起一個 daemon thread 用自己的 cursor 每 20 秒重送 `True`。沙盒實測 45 秒呼叫：True 於 0／20／40 秒、結束送 False。
- **轉址**：後端呼叫（`_http_post`）與測試連線都不跟隨轉址（`allow_redirects=False`），3xx 視為 `http_error`；否則 307／308 會把整段對話、身分與簽名網址用純 http 重送到別的主機，301／302 會改成 GET 打任意網址。
- **串流總時限**：沒有 chunked 編碼時 urllib3 一次讀 1024 位元組會等到湊滿或 EOF，小 keepalive 一直重設 socket 逾時，chunk 邊界的時限檢查就失效；`_StreamWatchdog` 在總時限到時 `shutdown` socket，讀取立刻返回並記 timeout。
- **重試**：`max_retries`（預設 1）次，只對連線失敗（請求沒送出：連不上、找不到主機、連線逾時，即 urllib3 `NewConnectionError`／`ConnectTimeout`；收完請求後斷線的 `ProtocolError`／`RemoteDisconnected` 不算）、HTTP 429、503，3 秒、10 秒後，不超過總時限；讀取逾時與其他 HTTP 錯誤不重試（n8n 不保證冪等、後端的工具可能已執行）。
- **n8n 回應**寬鬆接受 `{"reply": "文字"}`、`{"output": "文字"}` 與 n8n 的 item 陣列 `[{...}]`；`replies` 最多 10 則。
- **openai `metadata`**：攤平成字串鍵、字串值（`odoo_user_id`、`odoo_email`…，最多 16 鍵、每值 512 字），符合 OpenAI 官方的格式要求；LiteLLM 不會送給模型。OpenAI 官方 API 在沒有 `store` 時仍可能拒絕 `metadata`，直接接 OpenAI 官方時要注意（目前沒有開關）。
- **沒有做的**：`openai_extra_params`（temperature 等參數交給後端／LiteLLM 設定）。
- **附件 mimetype**：`ir.attachment` 會把 `application/octet-stream` 依內容重新判斷（HTML 會變回 `text/html`），所以建立後再單獨寫一次 mimetype（不帶內容時不會重判）。
- **呼叫紀錄**：`backend_type` 多一個 `push`；每日 cron 同時清除 30 天前的呼叫紀錄與已結束的 job。關閉「記錄請求內容」時清除該 AI 聯絡人已存的內容；記錄時請求與回應（含 openai content 字串）裡的 data URI 與 base64 附件只留長度。串流回應記成 `{"stream": true, "content", "finish_reason", "usage"}`。
- **推送金鑰**：格式 `wpk_` 開頭；精靈不存檔，金鑰只在產生按鈕的回應 context 裡出現一次；畫面只留前 8 碼＋末 4 碼提示。
- **預設訊息**（無權限、錯誤）以收訊者語言翻譯（`zh_TW.po`）。
- **沒有** portal 討論模組（`cs_portal_discuss`／`woow_odoo_portal_discuss`）的映像（paas-odoo-official:20261030.1113 沒有這個模組）一樣可用：portal 用 Odoo 原生 `/discuss/channel/<id>` 開啟與發訊（HttpCase），上傳圖片／PDF 並收到 AI 回覆（沙盒對真的 Odoo 伺服器實測）。

## 負責人第二批定案（10-31，審查後 8 題）與落實

| # | 定案 | 核心落實 |
|---|---|---|
| 21 | Cloudflare 100 秒：openai 型預設串流（SSE、空閒逾時＋總時限）；n8n 長流程先回 skip 再用推送 API | `openai_stream` 預設 True；空閒 30 秒、總時限 `timeout_seconds`；PROTOCOL.md「Cloudflare」一節 |
| 22 | session_id 改 `woow-ai-<db8>-<channel_id>`（不用冒號） | `_session_id` |
| 24 | 回覆內 `data:image` 不經網域白名單直接存附件（仍受 `max_download_mb` 與實際類型檢查） | `_prepare_reply` |
| 26 | 重試只對連線失敗、429、503 | `_http_post`、`max_retries` 0–2 預設 1 |
| 27 | 模型看得到的身分區塊不放 email（n8n JSON／metadata 照帶） | `_identity_system_text` |

第 23、25、28 題（Hermes 會話模式、Live Chat 開關、Hermes 實測）只跟 Hermes 或 Live Chat 橋接有關，18.0.2.1.0 起不適用，已從表中拿掉。
