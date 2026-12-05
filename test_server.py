"""Local test script: talks to the server in-memory, no Claude Desktop needed.

Run with:  python test_server.py
(print() is fine here; only server.py must avoid it because of stdio transport.)
"""
import asyncio

from fastmcp import Client

from server import mcp


async def main() -> None:
    # Client(mcp) connects directly to the server object in-process.
    async with Client(mcp) as client:
        # 1) Discovery: what does the server expose?
        print("Tools:    ", [t.name for t in await client.list_tools()])
        print("Resources:", [str(r.uri) for r in await client.list_resources()])
        print("Prompts:  ", [p.name for p in await client.list_prompts()])

        # 2) Tool: add a stock to the watchlist
        result = await client.call_tool(
            "add_to_watchlist", {"ticker": "RELIANCE", "notes": "Long-term hold"}
        )
        print("\nadd_to_watchlist ->", result.data)

        # 3) Tool: get a quote. add_to_watchlist already fetched RELIANCE.NS,
        #    so both calls below are served from the SQLite cache ("source": "cache").
        for attempt in (1, 2):
            quote = await client.call_tool("get_stock_quote", {"ticker": "RELIANCE.NS"})
            print(f"get_stock_quote #{attempt} ->", quote.data)

        # 4) Tool: invalid ticker must return an error dict, not crash
        bad = await client.call_tool("get_stock_quote", {"ticker": "NOTAREALSTOCK123"})
        print("invalid ticker ->", bad.data)

        # 5) Resource: portfolio summary
        contents = await client.read_resource("watchlist://summary")
        print("\n" + contents[0].text)

        # 6) Prompt: fetch the reusable template
        prompt = await client.get_prompt("portfolio_health_check")
        print("\nPrompt ->", prompt.messages[0].content.text)


if __name__ == "__main__":
    asyncio.run(main())
