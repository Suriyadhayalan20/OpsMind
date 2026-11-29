"""Try the OpsMind MCP server like a real MCP app would: start it, list tools, call two of them.

    python -m scripts.try_mcp
"""

import asyncio
import json
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from app.config import BASE_DIR


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], cwd=str(BASE_DIR))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"🔌 Connected. The server offers {len(tools)} tools:")
            for t in tools:
                risky = " ⚠️ changes data" if t.annotations and t.annotations.destructive_hint else ""
                print(f"   - {t.name}{risky}")

            for name, args in [
                ("calculate_emi", {"principal": 500000, "annual_rate_percent": 10, "months": 60}),
                ("track_order", {"order_id": "OD1001"}),
            ]:
                result = await session.call_tool(name, args)
                print(f"\n🔧 {name}({args})\n   -> {json.loads(result.content[0].text)}")


if __name__ == "__main__":
    asyncio.run(main())
