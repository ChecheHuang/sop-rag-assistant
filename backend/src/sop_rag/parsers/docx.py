import io
import re

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from sop_rag.domain.chunking import Block, Section, headed_sections

HEADING_STYLE = re.compile(r"^heading (\d)$", re.IGNORECASE)


def parse_docx(data: bytes) -> list[Section]:
    document = Document(io.BytesIO(data))
    blocks = [block for item in document.iter_inner_content() for block in _to_blocks(item)]
    return headed_sections(blocks)


def _to_blocks(item: Paragraph | Table) -> list[Block]:
    if isinstance(item, Table):
        text = "\n".join(_row_text(row.cells) for row in item.rows)
        return [Block(text=text)] if text.strip() else []
    text = item.text.strip()
    if not text:
        return []
    return [Block(text=text, heading_level=_heading_level(item))]


def _heading_level(paragraph: Paragraph) -> int | None:
    name = paragraph.style.name if paragraph.style is not None else ""
    if name == "Title":
        # 文件標題放在最上層，底下的「標題 1」才不會把它取代掉
        return 0
    match = HEADING_STYLE.match(name)
    return int(match.group(1)) if match else None


def _row_text(cells) -> str:
    texts = [cell.text.strip() for cell in cells]
    # 合併儲存格會在每個被合併的格子重複出現同一段文字，連續重複只留一個
    deduped = [t for i, t in enumerate(texts) if i == 0 or t != texts[i - 1]]
    return " | ".join(deduped)
