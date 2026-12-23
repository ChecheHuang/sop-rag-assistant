# SOP 文件問答助理

[![CI](https://github.com/ChecheHuang/sop-rag-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/ChecheHuang/sop-rag-assistant/actions/workflows/ci.yml)

上傳公司內部的 SOP 文件（PDF、Word、Excel、Markdown），用自然語言提問，系統從文件中找出相關段落交給 LLM（預設 Claude，可切換 Gemini）回答。**每句回答都附上引用來源**（檔名＋頁碼／章節／工作表與列），點一下就能看到原文；文件裡沒有的，直接回答「文件中沒有相關資訊」。

![操作：上傳 Excel → 問料號 PN-2002-B → 串流回答附引用編號 → 點編號在右側看原文與列號](docs/demo.gif)

## 特色

- **四種格式，保留來源位置**：PDF 記頁碼、Word／Markdown 記完整章節路徑（「4 處理流程 > 4.2 隔離」）、Excel 記工作表與列號，每列寫成「欄名：值」再切塊。
- **混合搜尋**：向量搜尋負責語意，關鍵字精確比對負責料號、表單代碼這類專有名詞，用 RRF 合併排名。有評估數字佐證（見下方）。
- **降低幻覺的三道關卡**：相似度門檻擋掉明顯無關的問題（不呼叫 LLM）→ prompt 規定只能根據片段回答、每句標引用 → 解析回答中的引用編號，丟掉超出範圍的編號。
- **文件不外流**：embedding 用本機的 bge-m3，只有「問題＋檢索到的幾個片段」會送到 LLM API。
- **LLM 可切換**：預設 Claude，設 `LLM_PROVIDER=gemini` 改用 Gemini（有免費額度，方便試用）；核心邏輯不依賴特定供應商，新增一家只要多一個 adapter。
- **串流回答**：SSE 一段一段送到前端，回答完再送引用清單。

## 快速開始（Docker）

```bash
cp backend/.env.example backend/.env    # 填入 ANTHROPIC_API_KEY；或設 LLM_PROVIDER=gemini 並填入 GEMINI_API_KEY
docker compose up -d --build
```

打開 <http://localhost:3000>，上傳 `samples/` 裡的範例文件後就能提問，例如「不良品要在多久內移到隔離區？」「PN-2002-B 的檢驗標準是什麼？」。

> 第一次啟動會下載 bge-m3 模型（約 2GB）到 Docker volume，需要幾分鐘；`docker compose logs -f backend` 可以看進度。之後啟動會直接使用快取。

## 架構

```mermaid
flowchart LR
    subgraph 瀏覽器
        UI[React 前端<br/>上傳・問答・引用原文]
    end
    subgraph 後端["後端（FastAPI）"]
        API[api/<br/>路由・SSE]
        SVC[services/<br/>匯入・檢索・回答]
        DOM[domain/<br/>純函式：切塊・RRF・prompt・引用・評估]
        PAR[parsers/<br/>PDF・Word・Excel・Markdown]
        ADP[adapters/<br/>資料庫・embedding・LLM]
    end
    DB[(PostgreSQL<br/>pgvector＋pg_trgm)]
    EMB[bge-m3<br/>本機模型]
    LLM[Claude／Gemini API]

    UI -- "/api（nginx 代理）" --> API
    API --> SVC
    SVC --> DOM
    SVC --> PAR
    SVC --> ADP
    ADP --> DB
    ADP --> EMB
    ADP --> LLM
```

程式依「Actions／Calculations／Data」分層：切塊、RRF、組 prompt、解析引用、評估指標都是 `domain/` 裡的純函式，不碰 I/O，測試不需要 mock；資料庫、模型、LLM API 集中在 `adapters/`，由 `services/` 編排。

### 問答流程

1. 問題用 bge-m3 轉成向量。
2. **向量搜尋**（pgvector HNSW，cosine）與**關鍵字搜尋**（問題中的代碼以 `ILIKE` 精確比對，pg_trgm GIN 索引加速）各取 20 筆候選，用 **RRF** 合併後取前 6 筆。
3. 留下向量相似度 ≥ 0.50、或精確比對到代碼的切塊；一筆都沒有就直接回「文件中沒有相關資訊」，不呼叫 LLM。
4. 片段編號後放進 prompt，要求 LLM 只根據片段回答、每句標 `[n]`；片段內容會先跳脫，避免文件裡的文字冒充指令。
5. 以 SSE 串流回答；結束後解析回答中出現的編號，回傳對應切塊的檔名、位置與原文。

## 檢索品質評估

`eval/questions.toml` 是從範例文件出的 36 題：一般問題 14 題、含代碼的專有名詞問題 14 題、文件中沒有答案的 8 題。每題標記答案所在的切塊（以「檔名＋答案文字」標記，重新匯入也不用改）。`scripts/evaluate.py` 比較兩種檢索策略，完整結果在 [`eval/results.md`](eval/results.md)。

| 題型 | 策略 | Recall@1 | Recall@3 | MRR |
|---|---|---:|---:|---:|
| 專有名詞（14 題） | 純向量 | 71.4% | 100.0% | 0.833 |
| 專有名詞（14 題） | **混合搜尋** | **100.0%** | 100.0% | **1.000** |
| 一般（14 題） | 純向量 | 92.9% | 100.0% | 0.964 |
| 一般（14 題） | 混合搜尋 | 92.9% | 100.0% | 0.964 |

- 混合搜尋把專有名詞問題「答案排第一」的比例從 71.4% 拉到 100%，一般問題不受影響。像「HR-03 是什麼文件？」「什麼情況要填 MF-11？」，純向量把答案排在第 3 名，混合搜尋排第 1 名。
- 範例文件只有 27 個切塊，所以兩種策略的 Recall@3、Recall@5 都是 100%；差異在答案排得多前面。答案排越前面，越不容易被不相關的片段干擾。
- 門檻的限制：實測相關問題的最高相似度是 0.56～0.76，無關問題是 0.44～0.62，**兩者重疊**。所以門檻只用來擋明顯無關的問題（如「今天天氣如何」），其餘交給 prompt 規則讓 LLM 回「找不到」。

### 端到端回答

`scripts/evaluate.py --llm` 讓 LLM 實際回答每一題：可回答題要「有回答、且引用到答案切塊」才算對，無答案題要回「文件中沒有相關資訊」才算對。以混合搜尋＋`gemini-3.5-flash-lite` 實測：

| 題型 | 正確 |
|---|---:|
| 一般 | 14/14 |
| 專有名詞 | 14/14 |
| 無答案 | 8/8 |

無答案題裡有 7 題通過了相似度門檻（例如「INJ-B05 的採購價格」精確比對到機台編號），全靠 prompt 規則讓模型拒答，沒有一題自己編答案。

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
| 沒有用 prompt caching | 每題檢索到的片段都不同，可快取的只有很短的系統提示，達不到快取的最小長度。 |
| PyTorch 固定用 CPU 版 | Linux 預設的 torch 會附帶數 GB 的 CUDA；CPU 版讓任何機器與 Docker 映像都裝得起來，範例規模的向量化也夠快。 |
| SSE 用 `fetch` 自己解析 | 瀏覽器的 `EventSource` 只能用 GET，問題要用 POST 送。 |

## 開發

```bash
docker compose up -d --wait db          # 只啟動資料庫

cd backend
uv sync
uv run pytest                           # -m "not db" 跳過要資料庫的、-m "not model" 跳過要載入 bge-m3 的
uv run uvicorn sop_rag.api.main:app --reload --port 8080
uv run python scripts/evaluate.py       # 評估檢索品質

cd frontend
npm install
npm run dev                             # http://localhost:5173，/api 代理到 8080
npm test
```

API 文件：後端啟動後打開 <http://localhost:8080/docs>。

| 端點 | 說明 |
|---|---|
| `POST /documents` | 上傳文件（multipart），同檔名取代舊版；上限 20 MB |
| `GET /documents` | 列出文件 |
| `DELETE /documents/{id}` | 刪除文件與其切塊 |
| `POST /ask` | `{"question": "..."}`，回傳 SSE：`delta`（回答文字）→ `citations`（引用）；失敗時 `error` |

設定（`backend/.env`）：`LLM_PROVIDER`（`claude`／`gemini`）、`ANTHROPIC_API_KEY`、`LLM_MODEL`、`GEMINI_API_KEY`、`GEMINI_MODEL`、`RETRIEVAL_TOP_K`（預設 6）、`MIN_RELEVANCE_SCORE`（預設 0.50）。Gemini 免費版送出的內容可能被 Google 用於改善產品，真實的內部文件請用付費方案或 Claude。

## 專案結構

```
backend/
  src/sop_rag/
    domain/       純函式：chunking、retrieval（RRF、門檻）、prompting、evaluation
    parsers/      PDF／Word／Excel／Markdown → 段落＋來源位置
    adapters/     資料庫、bge-m3、Claude／Gemini API
    services/     匯入、檢索策略、選擇 LLM、回答
    api/          FastAPI 路由
  scripts/        make_samples.py（產生範例）、evaluate.py（評估）
  tests/
frontend/         React＋Vite＋TypeScript
db/init.sql       資料表與索引
eval/             評估題庫與結果
samples/          虛構的工廠 SOP 範例
```

## 限制

- 不支援掃描檔 PDF（沒有 OCR），上傳時會提示沒有可擷取的文字。
- 每個問題獨立回答，不支援多輪追問。
- 沒有登入與權限控管。
- 評估題庫規模小（36 題、27 個切塊），數字用來比較策略差異，不代表大型文件庫的表現。

`samples/` 裡的文件、公司名稱「青禾精密」與所有編號都是虛構的。
