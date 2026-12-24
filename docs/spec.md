# SOP 文件問答助理：規格

## 一句話

上傳公司內部的 SOP 文件（PDF、Excel、Word、Markdown），用自然語言提問，系統從文件中找出相關段落交給 LLM（預設 Claude，可切換 Gemini 或地端的 Ollama）回答，**每句回答都附上引用來源（檔名、頁碼、章節或工作表與列）**，點開可以看到原文；回答送完後再逐句檢查是否被引用的片段支持。助理模式可以用工具查維修單、準備開單、查 AOI 報表，同一組工具也以 MCP server 開放。

## 功能範圍

### 文件與問答

| 功能 | 說明 |
|---|---|
| 上傳文件 | PDF、Excel（.xlsx）、Word（.docx）、Markdown／純文字；同檔名重新上傳視為改版，取代舊版；上限 20 MB |
| 解析與切塊 | 每個切塊保留來源位置：PDF 的頁碼、Excel 的工作表與列範圍、Word／Markdown 的完整章節路徑 |
| 向量化與儲存 | 本機 bge-m3 產生向量（1024 維），存進 PostgreSQL＋pgvector |
| 混合搜尋 | 向量搜尋＋問題中代碼（料號、表單代碼、機台編號）的 `ILIKE` 精確比對，用 RRF 合併；可選的 cross-encoder 重排序（`RERANKER_MODEL`，預設不開） |
| 問答 | 檢索相關切塊交給 LLM 回答，以串流（SSE）回傳 |
| 引用來源 | 回答中標註 `[1]`、`[2]`，對應到切塊；前端點擊可看原文；模型編造的編號丟掉 |
| 找不到就說找不到 | 相似度門檻擋掉明顯無關的問題（不呼叫 LLM）；其餘由 prompt 規定片段沒有答案時回「文件中沒有相關資訊」 |
| 多輪追問 | 前端帶最近 4 輪問答；後端先請 LLM 把追問改寫成獨立問題再檢索，畫面顯示改寫結果；後端不存對話 |
| 忠實度檢查 | 回答送完後再呼叫一次 LLM，逐句判斷是否被它引用的片段支持；沒依據的句子在畫面上標示，檢查失敗時顯示「未檢查」 |
| 文件管理 | 列出、刪除文件（連同切塊）；文件可以限定哪些角色看得到 |
| 預設資料 | 資料庫沒有文件時，自動匯入 `samples/` 與 `library/` |

### 助理模式與工具

| 功能 | 說明 |
|---|---|
| 助理模式（`/agent`） | 模型自己決定要用哪些工具、可以連續用好幾個；每一步顯示在畫面上；一題最多 6 輪 |
| `search_documents` | 跟問答模式同一套檢索與門檻 |
| `find_work_orders` | 依單號、機台、狀態（含「未結案」）查設備維修單 |
| `create_work_order` | 只準備草稿，使用者按「確認開單」才寫入；沒有開單權限的人，模型拿不到這個工具 |
| `get_yield_report`、`get_defect_distribution` | 透過 HTTP API 讀「AOI 不良品追蹤系統」的報表；沒設 `AOI_BASE_URL` 時完全不出現 |
| MCP server | 同一組工具以 MCP（stdio）開放給外部 agent，身分是 `MCP_USERNAME` 指定的帳號 |

### 登入、權限與紀錄

| 功能 | 說明 |
|---|---|
| 登入 | 三個示範帳號（一般同仁、設備工程師、文件管理員），密碼 scrypt 雜湊，JWT（HS256，8 小時） |
| Microsoft 單一登入（選用） | 設了 `ENTRA_CLIENT_ID`／`ENTRA_TENANT_ID` 才啟用，設定錯拒絕啟動：前端向後端拿一次性 nonce、用 MSAL 拿 ID token，`POST /auth/entra` 驗證（含 nonce 作廢）後發本系統的 JWT；以 `tid`＋`oid` 對應帳號（第一次登入自動建立），角色依 Entra App Roles 或 `oid:` 個別指定（不用 email），預設一般同仁；多租用戶要列允許的租用戶，且一律一般同仁；不收個人 Microsoft 帳號 |
| 登入限流 | `POST /auth/login`、`POST /auth/entra`、`GET /auth/entra/nonce` 依來源 IP 合計每分鐘 30 次（`LOGIN_RATE_LIMIT_PER_MINUTE`，固定視窗，計數在記憶體），超過回 429、`Retry-After` 與中文訊息；在 Nginx 後面只相信 `TRUSTED_PROXY_NETWORKS` 送來的 `X-Forwarded-For`，只取代理附加的最後一個（前面多一層代理時 `TRUSTED_PROXY_HOPS=2`） |
| 權限 | 角色 → 權限是一張對照表（`domain/auth.py`）；文件的可見範圍在 SQL 過濾 |
| 使用紀錄 | 每次問答（含失敗與中途斷線）記耗時、LLM 次數、工具成敗、token、改寫後的問題、忠實度檢查結果；管理員可看彙總與明細 |

### 評估

| 評估 | 說明 |
|---|---|
| 檢索（`scripts/evaluate.py`） | 66 題，比較純向量、混合搜尋、重排序與切塊大小，寫入 `eval/results.md` |
| 多輪追問（`--followups`） | 12 組對話，比較追問原句、前文串接、LLM 改寫三種檢索問題 |
| 端到端（`--llm`） | 66 題實際回答；LLM 評分者量忠實度；竄改測試量線上檢查的偵測率（`--tamper` 可單獨重跑），寫入 `eval/llm_results.md` |
| 助理（`scripts/evaluate_agent.py`） | 19 題，檢查工具選擇、不該開單的情況與權限，寫入 `eval/agent_results.md` |

### 不做

- 雲端部署
- OCR（掃描檔 PDF 不支援，README 註明）
- 對話存在後端（多輪追問的歷史由前端每次帶來）
- 問答的限流（`/ask`、`/agent` 沒有每人或全站的請求上限；只有登入端點限流）

## 技術選型

| 項目 | 選擇 | 理由 |
|---|---|---|
| 語言與套件管理 | Python 3.12＋uv | uv 一個工具管 Python 版本、虛擬環境與鎖定檔 |
| 後端框架 | FastAPI | 非同步、型別提示、內建 OpenAPI 文件；SSE 串流 |
| 資料庫 | PostgreSQL＋pgvector | 文件中繼資料和向量放在同一個資料庫，用一般 SQL 就能做過濾、join 與交易 |
| 關鍵字搜尋 | Postgres `pg_trgm` | GIN 索引加速 `ILIKE` 精確比對，只對問題中的英數代碼比對；整句中文的 `word_similarity` 實測讓一般問題的 Recall@1 從 92.9% 降到 85.7%，沒有採用 |
| Embedding | 本機 bge-m3（sentence-transformers，CPU 版 PyTorch） | 開源、中英文效果好、免費；文件全文不送到外部服務 |
| 重排序（選用） | `BAAI/bge-reranker-v2-m3` 等 cross-encoder | Recall@1 85.5% → 92.7%，但 CPU 上每題多約 16 秒，預設不開 |
| LLM | Claude（預設 `claude-haiku-5-5`，可改 `claude-sonnet-5-5`）、Gemini（`gemini-3.5-flash-lite`）、Ollama（地端，預設 `qwen2.5:7b`） | `LLM_PROVIDER` 切換；供應商是一張對照表，問答與助理流程不認得供應商 |
| 文件解析 | pypdf、openpyxl、python-docx | 都是寬鬆授權；PyMuPDF 是 AGPL，公開作品先避開 |
| 前端 | React＋Vite＋TypeScript | SSE 用 `fetch` 自己解析（`EventSource` 只能 GET） |
| 測試 | pytest、vitest | |

## 架構

依「Actions／Calculations／Data」分層：核心邏輯都是純函式，I/O 推到最外層。

```
sop-rag-assistant/
├─ backend/                   uv 專案
│  ├─ src/sop_rag/
│  │  ├─ domain/              純函式（Calculations），不碰 I/O
│  │  │  ├─ chunking.py       切塊規則、來源位置
│  │  │  ├─ retrieval.py      RRF 合併、分數門檻、代碼擷取
│  │  │  ├─ prompting.py      系統提示、組 prompt、解析引用編號
│  │  │  ├─ conversation.py   多輪追問：歷史的跳脫與上限、改寫的 prompt 與解析
│  │  │  ├─ faithfulness.py   忠實度檢查：切句、組檢查訊息、解析檢查結果
│  │  │  ├─ events.py         回答過程的事件（SSE 與問答紀錄共用）
│  │  │  ├─ ask_log.py        由事件算出問答紀錄、使用狀況彙總
│  │  │  ├─ auth.py           角色與權限的對照表、Entra App Role → 角色的對照
│  │  │  ├─ entra.py          Microsoft 登入：設定驗證、iss 與 token 類型的判斷、claims → 帳號與角色、nonce
│  │  │  ├─ tools.py          助理工具的規格
│  │  │  ├─ work_orders.py    維修單的驗證
│  │  │  ├─ aoi_reports.py    AOI 報表的查詢條件與呈現
│  │  │  ├─ evaluation.py     Recall@k、MRR、忠實度評分、竄改測試
│  │  │  └─ agent_evaluation.py  助理評估的判分
│  │  ├─ parsers/             檔案 → 段落＋來源位置
│  │  ├─ adapters/            外部 I/O：資料庫、bge-m3、重排序、Claude／Gemini／Ollama、AOI 報表 API、Microsoft 的 JWKS
│  │  ├─ services/            流程編排：匯入、檢索、回答（改寫、檢查）、助理迴圈、工具、問答紀錄
│  │  ├─ api/                 FastAPI 路由
│  │  ├─ mcp_server.py        以 MCP 開放同一組工具
│  │  └─ seed.py              匯入預設資料
│  ├─ scripts/                make_samples.py、evaluate.py、evaluate_agent.py、fixed_aoi_reports.py
│  └─ tests/                  以 domain/ 與 parsers/ 的純函式為主；API 與資料庫整合測試用假的向量化與 LLM
├─ frontend/                  React＋Vite；src/lib/ 放純邏輯（附 vitest），src/api.ts 集中呼叫後端，
│                             src/entra.ts 是 Microsoft 登入（MSAL），redirect.html 是登入視窗的回呼頁
├─ db/init.sql                資料表、索引、示範帳號與虛構的機台、維修單
├─ eval/                      評估題庫與結果
├─ samples/                   虛構的工廠 SOP
├─ library/                   讀書筆記（用自己的話改寫的重點）
├─ docker-compose.yml
└─ docs/                      spec.md（本文件）、design.md（設計說明）
```

### 資料表

- `users`：帳號、顯示名稱、角色（`staff`／`engineer`／`admin`）、密碼雜湊（Microsoft 登入的帳號沒有）、`auth_provider`（`password`／`entra`）、`external_tenant`／`external_subject`（Entra 的 `tid`／`oid`，同一組只對到一個帳號）
- `documents`：檔名（唯一）、格式、上傳時間、切塊數、`allowed_roles`（限定可看的角色，NULL 代表所有登入者）
- `chunks`：document_id、序號、內容、來源位置（`jsonb`）、向量 `vector(1024)`；向量欄位建 HNSW 索引、內容欄位建 `pg_trgm` GIN 索引
- `ask_logs`：每次問答一筆：時間、帳號與當時的角色、模式、供應商與模型、問題、結果、錯誤、耗時、到第一段文字的時間、LLM 次數、工具（`jsonb`）、token、`rewritten_question`（追問改寫後的問題）、`faithfulness`（`jsonb`，忠實度檢查的句數、沒依據的句數、耗時與 token）
- `machines`：機台主檔
- `work_orders`：設備維修單（MF-11）；機台外鍵、優先度、狀態、開單人；同一台機台只能有一張未結案的單（部分唯一索引）

### 問答流程

1. 有之前的對話時（最多 4 輪），先請 LLM 把追問改寫成獨立的問題；改寫失敗或結果不合格就用原句。之後都用這個問題。
2. 問題 → bge-m3 向量。
3. 向量搜尋與關鍵字搜尋各取 20 筆候選，用 RRF 合併，保留前 20 名。
4. 留下向量相似度 ≥ 0.50、或精確比對到代碼的候選；一筆都沒有就直接回「文件中沒有相關資訊」，不呼叫 LLM。
5. 有開重排序時重新排序；最後取前 6 筆。
6. 把切塊編號後放進 prompt（片段與歷史都先跳脫），要求 LLM 只根據片段回答、每句標引用編號。
7. 串流回傳回答；結束後回傳引用編號對應的切塊與來源位置。
8. 逐句檢查回答是否被它引用的片段支持，把沒依據的句子送到前端標示；拒答不檢查。

## 範例資料

**不用任何真實公司的文件**。預設資料共 13 份：

- `samples/`（虛構的工廠「青禾精密」）：設備保養 SOP（PDF）、不良品處理流程（Word）、料號與檢驗標準對照表（Excel）、新人到職須知（Markdown）、維修費用核決權限（Markdown，限設備工程師與文件管理員看）；`access.toml` 設定限閱的對象
- `library/`：8 份讀書筆記，只放用自己的話改寫的重點，不放書的原文

評估題庫從這些文件出題：檢索與端到端 66 題（一般 17、專有名詞 16、讀書筆記 22、無答案 11），多輪追問 12 組，助理 19 題。

## 兩週里程碑（先通後精）

### 第 1 週：端到端能 demo

| 天 | 內容 | 完成標準 |
|---|---|---|
| 1 | uv 建專案、docker compose 起 Postgres＋pgvector、建表 | `pytest` 能跑；資料庫連得上 |
| 2 | 四種格式的解析器與切塊 | 各格式解析與切塊的單元測試通過，來源位置正確 |
| 3 | bge-m3 向量化、匯入 API | 上傳範例文件後，資料庫裡有切塊與向量 |
| 4 | 檢索＋Claude 回答＋引用、SSE 串流、找不到就說找不到 | 用 curl 問問題，拿到附引用的回答 |
| 5～6 | React 前端：上傳、文件清單、問答、引用原文側欄 | 瀏覽器上完整操作一輪 |
| 7 | 緩衝、整理、推上 GitHub | 第 1 週範圍全部完成 |

### 第 2 週：補進階功能與包裝

| 天 | 內容 | 完成標準 |
|---|---|---|
| 8～9 | 混合搜尋（`pg_trgm`＋RRF） | 專有名詞的問題找得到正確切塊 |
| 10～11 | 評估題庫與評估腳本 | 輸出純向量 vs 混合搜尋的 Recall@k、MRR 比較表 |
| 12 | Docker Compose 包含後端與前端 | clone 下來 `docker compose up` 就能用 |
| 13 | README：架構圖、評估結果、操作 GIF、設計取捨 | 不用跑也看得懂 |
| 14 | 緩衝 | |
