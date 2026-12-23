"""documents／chunks 資料表的讀寫。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from sop_rag.domain.chunking import Chunk

COLUMNS = "id, filename, format, uploaded_at, chunk_count, allowed_roles"


@dataclass(frozen=True)
class StoredDocument:
    id: int
    filename: str
    format: str
    uploaded_at: datetime
    chunk_count: int
    # 限定可看的角色；None 代表所有登入者
    allowed_roles: tuple[str, ...] | None


def replace_document(
    *,
    conn: psycopg.Connection,
    filename: str,
    fmt: str,
    chunks: Sequence[Chunk],
    embeddings: Sequence[Sequence[float]],
    allowed_roles: Sequence[str] | None,
) -> StoredDocument:
    """同檔名的舊文件（連同切塊）刪掉再寫入新的；在同一個交易裡，失敗時舊資料不受影響。

    allowed_roles 是 None（沒指定）時沿用舊版的限閱對象：改版時忘了再選一次，
    限閱文件不能因此變成所有人可看。要放寬成所有人可看，先刪除再上傳。
    """
    if len(chunks) != len(embeddings):
        raise ValueError(f"切塊數 {len(chunks)} 與向量數 {len(embeddings)} 不一致")
    with conn.transaction():
        replaced = conn.execute(
            "DELETE FROM documents WHERE filename = %s RETURNING allowed_roles", (filename,)
        ).fetchone()
        audience = allowed_roles if allowed_roles is not None or replaced is None else replaced[0]
        row = conn.execute(
            "INSERT INTO documents (filename, format, chunk_count, allowed_roles)"
            f" VALUES (%s, %s, %s, %s) RETURNING {COLUMNS}",
            (filename, fmt, len(chunks), None if audience is None else list(audience)),
        ).fetchone()
        document = _stored(row)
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


def list_documents(*, conn: psycopg.Connection, role: str) -> list[StoredDocument]:
    """這個角色看得到的文件。"""
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM documents"
        " WHERE allowed_roles IS NULL OR %s = ANY(allowed_roles)"
        " ORDER BY uploaded_at DESC, id DESC",
        (role,),
    ).fetchall()
    return [_stored(row) for row in rows]


def has_documents(conn: psycopg.Connection) -> bool:
    return conn.execute("SELECT EXISTS (SELECT 1 FROM documents)").fetchone()[0]


def _stored(row: tuple) -> StoredDocument:
    *fields, allowed_roles = row
    return StoredDocument(*fields, None if allowed_roles is None else tuple(allowed_roles))


def delete_document(*, conn: psycopg.Connection, document_id: int) -> bool:
    """回傳是否真的刪到；切塊由外鍵 ON DELETE CASCADE 一起刪。"""
    with conn.transaction():
        return conn.execute("DELETE FROM documents WHERE id = %s", (document_id,)).rowcount > 0
