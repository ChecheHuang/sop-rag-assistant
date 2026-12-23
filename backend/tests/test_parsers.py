"""用 samples/ 底下的真實範例檔驗證解析結果與來源位置。"""

from pathlib import Path

import pytest

from sop_rag.parsers import UnsupportedFormatError, detect_format, parse_document
from sop_rag.parsers.pdf import join_wrapped_lines
from sop_rag.parsers.text import decode_text, markdown_blocks

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def _parse_sample(filename: str):
    return parse_document(filename=filename, data=(SAMPLES / filename).read_bytes())


def _section_containing(sections, keyword: str):
    return next(s for s in sections if keyword in s.text)


# ---------- 格式判斷 ----------


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("a.PDF", "pdf"),
        ("報表.xlsx", "xlsx"),
        ("b.docx", "docx"),
        ("c.markdown", "md"),
        ("d.txt", "txt"),
    ],
)
def test_detect_format_from_extension(filename, expected):
    assert detect_format(filename) == expected


@pytest.mark.parametrize("filename", ["舊檔.doc", "表.xls", "沒有副檔名"])
def test_unsupported_formats_are_rejected(filename):
    with pytest.raises(UnsupportedFormatError):
        detect_format(filename)


# ---------- PDF ----------


def test_pdf_sections_are_one_per_page_with_page_number():
    sections = _parse_sample("設備保養SOP.pdf")
    assert [s.source for s in sections] == [{"page": 1}, {"page": 2}, {"page": 3}]
    assert "PRS-C12" in sections[0].text
    assert "ISO VG32" in sections[1].text
    assert "MF-07" in sections[2].text


def test_pdf_wrapped_chinese_lines_are_joined():
    assert join_wrapped_lines("檢查防護門連鎖開關\n是否正常") == "檢查防護門連鎖開關是否正常"


def test_pdf_line_break_after_sentence_end_is_kept():
    assert join_wrapped_lines("通知設備課。\n設備課應") == "通知設備課。\n設備課應"


# ---------- Word ----------


def test_docx_sections_carry_heading_path():
    sections = _parse_sample("不良品處理流程.docx")
    scrap = _section_containing(sections, "QF-21")
    assert scrap.source["heading"].endswith("4 處理流程 > 4.4 處置 > 4.4.3 報廢")


def test_docx_table_rows_become_text_lines():
    sections = _parse_sample("不良品處理流程.docx")
    table = _section_containing(sections, "保存年限")
    assert "QF-15 | MRB 判定單 | 品保課 | 3 年" in table.text.split("\n")


# ---------- Excel ----------


def test_xlsx_sections_carry_sheet_and_row_range():
    sections = _parse_sample("料號與檢驗標準對照表.xlsx")
    hinge = _section_containing(sections, "PN-3021-A")
    first_row, last_row = hinge.source["rows"]
    assert hinge.source["sheet"] == "料號檢驗標準"
    # PN-3021-A 在 Excel 第 15 列（第 1 列是表頭）
    assert first_row <= 15 <= last_row
    assert "料號：PN-3021-A；品名：鉸鏈組" in hinge.text


def test_xlsx_every_sheet_is_parsed():
    sections = _parse_sample("料號與檢驗標準對照表.xlsx")
    assert {s.source["sheet"] for s in sections} == {"料號檢驗標準", "量具清單"}


# ---------- Markdown／純文字 ----------


def test_markdown_sections_carry_heading_path():
    sections = _parse_sample("新人到職須知.md")
    ppe = _section_containing(sections, "護目鏡")
    assert ppe.source["heading"] == "新人到職須知 > 2. 安全規定 > 2.1 個人防護具"


def test_markdown_heading_and_body_without_blank_line_are_separated():
    blocks = markdown_blocks("## 標題\n內文第一行\n內文第二行")
    assert [(b.heading_level, b.text) for b in blocks] == [
        (2, "標題"),
        (None, "內文第一行\n內文第二行"),
    ]


def test_plain_text_without_headings_is_one_section():
    sections = parse_document(filename="note.txt", data="第一段。\n\n第二段。".encode())
    assert [(s.source, s.text) for s in sections] == [({"heading": None}, "第一段。\n\n第二段。")]


def test_big5_text_file_is_decoded():
    assert decode_text("設備保養".encode("cp950")) == "設備保養"
