import asyncio

from mcp.server.mcpserver import MCPServer

from sop_rag.domain.tools import AOI_TOOL_SPECS, TOOL_SPECS
from sop_rag.mcp_server import add_aoi_tools, server


def tool_schemas(mcp_server):
    return {tool.name: tool.input_schema for tool in asyncio.run(mcp_server.list_tools())}


def test_server_lists_only_the_core_tools_until_aoi_is_added():
    assert set(tool_schemas(server)) == {spec.name for spec in TOOL_SPECS}


def test_aoi_tools_take_the_same_arguments_as_the_shared_specs():
    aoi_server = MCPServer("test")
    add_aoi_tools(aoi_server)

    assert {
        name: set(schema["properties"]) for name, schema in tool_schemas(aoi_server).items()
    } == {spec.name: set(spec.input_schema["properties"]) for spec in AOI_TOOL_SPECS}
