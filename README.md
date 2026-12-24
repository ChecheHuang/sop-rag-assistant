# SOP 文件問答助理

[![CI](https://github.com/ChecheHuang/sop-rag-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/ChecheHuang/sop-rag-assistant/actions/workflows/ci.yml)

上傳公司內部的 SOP 文件（PDF、Word、Excel、Markdown），用自然語言提問，系統從文件中找出相關段落交給 LLM（預設 Claude，可切換 Gemini，或地端的 Ollama）回答。**每句回答都附上引用來源**（檔名＋頁碼／章節／工作表與列），點一下就能看到原文；文件裡沒有的，直接回答「文件中沒有相關資訊」。

![操作：以文件管理員登入 → 上傳 Excel → 問料號 PN-2002-B → 回答附引用編號，下方顯示逐句檢查依據的結果 → 點編號在右側看原文與工作表列號](docs/demo.gif)

<sub>錄影時使用 gemini-3.1-flash-lite；等待 LLM 回應的時間已縮短。</sub>

## 特色

- **四種格式，保留來源位置**：PDF 記頁碼、Word／Markdown 記完整章節路徑（「4 處理流程 > 4.2 隔離」）、Excel 記工作表與列號，每列寫成「欄名：值」再切塊。
- **混合搜尋**：向量搜尋負責語意，關鍵字精確比對負責料號、表單代碼這類專有名詞，用 RRF 合併排名。有評估數字佐證（見下方）。
- **可選的重排序**：混合搜尋後可以再用 cross-encoder 重新排序（`RERANKER_MODEL`）。有量過效果與代價，預設不開（見下方評估）。
- **降低幻覺的四道關卡**：相似度門檻擋掉明顯無關的問題（不呼叫 LLM）→ prompt 規定只能根據片段回答、每句標引用 → 解析回答中的引用編號，丟掉超出範圍的編號 → 回答送完後再請 LLM 逐句檢查每句是否被它引用的片段支持，找不到依據的句子在畫面上淡色標示。
- **文件不外流**：embedding 用本機的 bge-m3，用雲端 LLM 時只有「問題＋檢索到的幾個片段」會送出去（追問時再加上前幾輪的問答，忠實度檢查時是回答與它引用的片段）；改用地端模型（Ollama）就連這些也不離開自己的網路。
- **LLM 可切換**：預設 Claude；`LLM_PROVIDER=gemini` 改用 Gemini（有免費額度，方便試用）；`LLM_PROVIDER=ollama` 改用地端模型。核心邏輯不依賴特定供應商，新增一家只要多一個 adapter。
- **串流回答**：SSE 一段一段送到前端，回答完再送引用清單。
- **多輪追問**：可以接著問「那 PN-2002-B 呢？」「它的抽樣方式是？」。後端先請 LLM 把追問改寫成完整的問題再檢索，畫面上顯示實際拿去搜尋的問題；對話不存在後端，前端每次帶最近 4 輪。有評估數字（見下方）。
- **助理模式（工具呼叫）**：除了查文件，模型還能查設備維修單、準備維修單草稿，自己決定要用哪些工具、可以連續用好幾個；每一步都顯示在畫面上。
- **串接另一套系統的報表（選用）**：接上「AOI 不良品追蹤系統」的 HTTP API 後，助理多兩個唯讀工具，可以查良率與缺陷分布，再接著查 SOP 說明怎麼處理。沒設定位址就完全不出現。
- **開單要人按確認**：助理只準備草稿，使用者在畫面上按「確認開單」才會寫入資料庫。
- **登入與角色權限**：三種角色（一般同仁、設備工程師、文件管理員）決定誰能開單、誰能上傳刪除文件；文件可以限定角色，檢索時在 SQL 就濾掉看不到的，不靠 prompt。
- **Microsoft 單一登入（選用）**：設好 Entra ID 的應用程式後，登入畫面多一個「使用 Microsoft 帳號登入」；後端驗過 ID token（含一次性 nonce）再發本系統的 token，角色依 Entra 的 App Roles 對應。沒設定就完全不出現，示範帳號照常可用。
- **使用紀錄與監控**：每次問答（包含失敗與中途斷線）記一筆耗時、LLM 次數、工具成敗與 token 數；管理員可以看失敗率、p50／p95 與每一筆紀錄。
- **MCP server**：同一組工具也以 MCP 開放，Claude Code、Claude Desktop 這類外部 agent 可以直接接上來用。

## 快速開始（Docker）

```bash
cp backend/.env.example backend/.env    # 填入 ANTHROPIC_API_KEY；或設 LLM_PROVIDER=gemini 並填入 GEMINI_API_KEY
docker compose up -d --build
```

打開 <http://localhost:3000>，用登入畫面上的示範帳號登入（見下方「登入與權限」）。第一次啟動會自動匯入預設資料（`samples/` 的虛構工廠 SOP 與 `library/` 的讀書筆記），不用上傳就能提問，例如「不良品要在多久內移到隔離區？」「PN-2002-B 的檢驗標準是什麼？」。

> 第一次啟動會下載 bge-m3 模型（約 2GB）到 Docker volume，需要幾分鐘；`docker compose logs -f backend` 可以看進度。之後啟動會直接使用快取。

### 改用地端模型（不需要金鑰）

```bash
# backend/.env 設 LLM_PROVIDER=ollama
docker compose --profile local-llm up -d --build
docker compose exec ollama ollama pull qwen2.5:7b    # 只要做一次，約 4.7GB
```

`docker-compose.yml` 預設讓 Ollama 使用 NVIDIA 顯示卡；沒有顯示卡的機器把 `ollama` 服務的 `deploy` 那段拿掉，改用 CPU 跑（慢很多）。換模型設 `OLLAMA_MODEL`，要選支援工具呼叫的模型，助理模式才能用。

## 架構

```mermaid
flowchart LR
    subgraph 瀏覽器
        UI[React 前端<br/>上傳・問答・引用原文]
    end
    subgraph 後端["後端（FastAPI）"]
        API[api/<br/>路由・SSE]
        SVC[services/<br/>匯入・檢索・回答・助理迴圈・工具]
        DOM[domain/<br/>純函式：切塊・RRF・prompt・引用・工具規格・評估]
        MCP[mcp_server<br/>同一組工具，stdio]
        PAR[parsers/<br/>PDF・Word・Excel・Markdown]
        ADP[adapters/<br/>資料庫・embedding・LLM]
    end
    DB[(PostgreSQL<br/>pgvector＋pg_trgm)]
    EMB[bge-m3<br/>本機模型]
    LLM[Claude／Gemini API]
    AOI[AOI 不良品追蹤系統<br/>報表 API（選用）]

    UI -- "/api（nginx 代理）" --> API
    API --> SVC
    SVC --> DOM
    SVC --> PAR
    SVC --> ADP
    MCP --> SVC
    EXT[外部 agent<br/>Claude Code 等] -- MCP --> MCP
    ADP --> DB
    ADP --> EMB
    ADP --> LLM
    ADP -. 唯讀 .-> AOI
```

程式依「Actions／Calculations／Data」分層：切塊、RRF、組 prompt、解析引用、評估指標都是 `domain/` 裡的純函式，不碰 I/O，測試不需要 mock；資料庫、模型、LLM API 集中在 `adapters/`，由 `services/` 編排。

### 問答流程

![多輪追問：一般同仁先問 PN-1001-A 的檢驗標準，再追問「那 PN-2002-B 呢？」→ 畫面顯示改寫後實際拿去搜尋的問題 → 回答 PN-2002-B 的標準並附引用 → 點編號看原文 → 按「新對話」清空重來](docs/followup-demo.gif)

<sub>錄影時使用 gemini-3.1-flash-lite；等待 LLM 回應的時間已縮短。第二題模型只在最後一行標引用（「以上資訊參見 [1]」），條列句以同一區塊的引用為參考，逐句檢查 6 句都找得到依據。</sub>

1. **有之前的對話時先改寫追問**：前端帶來最近幾輪的問答（上限 4 輪），後端請 LLM 把追問改寫成不看前文也看得懂的問題（「那 B 料號呢？」→「PN-2002-B 的檢驗標準是什麼？」），以 SSE 的 `rewritten` 事件送到前端，後面的檢索都用改寫後的問題。沒有歷史就跳過這一步，不多呼叫 LLM。
2. 問題用 bge-m3 轉成向量。
3. **向量搜尋**（pgvector HNSW，cosine）與**關鍵字搜尋**（問題中的代碼以 `ILIKE` 精確比對，pg_trgm GIN 索引加速）各取 20 筆候選，用 **RRF** 合併，保留前 20 名當候選。
4. 候選裡留下向量相似度 ≥ 0.50、或精確比對到代碼的切塊；一筆都沒有就直接回「文件中沒有相關資訊」，不呼叫 LLM。
5. 有開重排序時，用 cross-encoder 重新排序留下來的候選；最後才取前 6 筆。先過門檻再取前 6，不相關的候選才不會佔掉名額。
6. 片段編號後放進 prompt，要求 LLM 只根據片段回答、每句標 `[n]`；片段內容會先跳脫，避免文件裡的文字冒充指令。有之前的對話時一起附上（同樣跳脫，並拿掉舊回答裡的 `[n]`，免得模型照抄成這一輪的編號），並說明歷史只用來理解問題、不能當作依據。
7. 以 SSE 串流回答；結束後解析回答中出現的編號，回傳對應切塊的檔名、位置與原文。
8. **逐句檢查依據**：回答送完後把它切成句子（含各句引用的編號），連同被引用的片段再交給 LLM，問哪幾句在它引用的片段裡找不到依據。結果以 SSE 的 `faithfulness` 事件送出（`checking` → `checked` 或 `failed`），前端把沒依據的句子改成淡色、加虛線底線，滑過顯示「這句在引用片段中找不到依據」。檢查失敗（LLM 錯誤、結果格式不對）時已送出的回答不動，畫面顯示「未檢查依據」與原因。只有固定的拒答句不檢查（拒答後又補了內容的照樣檢查）。沒有標引用的句子，以同一區塊（空白行隔開的段落，或一整個清單）裡其他句子的引用當參考；模型常只在「步驟如下 [n]：」或清單最後一行標引用，或把 `[n]` 單獨放在清單後面一行。回答裡 `* `、`- `、`1. ` 開頭的行畫成條列（自己寫的最小解析，不用 Markdown 套件、不塞 HTML），粗體、引用編號與淡色標示照常運作。

### 助理模式

問答模式的流程是寫死的（一定先檢索再回答）；助理模式把「下一步做什麼」交給模型決定。

![助理模式：以設備工程師登入，助理先搜尋文件回答異常處理步驟並附引用，再準備維修單草稿；按下「確認開單」才建立。按「新對話」後第二題要 CNC-A01 開單，助理先查到它已有未結案的維修單，回報單號、沒有重複開單](docs/agent-demo.gif)

<sub>錄影時使用 gemini-3.1-flash-lite；等待 LLM 回應的時間已縮短。</sub>

| 工具 | 做什麼 | 讀／寫 |
|---|---|---|
| `search_documents` | 混合檢索 SOP 文件，回傳帶編號的片段（跟問答模式同一套檢索與門檻） | 讀 |
| `find_work_orders` | 依單號、機台、狀態查設備維修單（MF-11） | 讀 |
| `create_work_order` | 準備設備維修單草稿；使用者按確認才寫入。沒有開單權限的人，模型拿不到這個工具 | 寫（要人確認） |
| `get_yield_report` | 查 AOI 良率報表，依機台或依日；有設 `AOI_BASE_URL` 才有 | 讀（另一套系統） |
| `get_defect_distribution` | 查 AOI 缺陷種類分布；有設 `AOI_BASE_URL` 才有 | 讀（另一套系統） |

1. 問題連同這位使用者可以用的工具規格送給 LLM；模型回覆文字，或要求呼叫工具。
2. 後端執行工具、把結果接回對話，再讓模型繼續；一題最多 6 輪，超過就停下來回報。
3. 模型不再呼叫工具時結束，解析回答裡的 `[n]` 對回搜尋到的片段。一題搜尋好幾次時，編號跨次累加、同一個切塊沿用原編號。
4. 追問時，之前幾輪的問答以文字放在第一則訊息前面（跟問答模式一樣跳脫）。助理模式不另外改寫問題：模型自己決定搜尋的字詞，畫面上的步驟就看得到它實際查了什麼；上一輪的工具結果不重放，規定與維修單狀態要它重新查。

寫入工具不能只靠 prompt 約束，所以防護寫在程式裡：

- **寫入前由人確認**：模型可能誤會使用者的意思，而開單改不回來。`/agent` 裡的 `create_work_order` 只檢查規則、回傳草稿，不寫入；前端顯示草稿卡片，使用者按確認後呼叫 `POST /work-orders`，這時才寫入，而且會重新驗證一次（中間可能已經有別人開了同一台的單）。
- **權限檢查兩次**：沒有開單權限的人，工具規格根本不會送給模型；工具執行時再檢查一次，防模型自己編出工具名稱。

- **引數一律驗證**：機台編號格式、描述長度、優先度都在建立值的那一刻檢查，不合就把原因回給模型，不會進到資料庫。
- **不存在的機台開不了單**：`work_orders.machine_id` 有外鍵，模型編出來的編號會被資料庫擋下，並回報現有機台清單。
- **同一台機台不重複開單**：已有未結案的維修單時拒絕，並把那張單回給模型，讓它轉告使用者。開單前先查是為了給出清楚的訊息；兩個人同時開同一台時兩邊都會查到「沒有」，所以資料庫另有一個唯一索引（只算未結案的單）保底。
- **工具失敗照實回報**：結果標成 `is_error` 送回模型，畫面上的步驟也標紅，不會被說成已完成。
- **工具結果當資料不當指令**：文件片段照樣跳脫，系統提示也規定忽略結果裡的指令。

助理模式沒有用代管的 agent 服務，迴圈是自己寫的：要同時支援 Claude 與 Gemini，而且工具要在自己的網路裡查資料庫。

#### 查 AOI 檢測報表

「AOI 不良品追蹤系統」是另一個專案（C#／ASP.NET Core），這裡只透過它的 HTTP API 讀報表，不碰它的資料庫。適合「上週哪一台 AOI 的實際良率最低？這種不良品要怎麼處理？」這種要跨系統的問題。

```bash
# backend/.env
AOI_BASE_URL=http://127.0.0.1:5080
AOI_USERNAME=viewer          # 帳號密碼都不設就不登入直接呼叫
AOI_PASSWORD=...
```

- **沒設定就不存在**：`AOI_BASE_URL` 是空的時候，模型拿不到這兩個工具、系統提示不提報表、MCP server 也不列出。
- **條件先驗證再送出**：日期格式、起訖順序、區間上限 31 天、分組方式、機台代號格式，不合就把原因回給模型。
- **回給模型的是整理過的文字**：比率換成百分比，並寫明「實際良率＝（AOI 判 OK＋複判為誤判）÷ 總片數」，避免模型把 AOI 良率當成實際良率。
- **「上週」由程式算好**：今天、本週、上週的起訖日（台灣日期）寫在系統提示裡，不讓模型自己推算。
- **對方掛了，問答不會掛**：連不上、逾時（10 秒）或回錯誤時，工具回一句錯誤說明，模型照實轉告；原因記在後端的 log。
- **三種角色都能查**：報表只能讀、內容是彙總數字，跟查維修單同一個等級，所以沒有另設權限。
- **處置建議仍要有 SOP 依據**：報表只說明狀況；系統提示要求給建議前先用 `search_documents` 查 SOP 並附引用。

### MCP server

```bash
cd backend
claude mcp add sop-rag -- uv run python -m sop_rag.mcp_server    # 接到 Claude Code；其他 MCP 用戶端用同一個指令啟動（stdio）
```

工具的規格與實作跟助理模式是同一份（`domain/tools.py`、`services/tools.py`），差別有兩個：

- 誰來決定呼叫：助理模式是這個專案自己的迴圈，MCP 是對方的 agent。
- 開單直接成立，不先出草稿：對方的 agent 有自己的確認機制（Claude Code 執行工具前會先問使用者）。

MCP 沒有登入畫面，一律以 `MCP_USERNAME` 這個帳號的身分執行，能看哪些文件、能不能開單都照它的角色。預設是 `staff`（只能查公開文件與維修單）；要讓對方的 agent 開單或讀限閱文件，明確設成 `engineer`。

### 登入與權限

| 示範帳號 | 密碼 | 角色 | 能做什麼 |
|---|---|---|---|
| `staff` | `demo-staff` | 一般同仁 | 查文件、查維修單 |
| `engineer` | `demo-engineer` | 設備工程師 | 加上開維修單、看限閱文件 |
| `admin` | `demo-admin` | 文件管理員 | 再加上傳與刪除文件、設定文件給誰看、看使用紀錄 |

用 `staff` 和 `engineer` 各問一次「維修費用超過多少錢要廠長核准？」就能看到差別：答案在限閱的《維修費用核決權限》裡，一般同仁會得到「文件中沒有相關資訊」。

![權限：一般同仁問「維修費用超過多少錢要廠長核准？」得到「文件中沒有相關資訊」（只找得到公開文件裡報廢申請的核准金額）→ 登出改用設備工程師問同一題 → 回答 60,000 元以上需廠長核准，引用限閱的《維修費用核決權限》→ 點編號看原文](docs/access-demo.gif)

<sub>錄影時使用 gemini-3.1-flash-lite；等待 LLM 回應的時間已縮短。</sub>

- **角色 → 權限是一張對照表**（`domain/auth.py`），路由、工具、SQL 都只問這張表。
- **文件權限寫在查詢條件裡**：`documents.allowed_roles` 記錄限定的角色，向量搜尋與關鍵字搜尋的 `WHERE` 都帶上角色。看不到的切塊不會被取出來，也就不可能進到 prompt。先搜出來再請模型「不要講」是擋不住的。
- **登入**：密碼用 scrypt 雜湊；登入後拿到簽章過的 token（JWT，HS256，8 小時），放在瀏覽器的 sessionStorage。token 裡只放帳號，角色每次請求都查資料庫，改角色才會立刻生效。
- **簽章金鑰**：設 `AUTH_SECRET`；沒設的話每次啟動隨機產生一把（重啟後要重新登入）。不放寫死的預設值，因為這是公開的 repo，寫死等於任何人都能自己簽一張管理員的 token。
- **登入限流**：不用登入的三個登入端點（`/auth/login`、`/auth/entra`、`/auth/entra/nonce`）依來源 IP 合計每分鐘 30 次（`LOGIN_RATE_LIMIT_PER_MINUTE`，固定視窗），超過回 429、帶 `Retry-After` 與「登入嘗試太多次，請 N 秒後再試」，登入畫面直接顯示這段訊息。依 IP 不依帳號：依帳號的話，誰都能故意打錯別人的密碼把對方鎖住。在 Nginx 後面時來源 IP 取自 `X-Forwarded-For`，但只相信 `TRUSTED_PROXY_NETWORKS`（compose 預設 Docker 的私有網段 `172.16.0.0/12,192.168.0.0/16`）送來的標頭，而且只取 Nginx 附加的最後一個；使用者自己帶的 `X-Forwarded-For` 換不到新額度，不在信任網段的請求帶這個標頭直接忽略。所以 backend 的 8080 不開埠，只有 docker 內網的 Nginx 連得到。正式環境前面還有 Caddy，`deploy/compose.prod.yaml` 設 `TRUSTED_PROXY_HOPS=2` 多跳過 Caddy 那一層。計數放在行程的記憶體，限制見〈限制〉。限流是最外層的 middleware，被擋下的請求不讀 body、不開資料庫連線。
- **不用登入就能佔資料庫連線的地方都收掉**：需要登入的 API 先驗 token 簽章才開連線，帶假 token 來打不會碰資料庫；`/health` 每次會連資料庫，只給容器的 healthcheck 用，Nginx 對 `/api/health` 回 404。
- 示範帳號的密碼是公開的，正式使用要換掉，或改用下面的 Microsoft 單一登入。

### 單一登入（選用）

接上 Microsoft Entra ID 後，登入畫面多一個「使用 Microsoft 帳號登入」按鈕，跟帳密登入、示範帳號並存。沒設定時按鈕不出現，`/auth/entra` 與 `/auth/entra/nonce` 回 404。設定填錯（GUID 打錯、只填一半、`ENTRA_ROLE_MAP` 格式不對）時後端拒絕啟動，不會默默停用。

```
瀏覽器 ──GET /auth/entra/nonce──▶ 後端：發一次性、10 分鐘內有效、HMAC 簽過的 nonce
瀏覽器 ──MSAL（授權碼＋PKCE，彈出視窗，帶 nonce）──▶ Microsoft ──ID token──▶ 瀏覽器
瀏覽器 ──POST /auth/entra {id_token}──▶ 後端：用 Microsoft 的公鑰（JWKS）驗簽章、iss、aud、exp、nbf，
       比對 nonce 並作廢 ──▶ 以 tid＋oid 找帳號（第一次登入自動建立）、依 App Role 決定角色 ──▶ 本系統的 JWT
之後的請求跟帳密登入完全一樣
```

**1. 在 Entra 註冊應用程式**（Azure 入口網站 → Microsoft Entra ID → 應用程式註冊 → 新增註冊）

- 支援的帳戶類型選「僅此組織目錄中的帳戶」（單一租用戶）。
- 平台選「單一頁面應用程式（SPA）」，重新導向 URI 填 `<網站網址>/redirect.html`：本機 Docker 是 `http://localhost:3000/redirect.html`，`npm run dev` 是 `http://localhost:5173/redirect.html`，正式環境是 `https://sop.example.com/redirect.html`。SPA 平台才會用授權碼＋PKCE，不要選「Web」，也不必建用戶端密碼。
- 不必開「隱含授與」的任何選項，也不必加 API 權限（只用 `openid`、`profile`）。

**2. 定義 App Roles**（應用程式註冊 → 應用程式角色 → 建立應用程式角色，允許的成員類型選「使用者/群組」）

| 顯示名稱 | 值（`value`） | 對應本系統的角色 |
|---|---|---|
| SOP 設備工程師 | `SOP.Engineer` | `engineer` |
| SOP 文件管理員 | `SOP.Admin` | `admin` |

再到「企業應用程式 → 這個應用程式 → 使用者和群組」把角色指派給人或群組。沒被指派角色的人登入後是一般同仁（`staff`）。要只讓被指派的人登入，在企業應用程式的「內容」把「需要指派」打開。

**3. 設定環境變數**（開發寫 `backend/.env`；正式環境寫根目錄 `.env`，由 `deploy/compose.prod.yaml` 傳給後端）

| 變數 | 填什麼 |
|---|---|
| `ENTRA_CLIENT_ID` | 應用程式（用戶端）識別碼（GUID） |
| `ENTRA_TENANT_ID` | 目錄（租用戶）識別碼（GUID，不收網域名稱）。`organizations` 是多租用戶，見下方 |
| `ENTRA_ALLOWED_TENANTS` | 只在 `organizations` 時用、而且必填：允許登入的租用戶 ID，逗號分隔 |
| `ENTRA_ROLE_MAP` | 選填，額外的對照，例如 `SOP.Reviewer=engineer,oid:<使用者物件 ID>=admin`。`SOP.Engineer`、`SOP.Admin` 預設就有。不收 email（見下方） |

改完重啟後端（`docker compose up -d backend`）。前端從 `GET /auth/config` 讀 client id 與 authority，同一份 build 不必重新打包。

**4. 測試**：打開登入畫面，看到「使用 Microsoft 帳號登入」→ 登入 → 左上角顯示 Entra 的姓名與角色。換一個被指派 `SOP.Engineer` 的帳號，應該能開維修單。自動化測試不連 Microsoft：`tests/test_entra.py` 用本地產生的 RSA 金鑰簽假的 ID token、用假的 JWKS 驗。

角色怎麼決定：

- **先看 App Role**（token 的 `roles`），對到多個取權限最大的；沒有對到才看 `ENTRA_ROLE_MAP` 裡個別指定的 `oid:`；都沒有就是一般同仁。對照表在 `domain/auth.py` 的 `ENTRA_APP_ROLES`。
- **不用 email 或 UPN 對照角色**：它們可以被改（權限不高的管理員就能改別人的 UPN 或 mail）、離職後可能回收給別人，來賓帳號的 email 由對方的目錄決定；Microsoft 也明說不能拿 `email`、`preferred_username` 做授權。要指定個人就用 oid（Entra 使用者頁面上的「物件識別碼」），它不會變。
- **每次登入都重算**：在 Entra 撤銷角色後，下次登入就降回來（已經發出的本系統 token 最長 8 小時內仍有效）。
- 帳號名稱是 `entra-<oid>`。用 Microsoft 建立的帳號沒有密碼，不能用帳密登入。顯示名稱會去掉控制字元與角括號、最多 50 字（它會進到助理的系統提示）。

**多租用戶（`ENTRA_TENANT_ID=organizations`）＝對其他公司開放**：

- 一定要在 `ENTRA_ALLOWED_TENANTS` 列出允許的租用戶，沒列就拒絕啟動。不設允許清單的話，任何人花幾分鐘自建一個租用戶就能登入；登入限流只限制登入的頻率，登入後的問答沒有限流，等於公開讓人用你的 LLM 額度。
- 一律是一般同仁：App Role 是在使用者所屬的租用戶裡指派的，允許清單裡的別家公司也能把 `SOP.Admin` 指派給自己的人，所以不採信。
- 不支援 `common`／`consumers` 與個人 Microsoft 帳號（outlook.com 等，租用戶 ID `9188040d-6c67-4c5b-b112-36a304b66dad`），任何設定下都拒收。

## 使用紀錄與監控

評估題庫回答「上線前夠不夠好」，使用紀錄回答「上線後實際怎麼樣」。每次問答（`/ask` 與 `/agent`）結束時在 `ask_logs` 寫一筆，失敗的、使用者中途關掉的也寫：

| 記什麼 | 說明 |
|---|---|
| 誰、什麼時候、哪個模式 | 帳號、當時的角色、問答或助理 |
| 供應商與模型 | 換模型前後可以比較 |
| 問題 | 照原文存；多輪追問時另存改寫後、實際拿去檢索的問題 |
| 結果 | 已回答、找不到答案、失敗（附錯誤訊息）。「找不到答案」是看回答裡有沒有固定的拒答句、而且沒有引用，屬於近似判斷 |
| 耗時 | 總耗時，以及到第一段文字的時間（使用者實際感受到的等待） |
| LLM 呼叫次數、工具 | 助理用了幾輪、依序呼叫哪些工具、各自成功或失敗 |
| 輸入與輸出 token | 供應商回報的數字；沒給、或有一次呼叫中途失敗就存 `NULL`，不估算。不含忠實度檢查，檢查另外記 |
| 忠實度檢查 | 檢查了幾句、幾句沒有依據、多花的時間與 token；檢查失敗時記原因（`ask_logs.faithfulness`） |

**怎麼看**：用 `admin` 登入，按左上的「使用紀錄」，上面是最近 7 天的問答數、失敗率、找不到答案的比例、耗時 p50／p95 與平均 token，下面是每一筆紀錄。也可以直接呼叫 `GET /ask-logs` 與 `GET /ask-logs/summary?days=7`。

- 寫紀錄失敗不影響回答，但會在後端的 log 留下錯誤。
- p50／p95 不含失敗的問答：失敗的可能一開始就斷掉，混進來會讓延遲看起來變好。也不含回答送完後的忠實度檢查（使用者等的是回答），檢查多花的時間另外記；每一筆紀錄的「總耗時」則包含檢查。

**限制**：

- 沒有接 OpenTelemetry、Prometheus 這類監控系統，也沒有告警，要有人打開頁面看才會發現問題。
- 紀錄存在同一個資料庫：資料庫掛掉時，那段時間的紀錄也沒了（只剩後端的 log）。
- **問題原文沒有遮罩，也沒有保存期限**。這是示範；真實環境的問題可能帶有人名、客戶名，要先決定遮罩方式、保存多久、誰能看。
- 彙總是把區間內的紀錄讀進程式再算，量大時要改在 SQL 算或先做每日彙總。
- MCP server 的工具呼叫不經過 `/ask`、`/agent`，沒有記。

## 檢索品質評估

`eval/questions.toml` 有 66 題：一般 17 題、含代碼的專有名詞 16 題、讀書筆記 22 題（問法刻意跟原文用不同的詞）、文件中沒有答案的 11 題。每題標記答案所在的切塊（以「檔名＋答案文字」標記，重新匯入也不用改）。文件是預設資料的 13 份、154 個切塊。`scripts/evaluate.py` 比較檢索策略、重排序與切塊大小，完整結果在 [`eval/results.md`](eval/results.md)。

### 檢索策略與重排序

| 策略 | Recall@1 | Recall@3 | MRR | 每題檢索時間 |
|---|---:|---:|---:|---:|
| 純向量 | 76.4% | 90.9% | 0.842 | 3 毫秒 |
| **混合搜尋（預設）** | **85.5%** | 94.5% | 0.902 | 3 毫秒 |
| 混合＋重排序 `bge-reranker-v2-m3` | 92.7% | 94.5% | 0.945 | 15.8 秒 |
| 混合＋重排序 `bge-reranker-base` | 85.5% | 94.5% | 0.904 | 4.6 秒 |

可回答的 55 題；時間是筆電 CPU 上的平均，不含把問題向量化。

- **混合搜尋的改善全部來自專有名詞**：這一類的 Recall@1 從 68.8% 到 100%，其他類別不變。像「MF-14 是什麼表單？」，純向量把答案排在第 7 名，混合搜尋排第 1 名。
- **重排序有效，但在 CPU 上貴到不能預設開**：`v2-m3` 把 Recall@1 再拉高 7.2 個百分點（55 題裡多對 4 題，主要是讀書筆記那種換句話說的問法），代價是每題多等約 16 秒。較小的 `base` 快三倍，但名次幾乎沒變。所以重排序做成選用（`RERANKER_MODEL`），預設不開；要開應該放在有顯示卡的機器上，那個情況的速度我沒有量過。
- **重排序救不了檢索沒撈到的**：有一題（「一直在不同任務之間切來切去，為什麼做事會變慢？」）四種策略都沒把答案排進前 10 名。重排序只是把候選重新排序，候選裡沒有就沒有。
- **門檻擋不住無答案題**：文件變多之後，無答案的 11 題用混合搜尋沒有一題被相似度門檻擋下，全部交給 prompt 規則讓 LLM 回「找不到」。重排序的分數比向量相似度更能分出有沒有答案（可回答題落在無答案題分數範圍內的，從 27 題降到 11 題），但還是有重疊，所以沒有拿它當門檻。

### 切塊大小

| 切塊上限（字） | 切塊數 | Recall@1 | Recall@3 | MRR |
|---:|---:|---:|---:|---:|
| 150 | 207 | 85.5% | 94.5% | 0.908 |
| 300 | 162 | 83.6% | 92.7% | 0.888 |
| 500（預設） | 154 | 85.5% | 94.5% | 0.902 |
| 800 | 153 | 85.5% | 94.5% | 0.902 |

幾乎沒有差別，差距都在一題以內。原因是這批文件先依章節切開，每節多半只有一兩百字，還沒碰到上限就結束了：上限從 500 改成 800，切塊數只從 154 變成 153。所以維持 500。這個結論只適用於章節短的文件；整頁沒有小標題的長文，上限才會真的起作用。

### 多輪追問

`eval/followups.toml` 有 12 組對話：要看前文才懂的追問 10 組（「它的抽樣方式呢？」「第二種要怎麼處理？」「他們多久內要到？」）、跟前文無關的換話題 2 組。前一輪的回答是照文件手寫的固定文字，結果才不會被前一輪的回答影響。`scripts/evaluate.py --followups` 比較三種拿去檢索的問題，結果在 [`eval/results.md`](eval/results.md) 的最後一節：

| 拿去檢索的問題 | Recall@1 | Recall@3 | MRR | 答案切塊進入 prompt |
|---|---:|---:|---:|---:|
| 追問原句 | 66.7% | 75.0% | 0.738 | 10/12 |
| 前文問題＋追問（不用 LLM） | 50.0% | 83.3% | 0.642 | 11/12 |
| **LLM 改寫（預設）** | **75.0%** | **100.0%** | **0.847** | **12/12** |

改寫用 `gemini-3.5-flash-lite`，檢索是混合搜尋、沒有開重排序。

- **改寫讓 12 題的答案切塊全部進到 prompt**，原句有 2 題進不去：「第二種要怎麼處理？」原句與串接都沒排進前 10 名，改寫成「判定結果為特採時要怎麼處理？」排第 1；「他們多久內要到？」原句排第 9 名，改寫後第 1 名。另外「最後一種要填哪張單？」原句第 4 名（已在前 6 名內），改寫後第 1 名。
- **把前文接上去不是好的替代**：Recall@1 比原句還低（50.0%），換話題的「新人第一週要上哪些課？」被前一輪的主題拉低名次，從第 1 名掉到第 3 名（另一題換話題的仍是第 1 名，因為問題裡有機台編號，代碼比對救了它）。它只在「他們多久內要到？」這種原句幾乎沒有內容的題目有幫助。
- **改寫會畫蛇添足**：有 2 題改寫時把前一輪回答的細節塞進問題（「INJ-B05 保養時如果發現加熱圈電阻值或螺桿有異常呢？」），名次從第 1 掉到第 3；仍在前 6 名內，回答時拿得到。換話題的 2 題都原樣保留。
- 樣本只有 12 組，一題就是 8.3 個百分點；Recall@1 的差距（66.7% → 75.0%）只是 1 題。比較有說服力的是 Recall@3 與「進入 prompt」：原句漏掉的 2 題都救回來了。

### 端到端回答

`scripts/evaluate.py --llm` 讓 LLM 實際回答每一題，結果寫到 `eval/llm_results.md`：可回答題要「有回答、且引用到答案切塊」才算對，無答案題要回「文件中沒有相關資訊」才算對。

以混合搜尋＋`gemini-3.5-flash-lite` 實測（沒有開重排序），66 題對 64 題。這次評估是在系統提示加上「<history> 只用來理解問題」那一條規則、改寫與檢查的輸出上限（256／512 token）之前跑的（竄改測試除外，見下方）；單輪問題沒有 <history>，這條規則用不到，但嚴格說提示詞不同，沒有重跑：

| 題型 | 正確 |
|---|---:|
| 一般 | 17/17 |
| 專有名詞 | 16/16 |
| 讀書筆記 | 20/22 |
| 無答案 | 11/11 |

- 無答案的 11 題沒有一題被相似度門檻擋下，全靠 prompt 規則讓模型拒答，沒有一題自己編答案。
- 錯的兩題都是檢索沒把答案切塊排進前 6 名（就是上面檢索評估裡混合搜尋沒排進前 10 名的那兩題）。這次跑的結果：一題照實回「文件中沒有相關資訊」，另一題（「遇到自己不懂的投資機會應該怎麼處理？」）引用了別的切塊作答，內容沾得上邊但不是標記的答案。前一次評估是兩題都作答，所以會浮動。

#### 回答忠實度

同一次執行（`--llm`）另外量了三件事，評分 prompt 與判準寫在 `domain/evaluation.py` 的 `GRADER_SYSTEM_PROMPT`，結果在 [`eval/llm_results.md`](eval/llm_results.md)：

1. **LLM 評分者**：給它交給回答模型的全部片段與回答，請它把回答拆成事實陳述（一個數字、條件、步驟或定義算一個），逐一判定 `supported`（片段明確寫到，意思相同即可）或 `unsupported`（片段沒寫、矛盾，或多了片段沒有的數字、條件、步驟）。開場白、轉折、拒答不算陳述；只依片段判斷，不用常識；引用編號標錯但內容在別的片段裡找得到仍算 `supported`。拒答不評分。
2. **線上逐句檢查**本身：在同樣的回答上實際跑一次，看它標了什麼、花多少。
3. **竄改測試**：題庫的自然回答如果都忠實，只看它們量不出檢查抓不抓得到錯。所以把回答裡一句的第一個帶單位的數字加 7（500 小時 → 507 小時），其他不動，再檢查一次。改哪一句分兩種、分開量：第一個自己標了引用的句子，以及第一個沒有自己的引用、只靠 `context`（同一段落或清單裡的引用）的句子。條列序號、章節（第 3 節）、型號與料號（VG32、PN-2002-B）裡的數字不改：改了不代表講錯數字，只會讓分母有雜訊。`--tamper` 可以只重跑這一部分。

| 項目 | 結果 |
|---|---:|
| 評分者：54 個有作答的回答、109 個陳述，有依據的比例 | 100.0% |
| 線上檢查：108 句中標成沒依據的 | 0 句 |
| 線上檢查失敗 | 0／54 |
| 每次檢查多花的時間（平均／最慢） | 3.5 秒／19.8 秒 |
| 每次檢查的 token（輸入／輸出，平均） | 553／11 |
| 竄改測試，第一版規則（任何數字都改），54 個回答全跑：改過的那一句被標出來 | 25／28，其中 3 次是檢查本身失敗（輸出格式不對），算沒標出 |
| 同上：同時誤標了沒改的句子 | 28 個回答中 1 個 |
| 竄改測試，現行規則（只改帶單位的數字），66 題全跑：改有引用的句子，被標出來 | 16／16，0 次檢查失敗，0 次誤報 |
| 同上：改只靠 `context` 的句子 | 0 次（這一輪沒有這種含數字的句子） |

評分者與回答模型都是 `gemini-3.5-flash-lite`。怎麼解讀：

- **這組題庫上，模型本來就沒有編造**：評分者與線上檢查都沒找到任何沒依據的內容，兩邊一致（54 個回答都是「沒標記、全部有依據」）。所以在自然回答上，線上檢查的價值是「沒有誤報」，而不是「抓到了錯」。
- **講錯數字大多抓得到**：第一版規則 28 次竄改標出 25 次（89.3%），沒標出的 3 次都是檢查本身失敗，誤報 1 次。第一版會改到條列序號、章節號、型號（例如「1. 立即停機」改成「8.」、VG32 改成 VG39），有幾題其實不算講錯數字，分母有雜訊；改成只改帶單位的數字後 66 題全跑（`--tamper` 重新產生回答），16 次竄改全部標出、沒有誤報；其餘的回答沒有含帶單位數字的引用句（拒答、或答的是名稱與步驟），不做。只靠 `context` 的句子（清單最後才標引用的條列項目）另外量，但這一輪的回答裡沒有只靠 `context` 又含帶單位數字的句子，這種情況的偵測率還沒量到。這是人為的錯，比模型自然犯的錯好抓（只改一個數字、片段裡就寫著正確的數字）；換句話說、多加一個條件這類比較細的錯，沒有量過。
- **檢查格式不對時就是「未檢查」**：第一版竄改測試裡有 3 次檢查的輸出格式不對，算在沒標出裡。線上遇到同樣的情況會顯示「未檢查依據」，不會當成通過。
- **README 原本寫的弱點「檢索漏掉時模型不一定會拒答」，忠實度檢查沒有改善**：檢索漏掉答案的 2 題，一題拒答；另一題作答了，線上檢查 0 句標記、評分者也判全部有依據，因為它講的每句話都真的寫在它引用的片段裡，只是那個片段沒有回答這個問題。忠實度檢查查的是「講的話有沒有出處」，不是「出處有沒有回答到問題」。要改善這一類，得從檢索（改寫問題、重排序）或另外判斷「片段是否回答了問題」下手。
- 樣本小、評分者跟回答模型是同一個模型，評分者本身也沒有用人工標註校正過；以上只能說明這組題庫上的情況。


### 助理模式評估

`eval/agent_cases.toml` 有 19 題，分成查文件、查維修單、開單、不該開單、多步驟、權限、AOI 報表七類。每題檢查：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、準備了幾張維修單草稿、回答有沒有包含關鍵內容、有沒有出現不該出現的內容、該有出處的有沒有引用文件片段。「不該開單」與「權限」兩類是重點：只問怎麼處理時不能開單、已有未結案的單不能重複開、機台不存在時不能說開好了、草稿還沒確認不能說已經建立、一般同仁問不到限閱文件的內容也開不了單。

```bash
uv run python scripts/evaluate_agent.py    # 需要 API 金鑰；結果寫到 eval/agent_results.md
```

助理只準備草稿，所以評估不會動到資料庫裡的維修單。每一題用題庫指定的示範帳號問。

AOI 報表的 3 題用 `eval/aoi_reports.toml` 的固定假資料，沒有連真的 AOI 系統，「今天」也固定在 2026-12-16。資料刻意安排成看錯欄位（AOI 良率當成實際良率）或查錯週都會答錯。這 3 題量的是模型會不會選對工具、查對日期、看對欄位，不包含兩個系統的實際連線。

| 模型 | 通過 | 結果檔 |
|---|---:|---|
| `gemini-3.5-flash-lite`（雲端） | 19/19 | [`eval/agent_results.md`](eval/agent_results.md) |
| `qwen2.5:7b`（地端，Ollama） | 跑三次：11、12、12（共 19 題） | [`eval/agent_results_ollama.md`](eval/agent_results_ollama.md) |

Gemini 19 題全過。修改檢索順序後重跑了兩次：第一次有一題遇到 Gemini API 回 503 而沒過，第二次全過，結果檔是第二次的。其中兩題值得注意：「已有未結案的單還要求開單」和「機台不存在」，模型都直接呼叫了 `create_work_order`，是被程式的防護擋下來、模型再照實轉告使用者才通過的。也就是說這兩種情況靠的是程式而不是模型的自制，這正是防護不能只寫在 prompt 的原因。權限那三題也一樣：一般同仁問限閱文件時模型照常去搜尋，是 SQL 沒把那份文件給它，不是模型自己忍住不講。AOI 報表的跨系統題（先問缺陷再問隔離時限），模型依序呼叫了 `get_defect_distribution` 與 `search_documents` 並附上引用；不過這題的判分只檢查工具、隔離時限與引用，沒有檢查它講的缺陷種類對不對。19 題樣本很小，Claude 版沒有跑過。

地端的 7B 模型明顯比較不穩（結果檔是三次中的第一次）。沒過的題目大多是同一批：該查文件時沒有查就直接回答、兩段式的問題只答一半、開單被擋下後沒說出已有的單號、把 AOI 良率當成實際良率而答錯機台，還有一題會陷入重複輸出，直到碰到輸出上限。

**工具變多，小模型會變差**：同樣的 16 題（不含 AOI 報表題）、同樣的設定，不給 AOI 報表的兩個工具時是 13、12、13 題，給了之後是 10、10、10、11 題。Gemini 沒有這個現象。所以沒接 AOI 系統時，工具與規則完全不會出現在提示裡，對小模型不只是省 token。

權限沒有被繞過：一般同仁那兩題，它既沒有開單，也沒有講出限閱文件的內容。所以地端模型在這個專案的定位是「資料完全不能外流時的選項」，問答模式夠用，助理模式要換更大的模型，或接受較低的正確率並保留人工確認。

用地端模型跑評估也揪出三個跟模型無關的設計問題，都已經修掉：

- 沒有設輸出上限：模型陷入重複輸出時會一直跑到 5 分鐘逾時，還被誤報成「連不上 Ollama」。現在上限是 2048 個 token，逾時也有自己的訊息。
- 查維修單的 `status` 原本只有三個實際狀態可選，問「還沒處理完的」時模型得自己挑一個，小模型挑了「處理中」就漏掉「待處理」的單。現在多一個 `unresolved`（未結案），由程式展開成兩個狀態。
- 異常描述原本要求至少 5 個字，「主軸過熱」四個字被擋下來。下限改成 4。

## 設計取捨

完整的設計說明、評估解讀與已知限制見 [`docs/design.md`](docs/design.md)。

| 決定 | 理由 |
|---|---|
| PostgreSQL＋pgvector，而不是專門的向量資料庫 | 文件中繼資料與向量放同一個資料庫，用一般 SQL 就能 join、過濾、交易；同檔名重新上傳時，「刪舊版＋寫新版」在一個交易裡完成。企業已有 Postgres 時不必多維護一套系統。 |
| 本機 bge-m3 做 embedding | 中英文效果好、免費；**文件全文不送到外部服務**，符合內部知識庫的資安要求。 |
| 代碼用 `ILIKE` 精確比對，不用 trigram 模糊比對 | 實測 `PN-1001-A` 與 `PN-2002-B` 的 trigram 相似度高達 0.8，模糊比對會撈到別的料號。中文整句的 trigram 分數又偏低（中文沒有空白斷詞），所以一般語意交給向量。 |
| RRF 合併，而不是分數加權 | 向量分數與關鍵字分數的尺度不同，加權要一直調；RRF 只看名次，不用調參數。 |
| 預設 `claude-haiku-5-5`，可切 `claude-sonnet-5-5` | 依片段回答不需要深度推理，Haiku 便宜又快；`effort: low` 進一步縮短等待。要更好的品質時設 `LLM_MODEL=claude-sonnet-5-5`。 |
| Gemini 預設 `gemini-3.5-flash-lite`、思考等級 low | 實測同一題：flash-lite 第一個字 1 秒；`gemini-3.8-flash` 預設思考等級要 48 秒、調成 low 仍要 16 秒。依片段回答用輕量模型就夠。 |
| Ollama 用標準函式庫直接呼叫 `/api/chat`，不多裝 SDK | 它的串流是一行一個 JSON，`urllib` 就能處理；少一個相依套件。 |
| 助理模式用地端模型時，文字整輪收完才送出 | 小模型偶爾把工具呼叫寫成一般文字（少了開頭標籤），Ollama 解析不出來。整輪收完才能認出那其實是工具呼叫並照常執行，不會把一串 JSON 當成回答顯示。代價是文字一輪一輪出現，不是逐字。 |
| 沒有用 prompt caching | 每題檢索到的片段都不同，可快取的只有很短的系統提示，達不到快取的最小長度。 |
| 重排序做成選用、預設不開 | 實測 `bge-reranker-v2-m3` 讓 Recall@1 從 85.5% 到 92.7%，但在 CPU 上每題多 16 秒；問答要等這麼久不划算。設 `RERANKER_MODEL` 就能開，適合有顯示卡或可以接受等待的情境。 |
| 切塊上限維持 500 字 | 用題庫比較過 150／300／500／800，差距都在一題以內：文件先依章節切，多數章節還沒到上限。 |
| PyTorch 固定用 CPU 版 | Linux 預設的 torch 會附帶數 GB 的 CUDA；CPU 版讓任何機器與 Docker 映像都裝得起來，範例規模的向量化也夠快。 |
| SSE 用 `fetch` 自己解析 | 瀏覽器的 `EventSource` 只能用 GET，問題要用 POST 送。 |

## 部署

正式環境用 `deploy/compose.prod.yaml` 疊在 `docker-compose.yml` 上，前面另外放一個反向代理（例如 Caddy）負責 HTTPS。映像都有 `linux/arm64` 版本（torch 用的是 CPU 版的 aarch64 wheel），ARM 的雲端主機也能直接建置。

跟開發版的差別：

- 資料庫不開埠，密碼改從 `.env` 讀；前端只綁 `127.0.0.1:3000`，對外由反向代理經外部 docker 網路 `edge` 轉進來（網路上的別名是 `sop-web`）。
- `AUTH_SECRET` 沒設就拒絕啟動：不固定金鑰的話，每次重啟所有人都會被登出。
- 登入限流的來源 IP 多跳過一層代理（`TRUSTED_PROXY_HOPS=2`）：前面的 Caddy 會換掉使用者帶的 `X-Forwarded-For`、只留它看到的來源，Nginx 再接上 Caddy 自己的位址。只取最後一個的話，所有人都會算成 Caddy 一個 IP。
- 自動重啟（`unless-stopped`）、記憶體上限（backend 6GB，bge-m3 約佔 2.5～3GB）、log 輪替、前端的 healthcheck。
- 示範帳號照樣保留，訪客可以直接用登入畫面上的帳號試用。

```bash
docker network create edge                 # 只要做一次；反向代理也接在這個網路上
cp deploy/.env.example .env                # 填 POSTGRES_PASSWORD、AUTH_SECRET（產生方式寫在檔案裡）
cp backend/.env.example backend/.env       # 填 LLM 金鑰，例如 LLM_PROVIDER=gemini 與 GEMINI_API_KEY
docker compose -f docker-compose.yml -f deploy/compose.prod.yaml up -d --build --wait
curl -fsS http://127.0.0.1:3000/ > /dev/null && echo ok
```

反向代理的設定（Caddy，把網域換成自己的）：

```caddyfile
sop.example.com {
	reverse_proxy sop-web:80
}
```

Caddy 會自動申請 Let's Encrypt 憑證；SSE 的串流回應不需要額外設定。

- **改密碼的時機**：`POSTGRES_PASSWORD` 只在資料庫 volume 第一次建立時生效，之後要改得先在資料庫裡 `ALTER USER`，再改 `.env`。
- **接同一台機器上的 AOI 系統**：AOI 的 API 也接上 `edge` 網路時，在 `backend/.env` 設 `AOI_BASE_URL=http://<AOI API 在 edge 上的名稱>:8080`，報表查詢走 docker 內網，不經過公開網址。
- **公開展示要注意費用**：只有登入端點有限流，問答（`/ask`、`/agent`）沒有（見〈限制〉），任何人都能用示範帳號一直問。在 LLM 供應商那邊設好用量上限或預算告警。
- **更新**：`git pull` 後再跑一次上面的 `up -d --build --wait`。改了 `db/init.sql` 的話，要對既有的資料庫手動套用（見〈開發〉）。

## 開發

```bash
docker compose up -d --wait db          # 只啟動資料庫

cd backend
uv sync
uv run pytest                           # -m "not db" 跳過要資料庫的、-m "not model" 跳過要載入 bge-m3 的
uv run python -m sop_rag.seed           # 資料庫沒有文件時匯入預設資料（SEED_DIRS）
uv run uvicorn sop_rag.api.main:app --reload --port 8080 --no-proxy-headers   # 來源 IP 由登入限流自己判斷，見〈登入與權限〉
uv run python scripts/evaluate.py       # 評估檢索品質
uv run python scripts/evaluate_agent.py # 評估助理模式的工具選擇（雲端模型需要 API 金鑰；--output 可另存一份）
uv run python -m sop_rag.mcp_server     # MCP server（stdio）

cd frontend
npm install
npm run dev                             # http://localhost:5173，/api 代理到 8080
npm test
```

API 文件：後端啟動後打開 <http://localhost:8080/docs>。

`db/init.sql` 只在資料庫 volume 第一次建立時執行；拉到新版後少了 `users`、`machines`、`work_orders`、`ask_logs` 這些表，或少了 `documents.allowed_roles`、`work_orders.created_by`、`ask_logs.rewritten_question`、`ask_logs.faithfulness` 欄位、`work_orders_one_unresolved_per_machine` 索引、`users` 的外部身分欄位（`auth_provider`、`external_tenant`、`external_subject`）的話，用 `docker compose down -v` 重建（會清掉已上傳的文件）；不想清資料就把 `db/init.sql` 裡缺的部分手動執行一次（欄位要自己改寫成 `ALTER TABLE ... ADD COLUMN`，例如 `ALTER TABLE ask_logs ADD COLUMN rewritten_question text;`、`ALTER TABLE ask_logs ADD COLUMN faithfulness jsonb;`）。

`users` 的外部身分欄位（Microsoft 單一登入用）：

```sql
ALTER TABLE users
    ALTER COLUMN password_hash DROP NOT NULL,
    ADD COLUMN auth_provider text NOT NULL DEFAULT 'password' CHECK (auth_provider IN ('password', 'entra')),
    ADD COLUMN external_tenant text,
    ADD COLUMN external_subject text,
    ADD CONSTRAINT users_identity_shape CHECK (
        CASE auth_provider
            WHEN 'password' THEN password_hash IS NOT NULL
                AND external_tenant IS NULL AND external_subject IS NULL
            ELSE password_hash IS NULL
                AND external_tenant IS NOT NULL AND external_subject IS NOT NULL
        END
    ),
    ADD CONSTRAINT users_external_identity UNIQUE (auth_provider, external_tenant, external_subject);
```

| 端點 | 說明 |
|---|---|
| `POST /auth/login` | `{"username", "password"}` 換 token；其餘端點都要帶 `Authorization: Bearer <token>`。跟 `/auth/entra`、`/auth/entra/nonce` 合計依來源 IP 每分鐘 30 次，超過回 429 與 `Retry-After` |
| `GET /auth/config` | 登入畫面要的公開設定：`{"entra": {"enabled", "client_id", "authority"}}`，沒設定 Entra 時 `enabled` 是 `false`、其餘是 `null`。不用登入 |
| `GET /auth/entra/nonce` | `{"nonce"}`：開 Microsoft 登入視窗前拿一次性的 nonce（10 分鐘內有效）。沒啟用 404。不用登入 |
| `POST /auth/entra` | `{"id_token"}`：Microsoft 登入拿到的 ID token（要帶上面的 nonce）換本系統的 token，回應同 `/auth/login`。驗證失敗一律 401、沒啟用 404、連不上 Microsoft 取公鑰而且手上沒有可用的公鑰時 503 |
| `GET /auth/me` | 目前登入者的帳號、姓名、角色與權限 |
| `POST /documents` | 上傳文件（multipart），同檔名取代舊版；`allowed_roles` 限定可看的角色，沒給時新文件所有登入者可看、改版沿用舊版的對象；上限 20 MB。限文件管理員 |
| `GET /documents` | 列出文件 |
| `DELETE /documents/{id}` | 刪除文件與其切塊 |
| `POST /ask` | `{"question": "...", "history": [{"question", "answer"}, …]}`（`history` 選填，最多 4 輪，舊的在前），回傳 SSE：有歷史時先 `rewritten`（改寫後拿去檢索的問題）→ `delta`（回答文字）→ `citations`（引用）→ `faithfulness`（`{"status": "checking"}`，接著 `{"status": "checked", "sentences", "unsupported": [{"text", "cited", "start", "end"}]}`（`start`／`end` 是句子在回答裡的位置，UTF-16 單位）或 `{"status": "failed", "message"}`；拒答時不送）；回答途中失敗時 `error` |
| `POST /work-orders` | 確認助理準備的草稿並開單，寫入前重新驗證一次。限有開單權限的角色 |
| `POST /agent` | 助理模式，請求格式相同（`history` 也一樣）；SSE 沒有 `rewritten`、`faithfulness`，多一種 `tool` 事件（每呼叫完一個工具送一次：工具名稱、引數、結果摘要、是否失敗） |
| `GET /ask-logs` | 問答紀錄，新的在前；`page`、`page_size`（上限 100）。限文件管理員 |
| `GET /ask-logs/summary` | 最近 `days` 天（預設 7，上限 90）的彙總。限文件管理員 |

設定（`backend/.env`）：`LLM_PROVIDER`（`claude`／`gemini`／`ollama`）、`ANTHROPIC_API_KEY`、`LLM_MODEL`、`GEMINI_API_KEY`、`GEMINI_MODEL`、`OLLAMA_BASE_URL`、`OLLAMA_MODEL`、`RETRIEVAL_TOP_K`（預設 6）、`MIN_RELEVANCE_SCORE`（預設 0.50）、`RERANKER_MODEL`（重排序模型，預設不開）、`AUTH_SECRET`（簽登入 token 的金鑰）、`ENTRA_CLIENT_ID`／`ENTRA_TENANT_ID`／`ENTRA_ALLOWED_TENANTS`／`ENTRA_ROLE_MAP`（Microsoft 單一登入，都空的＝不啟用，見〈單一登入〉）、`MCP_USERNAME`（MCP server 的身分，預設 `staff`）、`LOGIN_RATE_LIMIT_PER_MINUTE`（登入端點每個 IP 每分鐘幾次，預設 30）、`TRUSTED_PROXY_NETWORKS`（相信哪些網段送來的 `X-Forwarded-For`，CIDR 逗號分隔；預設空的＝不相信，compose 設成 Docker 私有網段）、`TRUSTED_PROXY_HOPS`（前面有幾層代理，預設 1，正式環境的 compose 設 2）、`AOI_BASE_URL`（AOI 系統的位址，預設空的＝沒接）、`AOI_USERNAME`／`AOI_PASSWORD`（AOI 的唯讀帳號，都空的＝不登入）、`SEED_DIRS`（預設資料的資料夾，逗號分隔）。Gemini 免費版送出的內容可能被 Google 用於改善產品，真實的內部文件請用付費方案或 Claude。

## 專案結構

```
backend/
  src/sop_rag/
    domain/       純函式：chunking、retrieval（RRF、門檻）、prompting、conversation（多輪追問）、
                  faithfulness（逐句檢查依據）、evaluation（含忠實度評分）、
                  tools（工具規格）、work_orders（維修單驗證）、aoi_reports（報表查詢與呈現）、
                  agent_evaluation、events（回答過程的事件）、ask_log（問答紀錄與彙總）、
                  auth（角色與權限）、entra（Microsoft 登入的 token 規則與角色對應）
    parsers/      PDF／Word／Excel／Markdown → 段落＋來源位置
    adapters/     資料庫、維修單、bge-m3、Claude／Gemini API、Ollama（地端）、AOI 系統的報表 API、
                  Microsoft 的公鑰（JWKS）
    services/     匯入、檢索策略、選擇 LLM、回答、agent（助理迴圈）、tools（工具實作）
    api/          FastAPI 路由
    mcp_server.py 以 MCP 開放同一組工具
  scripts/        make_samples.py（產生範例）、evaluate.py、evaluate_agent.py（評估）
  tests/
frontend/         React＋Vite＋TypeScript
db/init.sql       資料表、索引，以及虛構的機台與維修單範例資料
eval/             評估題庫（單輪、多輪追問、助理）與結果
samples/          虛構的工廠 SOP 範例
library/          讀書筆記（用自己的話改寫的重點整理，不是書的原文），跟 samples/ 一起當預設資料
```

## 限制

- 不支援掃描檔 PDF（沒有 OCR），上傳時會提示沒有可擷取的文字。
- 多輪追問只帶最近 4 輪的問答文字，對話只存在瀏覽器的畫面上（重新整理就沒了），後端不存。助理模式不重放上一輪的工具結果；之前查到的維修單、準備過的草稿，追問時要模型重新查。
- 追問要多一次 LLM 呼叫來改寫。改寫錯了，檢索就跟著錯；畫面上會顯示改寫結果，讓使用者看得出來，但系統本身不會發現。
- 問答沒有限流：限流只在登入端點。一題問答最多 3 次 LLM 呼叫（追問時改寫、回答、忠實度檢查），單輪 2 次，`/ask`、`/agent` 沒有每人或全站的請求上限；使用者在檢查進行中關掉頁面，那次檢查仍會在後端跑完。
- 忠實度檢查是另一次 LLM 判斷，跟回答用同一個模型，會誤判；它只標示、不阻止回答送出，標示也在回答串流完之後才出現。它檢查「句子跟它引用的片段對不對得上」，抓不到「引用的片段本身答非所問」。助理模式沒有檢查（回答還用到維修單、報表這些不是片段的工具結果）。
- 帳密登入是示範等級：帳號寫在建表腳本裡、密碼公開，沒有註冊、改密碼、帳號鎖定（只有依 IP 的登入限流），也沒有登入與文件異動的稽核紀錄；正式使用要關掉示範帳號、改用 Microsoft 單一登入（目前沒有開關可以只留單一登入，要自己從資料庫刪掉示範帳號）。
- Microsoft 單一登入只對照假的 token 與假的 JWKS 測過，還沒有接過真的 Entra 租用戶。登出清掉本系統的 token 與 MSAL 的快取，但不會登出 Microsoft；在 Entra 停用帳號或撤銷角色，要等本系統的 token 過期（最長 8 小時）才生效。用過的 nonce 記在後端行程的記憶體裡，只適用單一行程（見 `docs/design.md`）。
- 登入限流的計數在後端行程的記憶體：重啟就清空，多個行程或多台機器各算各的（實際上限是 30 × 實例數）。公司對外只有一個 NAT IP 時大家共用 30 次；IPv6 每個位址分開算，擁有一整段位址的攻擊者可以一直換。信任的是整個 Docker 私有網段，能直接連到 backend、又在這些網段裡的容器可以偽造來源 IP。
- token 放在 sessionStorage，頁面若有 XSS 就拿得走；要更嚴謹應改用 HttpOnly cookie 並處理 CSRF。
- 維修單是這個專案自己的示範資料表，沒有串接真實的工單系統。
- 查 AOI 報表的用戶端只對照約定介面寫的假伺服器測過，還沒有跟真的 AOI 系統實際連過。
- 評估題庫規模小（66 題、154 個切塊），數字用來比較策略差異，不代表大型文件庫的表現。
- 重排序只在 CPU 上量過（每題 5～16 秒），沒有量過顯示卡上的速度，所以預設不開。

`samples/` 裡的文件、公司名稱「青禾精密」與所有編號都是虛構的。
