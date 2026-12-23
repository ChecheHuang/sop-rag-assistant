"""資料庫整合測試：確認 db/init.sql 建出來的結構正確。需要先 `docker compose up -d db`。"""

import pytest
from fastapi.testclient import TestClient

from sop_rag.adapters import db
from sop_rag.api.main import app
from sop_rag.config import get_settings

pytestmark = pytest.mark.db


@pytest.fixture
def conn():
    with db.connect(get_settings().database_url) as connection:
        yield connection


def test_extensions_installed(conn):
    rows = conn.execute("SELECT extname FROM pg_extension").fetchall()
    assert {"vector", "pg_trgm"} <= {name for (name,) in rows}


def test_tables_exist(conn):
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    ).fetchall()
    assert {"documents", "chunks", "machines", "work_orders"} <= {name for (name,) in rows}


def test_search_indexes_exist(conn):
    rows = conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'chunks'"
    ).fetchall()
    defs = dict(rows)
    assert "USING hnsw" in defs["chunks_embedding_hnsw"]
    assert "gin_trgm_ops" in defs["chunks_content_trgm"]


def test_deleting_document_cascades_to_chunks(conn):
    # 在交易裡做完就 rollback，不留下測試資料
    with conn.transaction(force_rollback=True):
        (doc_id,) = conn.execute(
            "INSERT INTO documents (filename, format) VALUES ('t.md', 'md') RETURNING id"
        ).fetchone()
        conn.execute(
            "INSERT INTO chunks (document_id, chunk_index, content, source, embedding)"
            " VALUES (%(doc_id)s, 0, '測試', '{}', %(embedding)s)",
            {"doc_id": doc_id, "embedding": [0.0] * 1024},
        )
        conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
        (remaining,) = conn.execute(
            "SELECT count(*) FROM chunks WHERE document_id = %s", (doc_id,)
        ).fetchone()
        assert remaining == 0


def test_health_endpoint_reports_database_ok():
    response = TestClient(app).get("/health")
    assert response.json() == {"status": "ok", "database": "ok"}
