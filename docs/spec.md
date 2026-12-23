# SOP 文件問答助理：規格與兩週計畫

> 2026-12-14 規劃。

## 一句話

上傳公司內部的 SOP 文件（PDF、Excel、Word、Markdown），用自然語言提問，系統從文件中找出相關段落，由 Claude 回答，**每句回答都附上引用來源（檔名、頁碼或工作表與列）**，點開可以看到原文。

## 功能範圍

### 必做（第 1 週）

| 功能 | 說明 |
|---|---|
| 上傳文件 | PDF、Excel（.xlsx）、Word（.docx）、Markdown／純文字 |
| 解析與切塊 | 每個切塊保留來源位置：PDF 的頁碼、Excel 的工作表與列範圍、Word／Markdown 的章節標題 |
| 向量化與儲存 | 本機 bge-m3 產生向量，存進 PostgreSQL＋pgvector |
| 問答 | 檢索相關切塊，交給 Claude 回答，以串流（SSE）回傳 |
| 引用來源 | 回答中標註 `[1]`、`[2]`，對應到切塊；前端點擊可看原文段落 |
| 找不到就說找不到 | 檢索結果分數太低或內容無關時，回答「文件中沒有相關資訊」，不讓模型自己編 |
| 文件管理 | 列出已上傳文件、刪除文件（連同切塊一起刪） |
| 前端 | React＋Vite：上傳區、文件清單、問答畫面、引用原文側欄 |

### 進階（第 2 週）

| 功能 | 說明 |
|---|---|
| 混合搜尋 | 向量搜尋＋關鍵字搜尋，用 RRF（Reciprocal Rank Fusion）合併排名。料號、機台編號、表單代碼這類專有名詞，向量搜尋常常找不準，要靠關鍵字補 |
| 檢索品質評估 | 一組問題與標準答案所在切塊，量測 Recall@k、MRR；比較「純向量」與「混合搜尋」的差異，結果寫進 README |
| Docker Compose | `docker compose up` 一個指令啟動資料庫、後端、前端 |

### 不做

- 多輪對話（追問需要改寫問題，複雜度高，之後有空再加）
- 登入與權限
- 雲端部署
- OCR（掃描檔 PDF 不支援，README 註明）

## 技術選型

| 項目 | 選擇 | 理由 |
|---|---|---|
| 語言與套件管理 | Python 3.12＋uv | uv 是目前主流，一個工具管 Python 版本、虛擬環境與鎖定檔 |
| 後端框架 | FastAPI | 非同步、型別提示、內建 OpenAPI 文件 |
| 資料庫 | PostgreSQL＋pgvector | 文件中繼資料和向量放在同一個資料庫，用一般 SQL 就能做過濾與 join；企業已經有 Postgres 時，不必多維護一套專門的向量資料庫 |
| 關鍵字搜尋 | Postgres `pg_trgm` | Postgres 內建的全文檢索不會斷中文詞；`pg_trgm` 的 GIN 索引加速 `ILIKE` 精確比對，不用另外裝擴充。實作上只對問題中的料號、表單代碼這類英數代碼比對；曾試過用 `word_similarity` 比整句中文問題，一般問題的 Recall@1 反而從 92.9% 降到 85.7%（整句含大量虛詞、雜訊高），所以沒有採用 |
| Embedding | 本機 bge-m3（sentence-transformers） | 開源、中英文效果好、免費；**文件不送到外部服務**，符合企業內部知識庫的資安需求。向量維度 1024 |
| LLM | Claude，預設 `claude-haiku-5-5`，設定檔可改 `claude-sonnet-5-5` | Haiku 便宜快速，適合日常問答；需要更好的品質時切 Sonnet |
| 文件解析 | pypdf（PDF）、openpyxl（Excel）、python-docx（Word） | 都是寬鬆授權。PyMuPDF 解析品質較好但是 AGPL，公開作品先避開 |
| 前端 | React＋Vite＋TypeScript | 熟悉的技術棧，開發速度快 |
| 測試 | pytest | |

## 架構

依「Actions／Calculations／Data」分層：核心邏輯都是純函式，I/O 推到最外層。

```
sop-rag-assistant/
├─ backend/                 uv 專案
│  ├─ src/sop_rag/
│  │  ├─ domain/            純函式（Calculations），不碰 I/O
│  │  │  ├─ chunking.py     切塊規則、來源位置
│  │  │  ├─ retrieval.py    RRF 合併、分數門檻
│  │  │  ├─ prompting.py    組 prompt、解析回答中的引用編號
│  │  │  └─ evaluation.py   Recall@k、MRR
│  │  ├─ parsers/           檔案 → 文字段落＋來源位置（讀檔是 Action，轉換抽成純函式）
│  │  ├─ adapters/          外部 I/O：資料庫、embedding 模型、Claude API
│  │  ├─ services/          流程編排：匯入文件、回答問題
│  │  └─ api/               FastAPI 路由
│  └─ tests/                以 domain/ 與 parsers/ 的純函式為主，不需要 mock
├─ frontend/                React＋Vite
├─ eval/                    評估題庫與執行腳本
├─ samples/                 範例 SOP 文件（自己寫的虛構內容）
├─ docker-compose.yml
└─ docs/spec.md             本文件
```

### 資料表（草稿）

- `documents`：id、檔名、格式、上傳時間、切塊數
- `chunks`：id、document_id、內容、來源位置（JSON：頁碼／工作表與列／章節）、向量 `vector(1024)`；內容欄位建 `pg_trgm` GIN 索引、向量欄位建 HNSW 索引

### 問答流程

1. 問題 → bge-m3 向量
2. 向量搜尋取前 k 筆；第 2 週起同時做關鍵字搜尋，用 RRF 合併
3. 最高分低於門檻 → 直接回「文件中沒有相關資訊」，不呼叫 Claude
4. 把切塊編號後放進 prompt，要求 Claude 只根據切塊回答、每句標引用編號
5. 串流回傳回答；結束後回傳引用編號對應的切塊與來源位置

## 範例資料

**不用任何真實公司的文件**。自己寫 3～5 份虛構的工廠 SOP 放在 `samples/`，例如：

- 設備保養 SOP（PDF，多頁，有機台編號）
- 不良品處理流程（Word）
- 料號與檢驗標準對照表（Excel，用來測關鍵字搜尋）
- 新人到職須知（Markdown）

評估題庫也從這些文件出題，大約 20～30 題，涵蓋「一般問題」「專有名詞查詢」「文件中沒有答案的問題」三類。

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
