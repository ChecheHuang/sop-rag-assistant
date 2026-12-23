"""切塊規則：把解析出來的段落切成適合檢索的大小，並保留來源位置。全部是純函式。"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import reduce
from itertools import pairwise

DEFAULT_MAX_CHARS = 500
DEFAULT_OVERLAP = 80
DEFAULT_ROWS_PER_CHUNK = 10

# 由粗到細嘗試：段落 → 行 → 句子 → 詞；全都切不開才硬切
SEPARATORS = ("\n\n", "\n", "。", "！", "？", "；", ". ", " ")

Source = Mapping[str, object]


@dataclass(frozen=True)
class Block:
    """解析器讀出的一個單位：標題或一段內文。"""

    text: str
    heading_level: int | None = None  # None 表示內文


@dataclass(frozen=True)
class Section:
    """同一個來源位置下的一段文字，例如 PDF 的一頁、某個章節、工作表的幾列。"""

    text: str
    source: Source
    # 切開後每塊都會帶上的前綴（例如章節路徑），讓單獨被檢索到的切塊也看得懂上下文
    context: str = ""


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    source: Source


def split_text(text: str, *, max_chars: int, overlap: int) -> list[str]:
    units = _split_units(text.strip(), max_chars=max_chars, separators=SEPARATORS)
    return _add_overlap(_pack(units, max_chars=max_chars), overlap=overlap)


def chunk_sections(
    sections: Sequence[Section],
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    drafts = [
        (_with_context(context=section.context, text=piece), section.source)
        for section in sections
        for piece in split_text(section.text, max_chars=max_chars, overlap=overlap)
    ]
    return [
        Chunk(index=index, content=content, source=source)
        for index, (content, source) in enumerate(drafts)
    ]


def headed_sections(blocks: Sequence[Block]) -> list[Section]:
    """依標題層級把內文歸到章節底下；來源位置是完整的章節路徑，例如「4 處理流程 > 4.2 隔離」。"""

    def step(groups: list[tuple[tuple, list[str]]], block: Block) -> list[tuple[tuple, list[str]]]:
        if block.heading_level is not None:
            parent = groups[-1][0] if groups else ()
            path = (
                *[h for h in parent if h[0] < block.heading_level],
                (block.heading_level, block.text),
            )
            return [*groups, (path, [])]
        if not groups:
            return [((), [block.text])]
        path, texts = groups[-1]
        return [*groups[:-1], (path, [*texts, block.text])]

    groups = reduce(step, blocks, [])
    return [
        Section(
            text="\n\n".join(texts),
            source={"heading": _heading_label(path)},
            context=_heading_label(path) or "",
        )
        for path, texts in groups
        if texts
    ]


def table_sections(
    *,
    sheet: str,
    rows: Sequence[tuple[int, Sequence[object]]],
    rows_per_chunk: int = DEFAULT_ROWS_PER_CHUNK,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[Section]:
    """rows 是（Excel 列號, 儲存格值）；第一個非空列當表頭，之後每列寫成「欄名：值」。"""
    non_empty = [(number, row) for number, row in rows if any(_cell_text(v) for v in row)]
    if len(non_empty) < 2:
        return []
    (_, header_row), *data = non_empty
    header = [_cell_text(v) or f"欄{i + 1}" for i, v in enumerate(header_row)]
    lines = [(number, format_row(header=header, row=row)) for number, row in data]
    return [
        Section(
            text="\n".join(line for _, line in group),
            source={"sheet": sheet, "rows": [group[0][0], group[-1][0]]},
            context=f"工作表：{sheet}",
        )
        for group in _group_lines(lines, rows_per_chunk=rows_per_chunk, max_chars=max_chars)
    ]


def format_row(*, header: Sequence[str], row: Sequence[object]) -> str:
    # 表頭與資料列長度不一時（例如表頭只填前幾欄），多出來的格子沒有欄名可對應，直接略過
    return "；".join(
        f"{name}：{_cell_text(value)}"
        for name, value in zip(header, row, strict=False)
        if _cell_text(value)
    )


def _split_units(text: str, *, max_chars: int, separators: Sequence[str]) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    separator = next((s for s in separators if s in text), None)
    if separator is None:
        return [text[i : i + max_chars] for i in range(0, len(text), max_chars)]
    finer = separators[separators.index(separator) + 1 :]
    # 用 lookbehind 切，分隔符號留在前一段的結尾，句號不會跑到下一塊開頭
    parts = [p for p in re.split(f"(?<={re.escape(separator)})", text) if p]
    return [u for p in parts for u in _split_units(p, max_chars=max_chars, separators=finer)]


def _pack(units: Sequence[str], *, max_chars: int) -> list[str]:
    def step(packed: list[str], unit: str) -> list[str]:
        if packed and len(packed[-1]) + len(unit) <= max_chars:
            return [*packed[:-1], packed[-1] + unit]
        return [*packed, unit]

    return [p.strip() for p in reduce(step, units, []) if p.strip()]


def _add_overlap(pieces: list[str], *, overlap: int) -> list[str]:
    # 重疊是為了讓剛好被切在邊界上的句子，前後兩塊都檢索得到
    if overlap <= 0 or not pieces:
        return pieces
    return [pieces[0], *(prev[-overlap:] + cur for prev, cur in pairwise(pieces))]


def _group_lines(
    lines: Sequence[tuple[int, str]], *, rows_per_chunk: int, max_chars: int
) -> list[list[tuple[int, str]]]:
    def step(groups: list[list[tuple[int, str]]], line: tuple[int, str]):
        if not groups:
            return [[line]]
        current = groups[-1]
        size = sum(len(text) + 1 for _, text in current) + len(line[1])
        if len(current) >= rows_per_chunk or size > max_chars:
            return [*groups, [line]]
        return [*groups[:-1], [*current, line]]

    return reduce(step, lines, [])


def _with_context(*, context: str, text: str) -> str:
    return f"{context}\n{text}" if context else text


def _heading_label(path: tuple) -> str | None:
    return " > ".join(text for _, text in path) or None


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    # Excel 的整數常被讀成 1.0，轉回 1 才不會讓料號、數量多出小數點
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()
