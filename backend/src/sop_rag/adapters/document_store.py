"""documents／chunks 資料表的讀寫。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from sop_rag.domain.chunking import Chunk


@dataclass(frozen=True)
class StoredDocument:
    id: int
    filename: str
    format: str
    uploaded_at: datetime
    chunk_count: int


def replace_document(
    *,
    conn: psycopg.Connection,
    filename: str,
    fmt: str,
    chunks: Sequence[Chunk],
    embeddings: Sequence[Sequence[float]],
) -> StoredDocument:
    """同檔名的舊文件（連同切塊）刪掉再寫入新的；在同一個交易裡，失敗時舊資料不受影響。"""
    if len(chunks) != len(embeddings):
        raise ValueError(f"切塊數 {len(chunks)} 與向量數 {len(embeddings)} 不一致")
    with conn.transaction():
        conn.execute("DELETE FROM documents WHERE filename = %s", (filename,))
        row = conn.execute(
            "INSERT INTO documents (filename, format, chunk_count) VALUES (%s, %s, %s)"
            " RETURNING id, filename, format, uploaded_at, chunk_count",
            (filename, fmt, len(chunks)),
        ).fetchone()
        document = StoredDocument(*row)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunks (document_id, chunk_index, content, source, embedding)"
                " VALUES (%s, %s, %s, %s, %s)",
                [
                    (document.id, chunk.index, chunk.content, Jsonb(dict(chunk.source)), embedding)
                    for chunk, embedding in zip(chunks, embeddings, strict=True)
                ],
            )
    return document


def list_documents(conn: psycopg.Connection) -> list[StoredDocument]:
    rows = conn.execute(
        "SELECT id, filename, format, uploaded_at, chunk_count FROM documents"
        " ORDER BY uploaded_at DESC, id DESC"
    ).fetchall()
    return [StoredDocument(*row) for row in rows]


def delete_document(*, conn: psycopg.Connection, document_id: int) -> bool:
    """回傳是否真的刪到；切塊由外鍵 ON DELETE CASCADE 一起刪。"""
    with conn.transaction():
        return conn.execute("DELETE FROM documents WHERE id = %s", (document_id,)).rowcount > 0
