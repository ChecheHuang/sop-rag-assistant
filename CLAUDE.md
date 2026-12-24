# sop-rag-assistant

SOP 文件問答助理：上傳 PDF／Excel／Word／Markdown，以自然語言提問，Claude 回答並附引用來源；助理模式可用工具查維修單、開單，同一組工具也以 MCP server 開放。公開作品。

**完整規格、技術選型理由與兩週里程碑見 `docs/spec.md`，開工前先讀。**

## 技術

- 後端：Python 3.12、uv、FastAPI、pytest
- 資料庫：PostgreSQL＋pgvector（向量）＋pg_trgm（關鍵字），Docker Compose 啟動
- Embedding：本機 bge-m3（sentence-transformers），維度 1024；選用的重排序（`RERANKER_MODEL`，例如 `BAAI/bge-reranker-v2-m3`，預設不開）
- LLM：Claude，預設 `claude-haiku-5-5`，可用環境變數切換成 `claude-sonnet-5-5`；`LLM_PROVIDER=gemini` 改用 Gemini（`adapters/gemini.py`，預設 `gemini-3.5-flash-lite`）；`LLM_PROVIDER=ollama` 改用地端模型（`adapters/ollama.py`，預設 `qwen2.5:7b`，`docker compose --profile local-llm up -d` 啟動）
- 前端：React＋Vite＋TypeScript

## 指令

```bash
docker compose up -d --wait db          # 啟動 PostgreSQL（pgvector＋pg_trgm），第一次會跑 db/init.sql 建表（改了要對既有的資料庫手動套用，或重建）
docker compose down -v                  # 連同資料刪掉；改了 db/init.sql 後要這樣重建（也會刪掉 bge-m3 快取 volume）
docker compose up -d --build            # 全套：db＋backend＋frontend，http://localhost:3000

cd backend
uv sync                                 # 安裝相依套件（Python 3.12 由 uv 自動下載）
uv run pytest                           # 全部測試；-m "not db" 跳過要資料庫的、-m "not model" 跳過要載入 bge-m3 的
uv run ruff format . && uv run ruff check .
uv run uvicorn sop_rag.api.main:app --reload --port 8080 --no-proxy-headers   # 這台 Windows 的 8000 埠被系統保留，改用 8080；--no-proxy-headers 見下方「登入限流」
uv run python scripts/make_samples.py   # 重新產生 samples/ 的虛構 PDF／Word／Excel（Markdown 是手寫的）
uv run python scripts/evaluate.py       # 評估檢索（純向量／混合／重排序、切塊大小），寫入 eval/results.md；CPU 上約 40 分鐘
uv run python scripts/evaluate.py --llm # 改用 LLM 實際回答每一題，寫入 eval/llm_results.md；需要 API 金鑰
uv run python scripts/evaluate_agent.py # 評估助理模式（工具選擇、不該開單的情況），寫入 eval/agent_results.md；需要 API 金鑰。AOI 報表用 eval/aoi_reports.toml 的固定假資料
uv run python -m sop_rag.mcp_server     # MCP server（stdio），工具與 /agent 共用

cd frontend
npm install
npm run dev                             # http://localhost:5173，/api 代理到後端 8080
npm test                                # vitest（lib/ 的純函式）
npm run build && npm run lint
```

- 第一次載入 bge-m3 會下載約 2GB 到 `~/.cache/huggingface`；API 第一次上傳文件時才載入模型，會多等幾秒。
- 不要用 Windows 的 curl 測中文檔名上傳：它用 Big5 送檔名，存進資料庫會變亂碼（伺服器沒問題，瀏覽器送 UTF-8）。改用 `httpx` 或 Swagger UI（`/docs`）。

## 寫程式的規則

- 核心邏輯（`backend/src/sop_rag/domain/`）全部是純函式，不碰 I/O；資料庫、模型、Claude API 都放在 `adapters/`，由 `services/` 編排。
- 測試以 `domain/` 與 `parsers/` 的純函式為主，不需要 mock。
- 助理的工具：規格放 `domain/tools.py`、實作放 `services/tools.py`，`/agent` 與 MCP server 共用；模型給的引數一律先驗證，寫入類工具的限制寫在程式或資料庫，不只寫在 prompt。`/agent` 的寫入工具只出草稿，使用者確認後才由一般的 API 寫入。
- 權限：角色與權限的對照表在 `domain/auth.py`，新增權限改這張表，不要在路由或工具裡寫 `if role == ...`。文件的可見範圍一律在 SQL 過濾（`adapters/chunk_search.py` 的 `VISIBLE`），新增任何會讀切塊的查詢都要帶上。
- AOI 報表：對方系統只透過 HTTP API 讀（`adapters/aoi.py`）；沒設 `AOI_BASE_URL` 時工具、提示、MCP 都不能出現報表相關內容。測試與評估一律用假的 `AoiReports`，不連真的系統。
- 問答紀錄：`/ask` 與 `/agent` 的事件定義在 `domain/events.py`，紀錄由事件算出（`domain/ask_log.py`），不要在回答流程裡另外計時或寫紀錄。新增 LLM adapter 時要在最後送出 `TokenUsage`（或放進 `ModelTurn.usage`），拿不到的欄位給 `None`，不要估算。
- 登入限流：來源 IP 只由 `domain/login_rate_limit.py` 的 `client_address` 判斷，uvicorn 一律加 `--no-proxy-headers`（不然它預設會相信 127.0.0.1 送來的 `X-Forwarded-For`，Vite 開發代理會原樣轉送使用者帶的標頭）。需要登入的路由拿連線用 `UserConn`（先驗 token 簽章才開連線），不要直接用 `Conn`。
- 示範帳號 `staff`／`engineer`／`admin`，密碼是 `demo-` 加帳號；測試用 `tests/conftest.py` 的 `headers_for` 取得登入標頭。
- 前端：不能用 React 狀態的純邏輯放 `frontend/src/lib/`（附 vitest 測試）；呼叫後端集中在 `src/api.ts`。
- 兩個以上參數一律用具名參數（Python 用 keyword-only，`def f(*, a, b)`）。
- 只在複雜邏輯加註解，註解寫「為什麼」，用正體中文；README 也用正體中文。
- `samples/` 只放自己寫的虛構文件，不放任何真實公司的資料。
- `library/` 放讀書筆記：只放用自己的話改寫的重點，不放書的原文。它跟 `samples/` 一起是預設資料（`python -m sop_rag.seed`，資料庫沒有文件時才匯入），也是評估用的文件：`evaluate.py` 會重新匯入這兩個資料夾，資料庫裡有其他文件時會提醒。改了這兩個資料夾的內容要重跑評估並更新 README 的數字。
- API key 放 `.env`，建立專案時就把 `.env` 加進 `.gitignore`，不要 commit。
- commit 一律用 GitHub noreply 信箱，不寫公司名稱或品牌。
