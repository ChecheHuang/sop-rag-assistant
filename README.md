# SOP 文件問答助理

[![CI](https://github.com/ChecheHuang/sop-rag-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/ChecheHuang/sop-rag-assistant/actions/workflows/ci.yml)

上傳公司內部的 SOP 文件（PDF、Word、Excel、Markdown），用自然語言提問，系統從文件中找出相關段落交給 LLM（預設 Claude，可切換 Gemini，或地端的 Ollama）回答。**每句回答都附上引用來源**（檔名＋頁碼／章節／工作表與列），點一下就能看到原文；文件裡沒有的，直接回答「文件中沒有相關資訊」。

![操作：以文件管理員登入 → 上傳 Excel → 問料號 PN-2002-B → 串流回答附引用編號 → 點編號在右側看原文與列號](docs/demo.gif)

## 特色

- **四種格式，保留來源位置**：PDF 記頁碼、Word／Markdown 記完整章節路徑（「4 處理流程 > 4.2 隔離」）、Excel 記工作表與列號，每列寫成「欄名：值」再切塊。
- **混合搜尋**：向量搜尋負責語意，關鍵字精確比對負責料號、表單代碼這類專有名詞，用 RRF 合併排名。有評估數字佐證（見下方）。
- **可選的重排序**：混合搜尋後可以再用 cross-encoder 重新排序（`RERANKER_MODEL`）。有量過效果與代價，預設不開（見下方評估）。
- **降低幻覺的三道關卡**：相似度門檻擋掉明顯無關的問題（不呼叫 LLM）→ prompt 規定只能根據片段回答、每句標引用 → 解析回答中的引用編號，丟掉超出範圍的編號。
- **文件不外流**：embedding 用本機的 bge-m3，用雲端 LLM 時只有「問題＋檢索到的幾個片段」會送出去；改用地端模型（Ollama）就連這些也不離開自己的網路。
- **LLM 可切換**：預設 Claude；`LLM_PROVIDER=gemini` 改用 Gemini（有免費額度，方便試用）；`LLM_PROVIDER=ollama` 改用地端模型。核心邏輯不依賴特定供應商，新增一家只要多一個 adapter。
- **串流回答**：SSE 一段一段送到前端，回答完再送引用清單。
- **助理模式（工具呼叫）**：除了查文件，模型還能查設備維修單、準備維修單草稿，自己決定要用哪些工具、可以連續用好幾個；每一步都顯示在畫面上。
- **串接另一套系統的報表（選用）**：接上「AOI 不良品追蹤系統」的 HTTP API 後，助理多兩個唯讀工具，可以查良率與缺陷分布，再接著查 SOP 說明怎麼處理。沒設定位址就完全不出現。
- **開單要人按確認**：助理只準備草稿，使用者在畫面上按「確認開單」才會寫入資料庫。
- **登入與角色權限**：三種角色（一般同仁、設備工程師、文件管理員）決定誰能開單、誰能上傳刪除文件；文件可以限定角色，檢索時在 SQL 就濾掉看不到的，不靠 prompt。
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

1. 問題用 bge-m3 轉成向量。
2. **向量搜尋**（pgvector HNSW，cosine）與**關鍵字搜尋**（問題中的代碼以 `ILIKE` 精確比對，pg_trgm GIN 索引加速）各取 20 筆候選，用 **RRF** 合併後取前 6 筆。
3. 留下向量相似度 ≥ 0.50、或精確比對到代碼的切塊；一筆都沒有就直接回「文件中沒有相關資訊」，不呼叫 LLM。
4. 片段編號後放進 prompt，要求 LLM 只根據片段回答、每句標 `[n]`；片段內容會先跳脫，避免文件裡的文字冒充指令。
5. 以 SSE 串流回答；結束後解析回答中出現的編號，回傳對應切塊的檔名、位置與原文。

### 助理模式

問答模式的流程是寫死的（一定先檢索再回答）；助理模式把「下一步做什麼」交給模型決定。

![助理模式：以設備工程師登入，助理先搜尋文件回答異常處理步驟並附引用，再準備維修單草稿；按下「確認開單」才建立。第二題要求重複開單，被程式擋下並標紅](docs/agent-demo.gif)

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

- **角色 → 權限是一張對照表**（`domain/auth.py`），路由、工具、SQL 都只問這張表。
- **文件權限寫在查詢條件裡**：`documents.allowed_roles` 記錄限定的角色，向量搜尋與關鍵字搜尋的 `WHERE` 都帶上角色。看不到的切塊不會被取出來，也就不可能進到 prompt。先搜出來再請模型「不要講」是擋不住的。
- **登入**：密碼用 scrypt 雜湊；登入後拿到簽章過的 token（JWT，HS256，8 小時），放在瀏覽器的 sessionStorage。token 裡只放帳號，角色每次請求都查資料庫，改角色才會立刻生效。
- **簽章金鑰**：設 `AUTH_SECRET`；沒設的話每次啟動隨機產生一把（重啟後要重新登入）。不放寫死的預設值，因為這是公開的 repo，寫死等於任何人都能自己簽一張管理員的 token。
- 示範帳號的密碼是公開的，正式使用要換掉，或改接公司的單一登入。

## 使用紀錄與監控

評估題庫回答「上線前夠不夠好」，使用紀錄回答「上線後實際怎麼樣」。每次問答（`/ask` 與 `/agent`）結束時在 `ask_logs` 寫一筆，失敗的、使用者中途關掉的也寫：

| 記什麼 | 說明 |
|---|---|
| 誰、什麼時候、哪個模式 | 帳號、當時的角色、問答或助理 |
| 供應商與模型 | 換模型前後可以比較 |
| 問題 | 照原文存 |
| 結果 | 已回答、找不到答案、失敗（附錯誤訊息）。「找不到答案」是看回答裡有沒有固定的拒答句、而且沒有引用，屬於近似判斷 |
| 耗時 | 總耗時，以及到第一段文字的時間（使用者實際感受到的等待） |
| LLM 呼叫次數、工具 | 助理用了幾輪、依序呼叫哪些工具、各自成功或失敗 |
| 輸入與輸出 token | 供應商回報的數字；沒給、或有一次呼叫中途失敗就存 `NULL`，不估算 |

**怎麼看**：用 `admin` 登入，按左上的「使用紀錄」，上面是最近 7 天的問答數、失敗率、找不到答案的比例、耗時 p50／p95 與平均 token，下面是每一筆紀錄。也可以直接呼叫 `GET /ask-logs` 與 `GET /ask-logs/summary?days=7`。

- 寫紀錄失敗不影響回答，但會在後端的 log 留下錯誤。
- p50／p95 不含失敗的問答：失敗的可能一開始就斷掉，混進來會讓延遲看起來變好。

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

### 端到端回答

`scripts/evaluate.py --llm` 讓 LLM 實際回答每一題，結果寫到 `eval/llm_results.md`：可回答題要「有回答、且引用到答案切塊」才算對，無答案題要回「文件中沒有相關資訊」才算對。

以混合搜尋＋`gemini-3.5-flash-lite` 實測（沒有開重排序），66 題對 64 題：

| 題型 | 正確 |
|---|---:|
| 一般 | 17/17 |
| 專有名詞 | 16/16 |
| 讀書筆記 | 20/22 |
| 無答案 | 11/11 |

- 無答案的 11 題沒有一題被相似度門檻擋下，全靠 prompt 規則讓模型拒答，沒有一題自己編答案。
- 錯的兩題都是檢索沒把答案切塊排進前 6 名（就是上面檢索評估裡混合搜尋沒排進前 10 名的那兩題）。這兩題模型都引用了別的切塊作答，內容沾得上邊但不是標記的答案；其中一題在前一次評估時是照實回「文件中沒有相關資訊」。也就是說，檢索漏掉時模型不一定會拒答，而且每次不一定相同，這是目前的弱點。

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

## 開發

```bash
docker compose up -d --wait db          # 只啟動資料庫

cd backend
uv sync
uv run pytest                           # -m "not db" 跳過要資料庫的、-m "not model" 跳過要載入 bge-m3 的
uv run python -m sop_rag.seed           # 資料庫沒有文件時匯入預設資料（SEED_DIRS）
uv run uvicorn sop_rag.api.main:app --reload --port 8080
uv run python scripts/evaluate.py       # 評估檢索品質
uv run python scripts/evaluate_agent.py # 評估助理模式的工具選擇（雲端模型需要 API 金鑰；--output 可另存一份）
uv run python -m sop_rag.mcp_server     # MCP server（stdio）

cd frontend
npm install
npm run dev                             # http://localhost:5173，/api 代理到 8080
npm test
```

API 文件：後端啟動後打開 <http://localhost:8080/docs>。

`db/init.sql` 只在資料庫 volume 第一次建立時執行；拉到新版後少了 `users`、`machines`、`work_orders`、`ask_logs` 這些表，或少了 `documents.allowed_roles`、`work_orders.created_by` 欄位、`work_orders_one_unresolved_per_machine` 索引的話，用 `docker compose down -v` 重建（會清掉已上傳的文件）；不想清資料就把 `db/init.sql` 裡缺的部分手動執行一次（欄位要自己改寫成 `ALTER TABLE ... ADD COLUMN`）。

| 端點 | 說明 |
|---|---|
| `POST /auth/login` | `{"username", "password"}` 換 token；其餘端點都要帶 `Authorization: Bearer <token>` |
| `GET /auth/me` | 目前登入者的帳號、姓名、角色與權限 |
| `POST /documents` | 上傳文件（multipart），同檔名取代舊版；`allowed_roles` 限定可看的角色，沒給時新文件所有登入者可看、改版沿用舊版的對象；上限 20 MB。限文件管理員 |
| `GET /documents` | 列出文件 |
| `DELETE /documents/{id}` | 刪除文件與其切塊 |
| `POST /ask` | `{"question": "..."}`，回傳 SSE：`delta`（回答文字）→ `citations`（引用）；失敗時 `error` |
| `POST /work-orders` | 確認助理準備的草稿並開單，寫入前重新驗證一次。限有開單權限的角色 |
| `POST /agent` | 助理模式，請求格式相同；SSE 多一種 `tool` 事件（每呼叫完一個工具送一次：工具名稱、引數、結果摘要、是否失敗） |
| `GET /ask-logs` | 問答紀錄，新的在前；`page`、`page_size`（上限 100）。限文件管理員 |
| `GET /ask-logs/summary` | 最近 `days` 天（預設 7，上限 90）的彙總。限文件管理員 |

設定（`backend/.env`）：`LLM_PROVIDER`（`claude`／`gemini`／`ollama`）、`ANTHROPIC_API_KEY`、`LLM_MODEL`、`GEMINI_API_KEY`、`GEMINI_MODEL`、`OLLAMA_BASE_URL`、`OLLAMA_MODEL`、`RETRIEVAL_TOP_K`（預設 6）、`MIN_RELEVANCE_SCORE`（預設 0.50）、`RERANKER_MODEL`（重排序模型，預設不開）、`AUTH_SECRET`（簽登入 token 的金鑰）、`MCP_USERNAME`（MCP server 的身分，預設 `staff`）、`AOI_BASE_URL`（AOI 系統的位址，預設空的＝沒接）、`AOI_USERNAME`／`AOI_PASSWORD`（AOI 的唯讀帳號，都空的＝不登入）、`SEED_DIRS`（預設資料的資料夾，逗號分隔）。Gemini 免費版送出的內容可能被 Google 用於改善產品，真實的內部文件請用付費方案或 Claude。

## 專案結構

```
backend/
  src/sop_rag/
    domain/       純函式：chunking、retrieval（RRF、門檻）、prompting、evaluation、
                  tools（工具規格）、work_orders（維修單驗證）、aoi_reports（報表查詢與呈現）、
                  agent_evaluation、events（回答過程的事件）、ask_log（問答紀錄與彙總）
    parsers/      PDF／Word／Excel／Markdown → 段落＋來源位置
    adapters/     資料庫、維修單、bge-m3、Claude／Gemini API、Ollama（地端）、AOI 系統的報表 API
    services/     匯入、檢索策略、選擇 LLM、回答、agent（助理迴圈）、tools（工具實作）
    api/          FastAPI 路由
    mcp_server.py 以 MCP 開放同一組工具
  scripts/        make_samples.py（產生範例）、evaluate.py、evaluate_agent.py（評估）
  tests/
frontend/         React＋Vite＋TypeScript
db/init.sql       資料表、索引，以及虛構的機台與維修單範例資料
eval/             評估題庫與結果
samples/          虛構的工廠 SOP 範例
library/          讀書筆記（用自己的話改寫的重點整理，不是書的原文），跟 samples/ 一起當預設資料
```

## 限制

- 不支援掃描檔 PDF（沒有 OCR），上傳時會提示沒有可擷取的文字。
- 每個問題獨立回答，不支援多輪追問。
- 登入是示範等級：帳號寫在建表腳本裡、密碼公開，沒有註冊、改密碼、登入次數限制，也沒有登入與文件異動的稽核紀錄；正式使用要改接公司的單一登入。
- token 放在 sessionStorage，頁面若有 XSS 就拿得走；要更嚴謹應改用 HttpOnly cookie 並處理 CSRF。
- 維修單是這個專案自己的示範資料表，沒有串接真實的工單系統。
- 查 AOI 報表的用戶端只對照約定介面寫的假伺服器測過，還沒有跟真的 AOI 系統實際連過。
- 評估題庫規模小（66 題、154 個切塊），數字用來比較策略差異，不代表大型文件庫的表現。
- 重排序只在 CPU 上量過（每題 5～16 秒），沒有量過顯示卡上的速度，所以預設不開。

`samples/` 裡的文件、公司名稱「青禾精密」與所有編號都是虛構的。
