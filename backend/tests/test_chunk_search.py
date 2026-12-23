"""關鍵字搜尋的 SQL 整合測試：在交易中塞測試切塊，結束後 rollback。"""

import pytest

from sop_rag.adapters import chunk_search, db
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.config import get_settings

pytestmark = pytest.mark.db

VECTOR = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


@pytest.fixture
def conn():
    with (
        db.connect(get_settings().database_url) as connection,
        connection.transaction(force_rollback=True),
    ):
        (doc_id,) = connection.execute(
            "INSERT INTO documents (filename, format) VALUES ('pytest-料號.md', 'md') RETURNING id"
        ).fetchone()
        contents = [
            "料號：PN-1001-A；品名：外殼",
            "料號：PN-2002-B；品名：按鍵",
            "PN-2002-B 與 QF-15 一起使用",
            "料號：PN_3003；底線料號",
            "料號：PNX3003；不該被底線萬用字元比對到",
        ]
        for index, content in enumerate(contents):
            connection.execute(
                "INSERT INTO chunks (document_id, chunk_index, content, source, embedding)"
                " VALUES (%s, %s, %s, '{}', %s)",
                (doc_id, index, content, VECTOR),
            )
        yield connection


def search(conn, *, question, terms):
    hits = chunk_search.keyword_search(
        conn=conn, question=question, terms=terms, embedding=VECTOR, role="staff", limit=10
    )
    return [(h.content, h.matched_terms) for h in hits if h.filename.startswith("pytest-")]


def test_exact_code_match_only_and_more_matches_rank_first(conn):
    results = search(conn, question="PN-2002-B 和 QF-15", terms=["PN-2002-B", "QF-15"])

    assert results == [("PN-2002-B 與 QF-15 一起使用", 2), ("料號：PN-2002-B；品名：按鍵", 1)]


def test_match_is_case_insensitive(conn):
    assert search(conn, question="pn-1001-a", terms=["pn-1001-a"]) == [
        ("料號：PN-1001-A；品名：外殼", 1)
    ]


def test_underscore_is_literal_not_wildcard(conn):
    assert search(conn, question="PN_3003", terms=["PN_3003"]) == [("料號：PN_3003；底線料號", 1)]


def test_no_terms_returns_nothing(conn):
    assert search(conn, question="不良品怎麼處理", terms=[]) == []


def test_ties_are_broken_by_vector_distance_not_row_order(conn):
    (doc_id,) = conn.execute(
        "SELECT id FROM documents WHERE filename = 'pytest-料號.md'"
    ).fetchone()
    far = [0.0, 1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 2)
    # 內容相同所以 matched 與 word_similarity 都同分；先插入較遠的，id 較小
    for index, vector in enumerate([far, VECTOR], start=100):
        conn.execute(
            "INSERT INTO chunks (document_id, chunk_index, content, source, embedding)"
            " VALUES (%s, %s, 'ZZ-99 平手測試', '{}', %s)",
            (doc_id, index, vector),
        )

    hits = chunk_search.keyword_search(
        conn=conn, question="ZZ-99", terms=["ZZ-99"], embedding=VECTOR, role="staff", limit=10
    )

    assert [round(h.score) for h in hits] == [1, 0]
