"""助理工具的整合測試：真的資料庫、假的向量化。"""

import pytest

from sop_rag.adapters import db, document_store, work_orders
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.config import get_settings
from sop_rag.domain.tools import ToolCall
from sop_rag.services.ingestion import ingest_document
from sop_rag.services.tools import build_executor

pytestmark = pytest.mark.db

PREFIX = "pytest-"
RELATED = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)
UNRELATED = [0.0, 1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 2)
# 範例資料裡 CNC-A02 沒有未結案的維修單、CNC-A01 有一張
FREE_MACHINE = "CNC-A02"
BUSY_MACHINE = "CNC-A01"


def fake_embed(texts):
    return [UNRELATED if "無關" in text else RELATED for text in texts]


@pytest.fixture
def conn():
    with db.connect(get_settings().database_url) as connection:
        yield connection
        connection.execute("DELETE FROM work_orders WHERE description LIKE %s", (PREFIX + "%",))
        connection.execute("DELETE FROM documents WHERE filename LIKE %s", (PREFIX + "%",))


@pytest.fixture
def execute(conn):
    return build_executor(conn=conn, embed=fake_embed, top_k=6, min_score=0.5)


def call(name, **arguments):
    return ToolCall(id="t", name=name, arguments=arguments)


def order_count(conn):
    return conn.execute("SELECT count(*) FROM work_orders").fetchone()[0]


def test_search_returns_numbered_documents_and_collects_hits(conn, execute):
    ingest_document(
        conn=conn,
        filename=PREFIX + "保養.md",
        data="# 保養\n\n潤滑油每 500 小時更換".encode(),
        embed=fake_embed,
    )

    result = execute(call=call("search_documents", query="潤滑油多久換"), hits=[])

    assert not result.is_error
    assert 'index="1"' in result.content and "潤滑油每 500 小時更換" in result.content
    assert PREFIX + "保養.md" in {hit.filename for hit in result.hits}


def test_search_with_nothing_relevant_says_so(execute):
    result = execute(call=call("search_documents", query="無關的問題"), hits=[])

    assert (result.content, list(result.hits), result.is_error) == (
        "沒有找到相關的文件片段。",
        [],
        False,
    )


def test_find_by_machine_and_status(execute):
    result = execute(
        call=call("find_work_orders", machine_id="prs-c12", status="in_progress"), hits=[]
    )

    assert "機台 PRS-C12｜處理中｜緊急" in result.content


def test_find_unresolved_returns_open_and_in_progress_only(execute):
    result = execute(call=call("find_work_orders", status="unresolved"), hits=[])

    assert "WO-00001" in result.content and "WO-00003" in result.content
    assert "已完成" not in result.content


def test_find_without_match(execute):
    result = execute(call=call("find_work_orders", order_no="WO-99999"), hits=[])

    assert (result.content, result.is_error) == ("沒有符合條件的維修單。", False)


def test_create_then_find(conn, execute):
    created = execute(
        call=call("create_work_order", machine_id=FREE_MACHINE, description=PREFIX + "主軸有異音"),
        hits=[],
    )

    assert not created.is_error and created.summary.startswith("已建立 WO-")
    (order,) = work_orders.find_unresolved(conn=conn, machine_id=FREE_MACHINE)
    assert (order.description, order.priority, order.status) == (
        PREFIX + "主軸有異音",
        "normal",
        "open",
    )


def test_create_is_refused_when_machine_has_unresolved_order(conn, execute):
    before = order_count(conn)

    result = execute(
        call=call("create_work_order", machine_id=BUSY_MACHINE, description=PREFIX + "潤滑油不足"),
        hits=[],
    )

    assert result.is_error and "已有未結案的維修單" in result.content
    assert order_count(conn) == before


def test_create_for_unknown_machine_fails_and_connection_stays_usable(conn, execute):
    result = execute(
        call=call("create_work_order", machine_id="CNC-Z99", description=PREFIX + "主軸過熱"),
        hits=[],
    )

    assert (
        result.is_error and "機台主檔沒有 CNC-Z99" in result.content and "CNC-A01" in result.content
    )
    # 外鍵失敗後同一條連線還能繼續查（沒有卡在失敗的交易裡）
    assert document_store.list_documents(conn) is not None


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("search_documents", {}),
        ("find_work_orders", {"status": "closed"}),
        ("create_work_order", {"machine_id": "CNC-A02"}),
        ("create_work_order", {"machine_id": "CNC-A02", "description": "主軸有異音", "extra": 1}),
        ("delete_everything", {}),
    ],
)
def test_bad_calls_become_error_results_instead_of_exceptions(conn, execute, name, arguments):
    before = order_count(conn)

    result = execute(call=call(name, **arguments), hits=[])

    assert result.is_error
    assert order_count(conn) == before
