"""MCP server：把 SOP 搜尋與維修單工具開放給外部的 agent（Claude Code、Claude Desktop 等）。

    uv run python -m sop_rag.mcp_server      # stdio

工具規格與實作跟 /agent 完全共用，差別只在誰來決定要呼叫哪個工具。
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from sop_rag.adapters import db, embedding
from sop_rag.config import get_settings
from sop_rag.domain.tools import (
    CREATE_WORK_ORDER,
    FIND_WORK_ORDERS,
    SEARCH_DOCUMENTS,
    TOOL_SPECS,
    ToolCall,
)
from sop_rag.services.tools import build_executor

DESCRIPTIONS = {spec.name: spec.description for spec in TOOL_SPECS}

server = MCPServer(
    "sop-rag",
    instructions="青禾精密（虛構）的 SOP 文件搜尋與設備維修單（MF-11）查詢、建立。",
)


def _run(name: str, arguments: dict[str, object]) -> str:
    settings = get_settings()
    with db.connect(settings.database_url) as conn:
        execute = build_executor(
            conn=conn,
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


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
