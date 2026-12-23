"""助理工具的實作：檢查權限、驗證模型給的引數 → 查或寫資料 → 把結果寫成給模型看的文字。"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import psycopg

from sop_rag.adapters import work_orders
from sop_rag.adapters.aoi import AoiError
from sop_rag.domain.aoi_reports import (
    InvalidReportQueryError,
    defect_query,
    describe_defects,
    describe_yield,
    yield_query,
)
from sop_rag.domain.auth import (
    PERMISSION_LABELS,
    ROLE_LABELS,
    User,
    can,
    roles_with,
)
from sop_rag.domain.prompting import number_hits, render_documents
from sop_rag.domain.retrieval import Hit
from sop_rag.domain.tools import (
    AOI_TOOL_SPECS,
    CREATE_WORK_ORDER,
    FIND_WORK_ORDERS,
    GET_DEFECT_DISTRIBUTION,
    GET_YIELD_REPORT,
    MAX_QUERY_LENGTH,
    REQUIRED_PERMISSION,
    SEARCH_DOCUMENTS,
    TOOL_SPECS,
    ToolCall,
    ToolSpec,
)
from sop_rag.domain.work_orders import (
    InvalidWorkOrderError,
    NewWorkOrder,
    describe_new_work_order,
    describe_work_order,
    new_work_order,
    work_order_filter,
)
from sop_rag.services.aoi_reports import AoiReports
from sop_rag.services.ingestion import Embedder
from sop_rag.services.retrieval import Reranker, find_relevant_hits
from sop_rag.services.work_orders import (
    WorkOrderRejectedError,
    ensure_can_open,
    open_work_order,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolResult:
    # 給模型看的完整結果
    content: str
    # 給使用者看的一句話（畫面上的步驟列）
    summary: str
    # 到目前為止搜尋到的全部切塊；只有搜尋工具會讓它變多
    hits: Sequence[Hit]
    is_error: bool = False
    # 等使用者確認的維修單草稿；只有「準備草稿」會填
    proposal: NewWorkOrder | None = None


ToolExecutor = Callable[..., ToolResult]
# 拿到通過驗證的維修單之後要做什麼：準備草稿，或直接開單
OrderSubmitter = Callable[..., ToolResult]


def draft_order(*, conn: psycopg.Connection) -> OrderSubmitter:
    """助理模式用：檢查能不能開，但不寫入；草稿交給畫面，使用者按確認才成立。

    寫入是不可逆的動作，模型可能誤會使用者的意思，所以最後一步留給人。
    """

    def submit(*, order: NewWorkOrder, hits: Sequence[Hit]) -> ToolResult:
        ensure_can_open(conn=conn, order=order)
        return ToolResult(
            content=(
                "已準備好維修單草稿，但還沒有成立，使用者在畫面上按下「確認開單」才會建立："
                + describe_new_work_order(order)
            ),
            summary="草稿已準備好，等待確認",
            hits=hits,
            proposal=order,
        )

    return submit


def commit_order(*, conn: psycopg.Connection, user: User) -> OrderSubmitter:
    """MCP server 用：直接開單。

    對方的 agent 有自己的確認機制（例如 Claude Code 執行工具前會先問使用者）。
    """

    def submit(*, order: NewWorkOrder, hits: Sequence[Hit]) -> ToolResult:
        created = open_work_order(conn=conn, order=order, created_by=user.username)
        return ToolResult(
            content="已建立維修單：" + describe_work_order(created),
            summary=f"已建立 {created.order_no}",
            hits=hits,
        )

    return submit


def available_specs(aoi: AoiReports | None) -> tuple[ToolSpec, ...]:
    """目前這個環境做得到的工具；誰能用再由 tools_for 依權限過濾。"""
    return TOOL_SPECS if aoi is None else (*TOOL_SPECS, *AOI_TOOL_SPECS)


def _aoi_handlers(aoi: AoiReports) -> dict[str, Callable[..., ToolResult]]:
    def yield_report(arguments: Mapping[str, object], hits: Sequence[Hit]) -> ToolResult:
        query = yield_query(**arguments)
        rows = aoi.fetch_yield(query=query)
        if not rows:
            return _no_report_data(hits)
        return ToolResult(
            content=describe_yield(query=query, rows=rows),
            summary=f"取得 {len(rows)} 列良率",
            hits=hits,
        )

    def defect_distribution(arguments: Mapping[str, object], hits: Sequence[Hit]) -> ToolResult:
        query = defect_query(**arguments)
        counts = aoi.fetch_defects(query=query)
        if not counts:
            return _no_report_data(hits)
        return ToolResult(
            content=describe_defects(query=query, counts=counts),
            summary=f"取得 {len(counts)} 種缺陷的片數",
            hits=hits,
        )

    return {GET_YIELD_REPORT: yield_report, GET_DEFECT_DISTRIBUTION: defect_distribution}


def _no_report_data(hits: Sequence[Hit]) -> ToolResult:
    return ToolResult(
        content="這個條件下沒有 AOI 檢測資料。", summary="沒有符合的檢測資料", hits=hits
    )


def build_executor(
    *,
    conn: psycopg.Connection,
    embed: Embedder,
    rerank: Reranker,
    user: User,
    submit_order: OrderSubmitter,
    aoi: AoiReports | None,
    top_k: int,
    min_score: float,
) -> ToolExecutor:
    def search(arguments: Mapping[str, object], hits: Sequence[Hit]) -> ToolResult:
        query = arguments.get("query")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= MAX_QUERY_LENGTH:
            return _error(f"query 須為 1～{MAX_QUERY_LENGTH} 字的文字", hits=hits)
        found = find_relevant_hits(
            conn=conn,
            question=query.strip(),
            embed=embed,
            rerank=rerank,
            role=user.role,
            top_k=top_k,
            min_score=min_score,
        )
        all_hits, numbered = number_hits(known=hits, found=found)
        if not numbered:
            return ToolResult(
                content="沒有找到相關的文件片段。", summary="沒有找到相關片段", hits=hits
            )
        return ToolResult(
            content=render_documents(numbered),
            summary=f"找到 {len(numbered)} 個片段",
            hits=all_hits,
        )

    def find_orders(arguments: Mapping[str, object], hits: Sequence[Hit]) -> ToolResult:
        orders = work_orders.find(conn=conn, criteria=work_order_filter(**arguments))
        if not orders:
            return ToolResult(
                content="沒有符合條件的維修單。", summary="沒有符合的維修單", hits=hits
            )
        return ToolResult(
            content="\n".join(describe_work_order(order) for order in orders),
            summary=f"找到 {len(orders)} 張維修單",
            hits=hits,
        )

    def create_order(arguments: Mapping[str, object], hits: Sequence[Hit]) -> ToolResult:
        return submit_order(order=new_work_order(**arguments), hits=hits)

    handlers = {
        SEARCH_DOCUMENTS: search,
        FIND_WORK_ORDERS: find_orders,
        CREATE_WORK_ORDER: create_order,
        **({} if aoi is None else _aoi_handlers(aoi)),
    }

    def execute(*, call: ToolCall, hits: Sequence[Hit]) -> ToolResult:
        handler = handlers.get(call.name)
        if handler is None:
            return _error(f"沒有 {call.name} 這個工具", hits=hits)
        # 沒權限的工具本來就不會提供給模型；這裡再檢查一次，是防模型自己編出工具名稱，
        # 也讓 MCP 這種不經過我們的模型的路徑一樣受限
        permission = REQUIRED_PERMISSION.get(call.name)
        if permission and not can(user, permission):
            allowed = "、".join(ROLE_LABELS[role] for role in roles_with(permission))
            return _error(
                f"{ROLE_LABELS[user.role]}沒有{PERMISSION_LABELS[permission]}的權限，"
                f"要由{allowed}處理",
                hits=hits,
            )
        try:
            return handler(call.arguments, hits)
        # TypeError：模型多給或少給了引數。兩種都回報給模型，讓它修正後重試
        except (InvalidWorkOrderError, InvalidReportQueryError, TypeError) as error:
            return _error(f"引數不正確：{error}", hits=hits)
        except WorkOrderRejectedError as error:
            return _error(str(error), hits=hits)
        except AoiError as error:
            # 模型只拿到一句話；真正的原因（例如連線被拒）留在 log 給維運的人查
            logger.warning("AOI 報表查詢失敗：%s", error, exc_info=error)
            return _error(str(error), hits=hits)

    return execute


def _error(message: str, *, hits: Sequence[Hit]) -> ToolResult:
    return ToolResult(content=message, summary=message.splitlines()[0], hits=hits, is_error=True)
