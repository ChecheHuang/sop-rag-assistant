"""助理工具的實作：驗證模型給的引數 → 查或寫資料 → 把結果寫成給模型看的文字。"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import psycopg

from sop_rag.adapters import work_orders
from sop_rag.domain.prompting import number_hits, render_documents
from sop_rag.domain.retrieval import Hit
from sop_rag.domain.tools import (
    CREATE_WORK_ORDER,
    FIND_WORK_ORDERS,
    MAX_QUERY_LENGTH,
    SEARCH_DOCUMENTS,
    ToolCall,
)
from sop_rag.domain.work_orders import (
    InvalidWorkOrderError,
    describe_work_order,
    new_work_order,
    work_order_filter,
)
from sop_rag.services.ingestion import Embedder
from sop_rag.services.retrieval import find_relevant_hits


@dataclass(frozen=True)
class ToolResult:
    # 給模型看的完整結果
    content: str
    # 給使用者看的一句話（畫面上的步驟列）
    summary: str
    # 到目前為止搜尋到的全部切塊；只有搜尋工具會讓它變多
    hits: Sequence[Hit]
    is_error: bool = False


ToolExecutor = Callable[..., ToolResult]


def build_executor(
    *, conn: psycopg.Connection, embed: Embedder, top_k: int, min_score: float
) -> ToolExecutor:
    def search(arguments: Mapping[str, object], hits: Sequence[Hit]) -> ToolResult:
        query = arguments.get("query")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= MAX_QUERY_LENGTH:
            return _error(f"query 須為 1～{MAX_QUERY_LENGTH} 字的文字", hits=hits)
        found = find_relevant_hits(
            conn=conn, question=query.strip(), embed=embed, top_k=top_k, min_score=min_score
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
        order = new_work_order(**arguments)
        # 「同一台機台不重複開單」是業務規則，寫在程式裡而不是只交代在 prompt：模型忘了先查也擋得住
        unresolved = work_orders.find_unresolved(conn=conn, machine_id=order.machine_id)
        if unresolved:
            return _error(
                f"{order.machine_id} 已有未結案的維修單，沒有重複開單：\n"
                + "\n".join(describe_work_order(o) for o in unresolved),
                hits=hits,
            )
        try:
            created = work_orders.create(conn=conn, order=order)
        except work_orders.UnknownMachineError:
            known = "、".join(work_orders.machine_ids(conn))
            return _error(
                f"機台主檔沒有 {order.machine_id}，沒有開單。現有機台：{known}", hits=hits
            )
        return ToolResult(
            content="已建立維修單：" + describe_work_order(created),
            summary=f"已建立 {created.order_no}",
            hits=hits,
        )

    handlers = {
        SEARCH_DOCUMENTS: search,
        FIND_WORK_ORDERS: find_orders,
        CREATE_WORK_ORDER: create_order,
    }

    def execute(*, call: ToolCall, hits: Sequence[Hit]) -> ToolResult:
        handler = handlers.get(call.name)
        if handler is None:
            return _error(f"沒有 {call.name} 這個工具", hits=hits)
        try:
            return handler(call.arguments, hits)
        # TypeError：模型多給或少給了引數。兩種都回報給模型，讓它修正後重試
        except (InvalidWorkOrderError, TypeError) as error:
            return _error(f"引數不正確：{error}", hits=hits)

    return execute


def _error(message: str, *, hits: Sequence[Hit]) -> ToolResult:
    return ToolResult(content=message, summary=message.splitlines()[0], hits=hits, is_error=True)
