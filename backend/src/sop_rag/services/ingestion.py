"""匯入文件：解析 → 切塊 → 向量化 → 寫入資料庫。"""

from collections.abc import Callable, Sequence
from pathlib import PureWindowsPath

import psycopg

from sop_rag.adapters import document_store
from sop_rag.adapters.document_store import StoredDocument
from sop_rag.domain.chunking import DEFAULT_MAX_CHARS, DEFAULT_OVERLAP, chunk_sections
from sop_rag.parsers import detect_format, parse_document

Embedder = Callable[[Sequence[str]], Sequence[Sequence[float]]]


class InvalidDocumentError(ValueError):
    """檔案本身有問題（壞檔、沒有文字），使用者換一個檔案才能解決。"""


def clean_filename(raw: str | None) -> str:
    # 有些瀏覽器會送出含路徑的檔名（C:\fakepath\a.pdf）；PureWindowsPath 同時認得 / 與 \
    name = PureWindowsPath(raw or "").name.strip()
    if not name:
        raise InvalidDocumentError("缺少檔名")
    return name


def ingest_document(
    *,
    conn: psycopg.Connection,
    filename: str,
    data: bytes,
    embed: Embedder,
    allowed_roles: Sequence[str] | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> StoredDocument:
    """allowed_roles：限定可看的角色，先用 document_audience 驗證再傳入。

    None 代表沒指定：新文件是所有登入者可看，改版則沿用舊版的限閱對象。
    """
    fmt = detect_format(filename)
    try:
        sections = parse_document(filename=filename, data=data)
    except Exception as error:
        # 各解析套件遇到壞檔丟的例外種類不一（PdfReadError、BadZipFile…），統一轉成看得懂的錯誤
        raise InvalidDocumentError(f"無法解析 {filename}：檔案可能已損毀或格式不符") from error
    chunks = chunk_sections(sections, max_chars=max_chars, overlap=overlap)
    if not chunks:
        raise InvalidDocumentError(f"{filename} 沒有可擷取的文字（不支援掃描檔 PDF）")
    return document_store.replace_document(
        conn=conn,
        filename=filename,
        fmt=fmt,
        chunks=chunks,
        embeddings=embed([chunk.content for chunk in chunks]),
        allowed_roles=allowed_roles,
    )
