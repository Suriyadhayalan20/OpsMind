"""Step 6: OpsMind tools as an MCP server.

MCP (Model Context Protocol) = a standard "plug" for AI tools, like USB for AI. 🔌
Our agent uses the tools inside OpsMind. With this server, ANY MCP app (Claude Desktop, Claude Code,
IDEs...) can use the same tools too - no extra code per app.

Run it (an MCP app usually starts it for you):
    python -m app.mcp_server

Example config for an MCP app (e.g. claude_desktop_config.json):
    {"mcpServers": {"opsmind": {"command": "C:/Suriyagithub/OpsMind/.venv/Scripts/python.exe",
                                "args": ["-m", "app.mcp_server"], "cwd": "C:/Suriyagithub/OpsMind"}}}

Safety: tools that change data are marked destructiveHint=True, so the MCP app asks the user before running them.
"""

import asyncio
import json

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from app.config import Settings
from app.industries import load_industries
from app.rag import Retriever, create_embedder
from app.tools import TOOLS, Tool, ToolContext, run_tool

settings = Settings()
INDUSTRIES = sorted(load_industries(settings.industries_dir))
_retriever: Retriever | None = None


def retriever() -> Retriever | None:
    global _retriever
    if _retriever is None and settings.index_dir.exists():
        _retriever = Retriever(settings, create_embedder(settings))
    return _retriever


def mcp_schema(tool: Tool) -> dict:
    """Tools used by every industry need to know WHICH industry, so MCP callers pass it."""
    schema = json.loads(json.dumps(tool.parameters))
    if not tool.industries:
        schema["properties"] = {"industry": {"type": "string", "enum": INDUSTRIES}, **schema["properties"]}
        schema["required"] = ["industry", *schema.get("required", [])]
    return schema


def mcp_tool(tool: Tool) -> types.Tool:
    where = "all industries" if not tool.industries else ", ".join(sorted(tool.industries))
    return types.Tool(
        name=tool.name,
        description=f"{tool.description} (OpsMind, {where})",
        inputSchema=mcp_schema(tool),
        annotations=types.ToolAnnotations(readOnlyHint=not tool.needs_approval, destructiveHint=tool.needs_approval),
    )


async def list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[mcp_tool(t) for t in TOOLS.values()])


async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    tool = TOOLS.get(params.name)
    if tool is None:
        return types.CallToolResult(content=[types.TextContent(text=f"Unknown tool {params.name}")], isError=True)
    args = dict(params.arguments or {})
    industry = args.pop("industry", None) or next(iter(tool.industries), "banking")
    result = await run_tool(tool, args, ToolContext(industry, retriever()))
    return types.CallToolResult(
        content=[types.TextContent(text=json.dumps(result, ensure_ascii=False))],
        structuredContent=result,
        isError="error" in result,
    )


server = Server(
    "opsmind",
    version="0.6.0",
    instructions="OpsMind company tools: policy search, EMI, orders, leave, claims, tickets. "
    "Tools marked destructive change data - confirm with the user first.",
    on_list_tools=list_tools,
    on_call_tool=call_tool,
)


async def main() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
