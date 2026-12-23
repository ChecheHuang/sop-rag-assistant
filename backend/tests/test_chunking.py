import re

from sop_rag.domain.chunking import (
    Block,
    Section,
    chunk_sections,
    format_row,
    headed_sections,
    split_text,
    table_sections,
)


def _without_whitespace(text: str) -> str:
    return re.sub(r"\s", "", text)


# ---------- split_text ----------


def test_short_text_stays_in_one_piece():
    assert split_text("  一段短文字。  ", max_chars=500, overlap=80) == ["一段短文字。"]


def test_empty_text_produces_no_pieces():
    assert split_text("   ", max_chars=500, overlap=80) == []


def test_paragraphs_are_packed_up_to_max_chars():
    paragraphs = ["甲" * 40, "乙" * 40, "丙" * 40]
    pieces = split_text("\n\n".join(paragraphs), max_chars=90, overlap=0)
    # 前兩段合起來 82 字放得下，第三段再放就超過 90
    assert [_without_whitespace(p) for p in pieces] == ["甲" * 40 + "乙" * 40, "丙" * 40]


def test_long_paragraph_is_split_at_sentence_end():
    text = "第一句話很長很長很長。" * 3 + "第二部分也很長很長很長。" * 3
    pieces = split_text(text, max_chars=40, overlap=0)
    assert all(len(p) <= 40 for p in pieces)
    assert all(p.endswith("。") for p in pieces)


def test_text_without_separators_is_hard_cut():
    pieces = split_text("料" * 25, max_chars=10, overlap=0)
    assert pieces == ["料" * 10, "料" * 10, "料" * 5]


def test_no_content_is_lost_without_overlap():
    text = "設備保養。\n\n每日點檢油壓表。\n檢查防護門！清除切屑；補充潤滑油。" * 20
    pieces = split_text(text, max_chars=60, overlap=0)
    assert _without_whitespace("".join(pieces)) == _without_whitespace(text)


def test_each_piece_starts_with_tail_of_previous_piece():
    pieces = split_text("一二三四五六七八九十" * 3, max_chars=10, overlap=3)
    assert pieces == [
        "一二三四五六七八九十",
        "八九十一二三四五六七八九十",
        "八九十一二三四五六七八九十",
    ]


# ---------- chunk_sections ----------


def test_chunks_are_numbered_across_sections_and_keep_source():
    sections = [
        Section(text="甲" * 15, source={"page": 1}),
        Section(text="乙" * 5, source={"page": 2}),
    ]
    chunks = chunk_sections(sections, max_chars=10, overlap=0)
    assert [(c.index, dict(c.source)) for c in chunks] == [
        (0, {"page": 1}),
        (1, {"page": 1}),
        (2, {"page": 2}),
    ]


def test_every_chunk_is_prefixed_with_section_context():
    sections = [Section(text="甲" * 15, source={"heading": "4 流程"}, context="4 流程")]
    chunks = chunk_sections(sections, max_chars=10, overlap=0)
    assert all(c.content.startswith("4 流程\n") for c in chunks)


# ---------- headed_sections ----------


def test_body_is_grouped_under_full_heading_path():
    blocks = [
        Block(text="4 處理流程", heading_level=1),
        Block(text="4.1 標示", heading_level=2),
        Block(text="貼紅色標籤。"),
        Block(text="4.2 隔離", heading_level=2),
        Block(text="移到隔離區。"),
        Block(text="同批次暫停。"),
        Block(text="5 表單", heading_level=1),
        Block(text="QF-12"),
    ]
    sections = headed_sections(blocks)
    assert [(s.source["heading"], s.text) for s in sections] == [
        ("4 處理流程 > 4.1 標示", "貼紅色標籤。"),
        ("4 處理流程 > 4.2 隔離", "移到隔離區。\n\n同批次暫停。"),
        ("5 表單", "QF-12"),
    ]


def test_text_before_first_heading_has_no_heading():
    sections = headed_sections([Block(text="前言"), Block(text="1 目的", heading_level=1)])
    assert [(s.source, s.context, s.text) for s in sections] == [({"heading": None}, "", "前言")]


def test_repeated_heading_names_stay_separate_sections():
    blocks = [
        Block(text="注意事項", heading_level=2),
        Block(text="A"),
        Block(text="注意事項", heading_level=2),
        Block(text="B"),
    ]
    assert [s.text for s in headed_sections(blocks)] == ["A", "B"]


# ---------- table_sections ----------


def test_row_is_written_as_column_name_and_value_skipping_blanks():
    row = format_row(header=["料號", "品名", "備註", "數量"], row=["PN-1", "外殼", None, 3.0])
    assert row == "料號：PN-1；品名：外殼；數量：3"


def test_first_non_empty_row_is_header_and_rows_keep_excel_numbers():
    rows = [
        (1, [None, None]),
        (2, ["料號", "品名"]),
        (3, ["PN-1", "外殼"]),
        (4, [None, None]),
        (5, ["PN-2", "支架"]),
    ]
    sections = table_sections(sheet="料號表", rows=rows)
    assert len(sections) == 1
    assert sections[0].source == {"sheet": "料號表", "rows": [3, 5]}
    assert sections[0].text == "料號：PN-1；品名：外殼\n料號：PN-2；品名：支架"
    assert sections[0].context == "工作表：料號表"


def test_rows_are_grouped_by_rows_per_chunk():
    rows = [(1, ["料號"]), *[(n, [f"PN-{n}"]) for n in range(2, 27)]]
    sections = table_sections(sheet="S", rows=rows, rows_per_chunk=10)
    assert [s.source["rows"] for s in sections] == [[2, 11], [12, 21], [22, 26]]


def test_rows_are_grouped_by_max_chars_before_rows_per_chunk():
    rows = [(1, ["說明"]), *[(n, ["長" * 30]) for n in range(2, 6)]]
    sections = table_sections(sheet="S", rows=rows, rows_per_chunk=10, max_chars=80)
    # 每列「說明：」加 30 字共 33 字，兩列加換行 67 字，第三列就超過 80
    assert [s.source["rows"] for s in sections] == [[2, 3], [4, 5]]


def test_sheet_with_only_header_produces_nothing():
    assert table_sections(sheet="S", rows=[(1, ["料號", "品名"])]) == []
