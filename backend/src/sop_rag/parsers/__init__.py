"""檔案 bytes → 段落＋來源位置。不讀檔、不碰網路，同樣的 bytes 永遠得到同樣的結果。"""

from collections.abc import Callable
from pathlib import PurePath

from sop_rag.domain.chunking import Section
from sop_rag.parsers.docx import parse_docx
from sop_rag.parsers.pdf import parse_pdf
from sop_rag.parsers.text import parse_text
from sop_rag.parsers.xlsx import parse_xlsx

# key 對應資料庫 documents.format 允許的值
PARSERS: dict[str, Callable[[bytes], list[Section]]] = {
    "pdf": parse_pdf,
    "docx": parse_docx,
    "xlsx": parse_xlsx,
    "md": parse_text,
    "txt": parse_text,
}

EXTENSION_ALIASES = {"markdown": "md"}


class UnsupportedFormatError(ValueError):
    pass


def detect_format(filename: str) -> str:
    extension = PurePath(filename).suffix.lower().lstrip(".")
    fmt = EXTENSION_ALIASES.get(extension, extension)
    if fmt not in PARSERS:
        raise UnsupportedFormatError(f"不支援的檔案格式：{filename}（支援 {', '.join(PARSERS)}）")
    return fmt


def parse_document(*, filename: str, data: bytes) -> list[Section]:
    return PARSERS[detect_format(filename)](data)
