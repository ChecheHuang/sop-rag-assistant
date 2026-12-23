import io
import re
from collections.abc import Sequence

from pypdf import PdfReader

from sop_rag.domain.chunking import Section


def parse_pdf(data: bytes) -> list[Section]:
    reader = PdfReader(io.BytesIO(data))
    return pdf_sections([page.extract_text() or "" for page in reader.pages])


def pdf_sections(pages: Sequence[str]) -> list[Section]:
    # 掃描檔沒有文字層，extract_text 會是空字串；這類頁面直接略過（不支援 OCR）
    return [
        Section(text=join_wrapped_lines(text.strip()), source={"page": number})
        for number, text in enumerate(pages, start=1)
        if text.strip()
    ]


# PDF 的每一行結尾都會變成換行，中文句子被拆成兩半時，關鍵字搜尋比對不到跨行的詞。
# 只接「中文字（或逗號、頓號）＋換行＋中文字」，句號等結尾標點後的換行保留。
WRAPPED_CJK_LINE = re.compile(r"(?<=[一-鿿，、])\n(?=[一-鿿])")


def join_wrapped_lines(text: str) -> str:
    return WRAPPED_CJK_LINE.sub("", text)
