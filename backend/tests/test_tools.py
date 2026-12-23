"""助理工具的整合測試：真的資料庫、假的向量化。"""

import threading

import pytest

from sop_rag.adapters import db, document_store, work_orders
from sop_rag.adapters.aoi import AoiError
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.config import get_settings
from sop_rag.domain.aoi_reports import DefectCount, YieldRow
from sop_rag.domain.tools import ToolCall
from sop_rag.domain.work_orders import new_work_order
from sop_rag.services.aoi_reports import AoiReports
from sop_rag.services.ingestion import ingest_document
from sop_rag.services.retrieval import keep_order
from sop_rag.services.tools import build_executor, commit_order, draft_order
from sop_rag.services.work_orders import WorkOrderRejectedError, open_work_order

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


def executor(conn, *, user, submit_order, aoi=None):
    return build_executor(
        conn=conn,
        embed=fake_embed,
        rerank=keep_order,
        user=user,
        submit_order=submit_order,
        aoi=aoi,
        top_k=6,
        min_score=0.5,
    )


@pytest.fixture
def execute(conn, engineer):
    """設備工程師、直接開單（MCP server 的用法）。"""
    return executor(conn, user=engineer, submit_order=commit_order(conn=conn, user=engineer))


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
    assert (order.description, order.priority, order.status, order.created_by) == (
        PREFIX + "主軸有異音",
        "normal",
        "open",
        "engineer",
    )


def test_draft_checks_the_rules_but_writes_nothing(conn, engineer):
    execute = executor(conn, user=engineer, submit_order=draft_order(conn=conn))
    before = order_count(conn)

    drafted = execute(
        call=call("create_work_order", machine_id=FREE_MACHINE, description=PREFIX + "主軸有異音"),
        hits=[],
    )
    refused = execute(
        call=call("create_work_order", machine_id=BUSY_MACHINE, description=PREFIX + "潤滑油不足"),
        hits=[],
    )

    assert not drafted.is_error and "還沒有成立" in drafted.content
    assert vars(drafted.proposal) == {
        "machine_id": FREE_MACHINE,
        "description": PREFIX + "主軸有異音",
        "priority": "normal",
    }
    assert refused.is_error and refused.proposal is None
    assert order_count(conn) == before


def test_create_is_refused_without_permission_even_if_the_model_calls_it(conn, staff):
    execute = executor(conn, user=staff, submit_order=commit_order(conn=conn, user=staff))
    before = order_count(conn)

    result = execute(
        call=call("create_work_order", machine_id=FREE_MACHINE, description=PREFIX + "主軸有異音"),
        hits=[],
    )

    assert result.is_error
    assert result.content == "一般同仁沒有開維修單的權限，要由設備工程師、文件管理員處理"
    assert order_count(conn) == before


def test_search_only_finds_documents_the_role_may_see(conn, staff, engineer):
    ingest_document(
        conn=conn,
        filename=PREFIX + "核決權限.md",
        data="# 核決\n\n維修費用超過五萬元由廠長核准".encode(),
        embed=fake_embed,
        allowed_roles=("engineer", "admin"),
    )
    search = call("search_documents", query="維修費用誰核准")

    as_staff = executor(conn, user=staff, submit_order=draft_order(conn=conn))(call=search, hits=[])
    as_engineer = executor(conn, user=engineer, submit_order=draft_order(conn=conn))(
        call=search, hits=[]
    )

    assert PREFIX + "核決權限.md" not in {hit.filename for hit in as_staff.hits}
    assert PREFIX + "核決權限.md" in {hit.filename for hit in as_engineer.hits}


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
    assert document_store.has_documents(conn) is not None


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("search_documents", {}),
        ("find_work_orders", {"status": "closed"}),
        ("create_work_order", {"machine_id": "CNC-A02"}),
        ("create_work_order", {"machine_id": "CNC-A02", "description": "主軸有異音", "extra": 1}),
        ("delete_everything", {}),
        # 沒接 AOI 系統時，模型自己編出工具名稱也不會有事
        ("get_yield_report", {}),
    ],
)
def test_bad_calls_become_error_results_instead_of_exceptions(conn, execute, name, arguments):
    before = order_count(conn)

    result = execute(call=call(name, **arguments), hits=[])

    assert result.is_error
    assert order_count(conn) == before


LAST_WEEK = {"start_date": "2026-12-07", "end_date": "2026-12-13"}
AOI_02 = YieldRow(
    group="AOI-02",
    total=1400,
    pending=7,
    confirmed_defect=91,
    false_call=14,
    aoi_yield=0.92,
    actual_yield=0.93,
    false_call_rate=0.1333,
)


def fake_aoi(*, rows=(), defects=()):
    """回固定報表，並記下收到的查詢條件。"""
    queries = []

    def answer(result):
        def fetch(*, query):
            queries.append(query)
            return result

        return fetch

    return AoiReports(fetch_yield=answer(rows), fetch_defects=answer(defects)), queries


def report_executor(conn, *, user, aoi):
    return executor(conn, user=user, submit_order=draft_order(conn=conn), aoi=aoi)


def test_everyone_including_staff_can_read_the_yield_report(conn, staff):
    aoi, queries = fake_aoi(rows=[AOI_02])

    result = report_executor(conn, user=staff, aoi=aoi)(
        call=call("get_yield_report", **LAST_WEEK, group_by="machine", machine="aoi-02"), hits=[]
    )

    assert not result.is_error and result.summary == "取得 1 列良率"
    assert "AOI-02：實際良率 93.00%" in result.content
    assert (queries[0].machine, queries[0].group_by) == ("AOI-02", "machine")


def test_defect_distribution_is_described_with_chinese_names(conn, engineer):
    aoi, _ = fake_aoi(defects=[DefectCount(defect_type="Particle", count=70)])

    result = report_executor(conn, user=engineer, aoi=aoi)(
        call=call("get_defect_distribution", **LAST_WEEK), hits=[]
    )

    assert "異物（Particle）：70 片" in result.content


def test_empty_report_is_not_an_error(conn, engineer):
    aoi, _ = fake_aoi()

    result = report_executor(conn, user=engineer, aoi=aoi)(
        call=call("get_yield_report", **LAST_WEEK, group_by="day"), hits=[]
    )

    assert (result.content, result.is_error) == ("這個條件下沒有 AOI 檢測資料。", False)


def test_invalid_report_query_never_reaches_the_aoi_system(conn, engineer):
    aoi, queries = fake_aoi(rows=[AOI_02])

    result = report_executor(conn, user=engineer, aoi=aoi)(
        call=call("get_yield_report", start_date="上週", end_date="2026-12-13", group_by="day"),
        hits=[],
    )

    assert result.is_error and "start_date" in result.content
    assert queries == []


def test_aoi_failure_becomes_an_error_result_and_is_logged(conn, engineer, caplog):
    def unreachable(*, query):
        raise AoiError("連不上 AOI 系統，請稍後再試")

    aoi = AoiReports(fetch_yield=unreachable, fetch_defects=unreachable)

    result = report_executor(conn, user=engineer, aoi=aoi)(
        call=call("get_defect_distribution", **LAST_WEEK), hits=[]
    )

    assert (result.content, result.is_error) == ("連不上 AOI 系統，請稍後再試", True)
    assert "AOI 報表查詢失敗" in caplog.text


def test_database_refuses_a_second_unresolved_order_for_the_same_machine(conn):
    """繞過「先查有沒有未結案」的檢查直接寫入：資料庫的唯一索引還是擋得住。"""
    order = new_work_order(machine_id=FREE_MACHINE, description=PREFIX + "主軸過熱")
    work_orders.create(conn=conn, order=order, created_by="engineer")

    with pytest.raises(work_orders.UnresolvedOrderExistsError):
        work_orders.create(conn=conn, order=order, created_by="engineer")

    # 被擋下之後同一條連線還能用
    assert len(work_orders.find_unresolved(conn=conn, machine_id=FREE_MACHINE)) == 1


def test_two_people_opening_an_order_for_the_same_machine_at_once_get_only_one(conn):
    order = new_work_order(machine_id=FREE_MACHINE, description=PREFIX + "同時開單")
    start = threading.Barrier(2)
    outcomes = []

    def open_once():
        with db.connect(get_settings().database_url) as own_conn:
            start.wait()
            try:
                open_work_order(conn=own_conn, order=order, created_by="engineer")
                outcomes.append("opened")
            except WorkOrderRejectedError as error:
                outcomes.append(str(error))

    threads = [threading.Thread(target=open_once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(o == "opened" for o in outcomes) == [False, True]
    assert all("已有未結案的維修單" in o for o in outcomes if o != "opened")
    assert len(work_orders.find_unresolved(conn=conn, machine_id=FREE_MACHINE)) == 1
