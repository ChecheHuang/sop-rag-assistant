-- 只在資料庫 volume 第一次建立時執行；改了這個檔要 `docker compose down -v` 重建才會生效。

CREATE EXTENSION IF NOT EXISTS vector;
-- pg_trgm 的 GIN 索引加速 ILIKE '%…%'，用來精確比對料號、表單代碼這類代碼，不需要額外擴充
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE documents (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- 同檔名重新上傳視為改版，取代舊的那份；唯一限制避免兩個請求同時上傳造成重複
    filename    text        NOT NULL UNIQUE,
    format      text        NOT NULL CHECK (format IN ('pdf', 'xlsx', 'docx', 'md', 'txt')),
    uploaded_at timestamptz NOT NULL DEFAULT now(),
    chunk_count integer     NOT NULL DEFAULT 0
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
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX work_orders_machine ON work_orders (machine_id, status);

-- 機台與 samples/設備保養SOP.pdf 的機台清單一致
INSERT INTO machines (machine_id, name, location) VALUES
    ('CNC-A01', '五軸 CNC 加工機', 'A 區'),
    ('CNC-A02', '五軸 CNC 加工機', 'A 區'),
    ('INJ-B05', '180 噸射出成型機', 'B 區'),
    ('PRS-C12', '80 噸沖床', 'C 區');

INSERT INTO work_orders (machine_id, description, priority, status) VALUES
    ('CNC-A01', '每週保養時發現主軸潤滑油位低於刻度下限，補油後兩天又下降，疑似油封滲漏', 'normal', 'open'),
    ('INJ-B05', '料管加熱圈第三段溫度無法升到設定值，已更換加熱圈', 'urgent', 'done'),
    ('PRS-C12', '沖壓時離合器有異音，待料中', 'urgent', 'in_progress');
