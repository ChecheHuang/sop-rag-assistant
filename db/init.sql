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
