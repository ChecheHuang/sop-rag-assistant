"""預設資料：資料庫還沒有任何文件時，把指定資料夾裡的檔案匯入。"""

from collections.abc import Sequence
from pathlib import Path

import psycopg

from sop_rag.adapters import document_store
from sop_rag.parsers import EXTENSION_ALIASES, PARSERS
from sop_rag.services.ingestion import Embedder, ingest_document

SUPPORTED_SUFFIXES = {f".{extension}" for extension in (*PARSERS, *EXTENSION_ALIASES)}


def seed_files(directories: Sequence[Path]) -> list[Path]:
    """各資料夾裡可匯入的檔案，依資料夾順序、檔名排序；不存在的資料夾略過。"""
    return [
        path
        for directory in directories
        if directory.is_dir()
        for path in sorted(directory.iterdir())
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    ]


def seed_documents(
    *, conn: psycopg.Connection, directories: Sequence[Path], embed: Embedder
) -> list[str]:
    """回傳這次匯入的檔名。

    只在資料庫完全沒有文件時匯入：使用者刪掉某份預設文件後，重新啟動不該又長回來。
    """
    if document_store.list_documents(conn):
        return []
    files = seed_files(directories)
    for path in files:
        ingest_document(conn=conn, filename=path.name, data=path.read_bytes(), embed=embed)
        conn.commit()
    return [path.name for path in files]
