"""MCP server：把 SOP 搜尋、維修單與 AOI 報表工具開放給外部的 agent（例如 Claude Code）。

    uv run python -m sop_rag.mcp_server      # stdio

工具規格與實作跟 /agent 共用，差別有兩個：誰來決定要呼叫哪個工具，以及開單是直接成立
（對方的 agent 有自己的確認機制）而不是先出草稿。

MCP 沒有登入畫面，一律以 MCP_USERNAME 指定的帳號執行：能看哪些文件、能不能開單都照那個帳號的角色。
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from sop_rag.adapters import db, embedding, users
from sop_rag.config import get_settings
from sop_rag.domain.tools import (
    AOI_TOOL_SPECS,
    CREATE_WORK_ORDER,
    FIND_WORK_ORDERS,
    GET_DEFECT_DISTRIBUTION,
    GET_YIELD_REPORT,
    SEARCH_DOCUMENTS,
    TOOL_SPECS,
    ToolCall,
)
from sop_rag.services.aoi_reports import build_aoi_reports
from sop_rag.services.retrieval import build_reranker
from sop_rag.services.tools import build_executor, commit_order

DESCRIPTIONS = {spec.name: spec.description for spec in (*TOOL_SPECS, *AOI_TOOL_SPECS)}

server = MCPServer(
    "sop-rag",
    instructions="青禾精密（虛構）的 SOP 文件搜尋與設備維修單（MF-11）查詢、建立。",
)


def _run(name: str, arguments: dict[str, object]) -> str:
    settings = get_settings()
    with db.connect(settings.database_url) as conn:
        stored = users.find(conn=conn, username=settings.mcp_username)
        if stored is None:
            raise ToolError(f"找不到 MCP_USERNAME 指定的帳號：{settings.mcp_username}")
        execute = build_executor(
            conn=conn,
            rerank=build_reranker(settings),
            user=stored.user,
            submit_order=commit_order(conn=conn, user=stored.user),
            aoi=build_aoi_reports(settings),
            embed=lambda texts: embedding.embed_texts(
                model_name=settings.embedding_model, texts=texts
            ),
            top_k=settings.retrieval_top_k,
            min_score=settings.min_relevance_score,
        )
        result = execute(call=ToolCall(id="", name=name, arguments=arguments), hits=[])
    if result.is_error:
        # ToolError 的訊息會原樣放進 isError 的工具結果；丟別種例外，對方只會看到「執行失敗」
        raise ToolError(result.content)
    return result.content


@server.tool(name=SEARCH_DOCUMENTS, description=DESCRIPTIONS[SEARCH_DOCUMENTS])
def search_documents(query: str) -> str:
    return _run(SEARCH_DOCUMENTS, {"query": query})


@server.tool(name=FIND_WORK_ORDERS, description=DESCRIPTIONS[FIND_WORK_ORDERS])
def find_work_orders(
    order_no: str | None = None, machine_id: str | None = None, status: str | None = None
) -> str:
    return _run(
        FIND_WORK_ORDERS, {"order_no": order_no, "machine_id": machine_id, "status": status}
    )


@server.tool(name=CREATE_WORK_ORDER, description=DESCRIPTIONS[CREATE_WORK_ORDER])
def create_work_order(machine_id: str, description: str, priority: str = "normal") -> str:
    return _run(
        CREATE_WORK_ORDER,
        {"machine_id": machine_id, "description": description, "priority": priority},
    )


def get_yield_report(
    start_date: str, end_date: str, group_by: str, machine: str | None = None
) -> str:
    return _run(
        GET_YIELD_REPORT,
        {
            "start_date": start_date,
            "end_date": end_date,
            "group_by": group_by,
            "machine": machine,
        },
    )


def get_defect_distribution(start_date: str, end_date: str, machine: str | None = None) -> str:
    return _run(
        GET_DEFECT_DISTRIBUTION,
        {"start_date": start_date, "end_date": end_date, "machine": machine},
    )


def add_aoi_tools(mcp_server: MCPServer) -> None:
    for tool in (get_yield_report, get_defect_distribution):
        mcp_server.add_tool(tool, name=tool.__name__, description=DESCRIPTIONS[tool.__name__])


def main() -> None:
    # 沒接 AOI 系統就不列出這兩個工具，跟助理模式一致
    if get_settings().aoi_base_url:
        add_aoi_tools(server)
    server.run()


if __name__ == "__main__":
    main()
