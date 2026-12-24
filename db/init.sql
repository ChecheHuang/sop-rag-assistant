-- 只在資料庫 volume 第一次建立時執行；改了這個檔要 `docker compose down -v` 重建才會生效。

CREATE EXTENSION IF NOT EXISTS vector;
-- pg_trgm 的 GIN 索引加速 ILIKE '%…%'，用來精確比對料號、表單代碼這類代碼，不需要額外擴充
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 示範帳號。角色決定能做什麼（對照表在 backend/src/sop_rag/domain/auth.py）：
--   staff 一般同仁：查文件、查維修單；engineer 設備工程師：加上開維修單；admin 文件管理員：再加上傳與刪除文件
CREATE TABLE users (
    username      text PRIMARY KEY,
    display_name  text NOT NULL,
    role          text NOT NULL CHECK (role IN ('staff', 'engineer', 'admin')),
    -- scrypt：「salt 的十六進位$雜湊的十六進位」，不存明碼；用 Microsoft 登入的帳號沒有密碼（NULL）
    password_hash text,
    -- 帳號從哪裡來：password 是帳密登入；entra 是 Microsoft Entra ID 單一登入第一次登入時自動建立
    auth_provider text NOT NULL DEFAULT 'password' CHECK (auth_provider IN ('password', 'entra')),
    -- 外部身分：Entra 的租用戶 ID（tid）與使用者物件 ID（oid）。不用 email 當身分，email 可以改、可以被回收給別人
    external_tenant  text,
    external_subject text,
    -- 帳密帳號一定有密碼、沒有外部身分；外部帳號反過來，不能用帳密登入
    CONSTRAINT users_identity_shape CHECK (
        CASE auth_provider
            WHEN 'password' THEN password_hash IS NOT NULL
                AND external_tenant IS NULL AND external_subject IS NULL
            ELSE password_hash IS NULL
                AND external_tenant IS NOT NULL AND external_subject IS NOT NULL
        END
    ),
    -- 同一個外部身分只對到一個帳號；第一次登入建帳號用 ON CONFLICT 靠它處理同時登入
    CONSTRAINT users_external_identity UNIQUE (auth_provider, external_tenant, external_subject)
);

-- 密碼依序是 demo-staff、demo-engineer、demo-admin（公開的示範帳號；正式使用要換掉或改接公司的單一登入）
INSERT INTO users (username, display_name, role, password_hash) VALUES
    ('staff', '王小明', 'staff', '6119c555b9dbfb3517aa4f97b25cd7c3$1d45b70384eb7c421246728981f39cc785ab4a91922e77d8a527ae97783eb961'),
    ('engineer', '李志豪', 'engineer', '713a86ab0a59c1adfdd53d2bef1cf1b8$b6511fdcf4cbc268861fe7078fef4e83bb9f7af16c3138549edbcfb2aa47bc13'),
    ('admin', '陳怡君', 'admin', '89e4aa28dcd64c234c729a6eaac82fc0$3355f06cae6c093213a68d0f854a076401ec67c6946f7ee4642c249d50fc6e2c');

CREATE TABLE documents (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- 同檔名重新上傳視為改版，取代舊的那份；唯一限制避免兩個請求同時上傳造成重複
    filename    text        NOT NULL UNIQUE,
    format      text        NOT NULL CHECK (format IN ('pdf', 'xlsx', 'docx', 'md', 'txt')),
    uploaded_at timestamptz NOT NULL DEFAULT now(),
    chunk_count integer     NOT NULL DEFAULT 0,
    -- 限定哪些角色看得到；NULL 代表所有登入者。檢索時直接寫在 WHERE 裡，看不到的切塊不會進到 prompt
    allowed_roles text[]
);

CREATE TABLE chunks (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint  NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    chunk_index integer NOT NULL,
    content     text    NOT NULL,
    -- 來源位置依格式不同：{"page": 3}、{"sheet": "料號表", "rows": [2, 15]}、{"heading": "3.2 保養步驟"}
    source      jsonb   NOT NULL,
    -- bge-m3 的輸出維度
    embedding   vector(1024) NOT NULL,
    UNIQUE (document_id, chunk_index)
);

-- bge-m3 向量已正規化，用 cosine 距離
CREATE INDEX chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX chunks_content_trgm ON chunks USING gin (content gin_trgm_ops);

-- 每次問答一筆，失敗的也記；管理員在「使用紀錄」查看
CREATE TABLE ask_logs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asked_at      timestamptz NOT NULL,
    username      text    NOT NULL REFERENCES users (username),
    -- 提問當時的角色，之後調整角色不影響舊紀錄
    role          text    NOT NULL,
    mode          text    NOT NULL CHECK (mode IN ('ask', 'agent')),
    provider      text    NOT NULL,
    model         text    NOT NULL,
    -- 照原文存，方便示範；真實環境要考慮遮罩與保存期限（問題裡可能有人名、客戶名）
    question      text    NOT NULL,
    status        text    NOT NULL CHECK (status IN ('answered', 'not_found', 'error')),
    error         text,
    total_ms      integer NOT NULL,
    -- 到第一段文字的時間；一個字都沒回就失敗時是 NULL
    first_text_ms integer,
    llm_calls     integer NOT NULL,
    -- 依呼叫順序：[{"name": "search_documents", "is_error": false}, …]
    tools         jsonb   NOT NULL,
    -- 供應商沒給就是 NULL，不估算
    input_tokens  integer,
    output_tokens integer,
    -- 多輪追問時改寫成、實際拿去檢索的問題；單輪問答與助理模式是 NULL
    rewritten_question text,
    -- 回答後的忠實度檢查：{"status": "checked"|"failed", "sentences", "unsupported", "ms",
    -- "input_tokens", "output_tokens", "error"}；沒有檢查（拒答、助理模式）是 NULL
    faithfulness  jsonb
);

CREATE INDEX ask_logs_asked_at ON ask_logs (asked_at);

-- 以下是助理模式的工具要查、要寫的廠內資料（虛構）：機台主檔與設備維修單（MF-11）

CREATE TABLE machines (
    machine_id text PRIMARY KEY,
    name       text NOT NULL,
    location   text NOT NULL
);

CREATE TABLE work_orders (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- 給人看的單號由 id 產生，不另外維護流水號
    order_no    text GENERATED ALWAYS AS ('WO-' || lpad(id::text, 5, '0')) STORED UNIQUE,
    -- 外鍵擋掉不存在的機台：模型編出來的機台編號開不了單
    machine_id  text        NOT NULL REFERENCES machines (machine_id),
    description text        NOT NULL,
    priority    text        NOT NULL CHECK (priority IN ('normal', 'urgent')),
    status      text        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'done')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    -- 開單的人：助理只準備草稿，按下確認的那個登入者才是開單人
    created_by  text        NOT NULL REFERENCES users (username)
);

CREATE INDEX work_orders_machine ON work_orders (machine_id, status);
-- 同一台機台同時只能有一張未結案的單。程式開單前會先查，但兩個人同時開的時候兩邊都查到「沒有」，
-- 只有資料庫擋得住
CREATE UNIQUE INDEX work_orders_one_unresolved_per_machine ON work_orders (machine_id)
    WHERE status IN ('open', 'in_progress');

-- 機台與 samples/設備保養SOP.pdf 的機台清單一致
INSERT INTO machines (machine_id, name, location) VALUES
    ('CNC-A01', '五軸 CNC 加工機', 'A 區'),
    ('CNC-A02', '五軸 CNC 加工機', 'A 區'),
    ('INJ-B05', '180 噸射出成型機', 'B 區'),
    ('PRS-C12', '80 噸沖床', 'C 區');

INSERT INTO work_orders (machine_id, description, priority, status, created_by) VALUES
    ('CNC-A01', '每週保養時發現主軸潤滑油位低於刻度下限，補油後兩天又下降，疑似油封滲漏', 'normal', 'open', 'engineer'),
    ('INJ-B05', '料管加熱圈第三段溫度無法升到設定值，已更換加熱圈', 'urgent', 'done', 'engineer'),
    ('PRS-C12', '沖壓時離合器有異音，待料中', 'urgent', 'in_progress', 'engineer');
