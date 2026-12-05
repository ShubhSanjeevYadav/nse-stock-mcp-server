# NSE Stock Market & Portfolio MCP Server

A [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server, written in Python with
**FastMCP**, that lets an AI assistant such as Claude Desktop read live **NSE** stock data and manage
a personal watchlist stored in a local **SQLite** database.

**Tech stack:** Python · FastMCP · yfinance · Pandas · SQLite

---

## Architecture

```
Claude Desktop (MCP client)
        │  JSON-RPC over stdio
        ▼
   server.py (FastMCP)
   ├── Tools      get_stock_quote · add_to_watchlist · remove_from_watchlist
   ├── Resource   watchlist://summary
   ├── Prompt     portfolio_health_check
   └── SQLite (portfolio.db)
         ├── watchlist    – the user's saved tickers
         └── quote_cache  – 5-minute cache of yfinance results
                 │ (cache miss only)
                 ▼
             yfinance → Yahoo Finance
```

### The three MCP building blocks

| Primitive | Who controls it | What it is here |
|-----------|-----------------|-----------------|
| **Tool** (`@mcp.tool`) | The AI model decides to call it | Actions: fetch a quote, add or remove a watchlist stock |
| **Resource** (`@mcp.resource`) | The app/user attaches it as context | Read-only `watchlist://summary` report |
| **Prompt** (`@mcp.prompt`) | The user picks it | Reusable `portfolio_health_check` instruction template |

Python type hints and docstrings on each tool are turned by FastMCP into the JSON schema and
description that the AI reads to decide when and how to call the tool.

### Tools

- **`get_stock_quote(ticker)`**: normalizes the ticker (`tcs` → `TCS.NS`), checks the cache, otherwise
  downloads 3 months of daily prices, and returns price, daily % change, 20-day SMA, 50-day SMA and a
  `BULLISH`/`BEARISH` signal. Bad tickers, empty data and network errors return `{"error": ...}`
  instead of crashing.
- **`add_to_watchlist(ticker, notes="")`**: validates the ticker (by fetching a quote, which also warms the
  cache) and inserts it, or updates its notes if it already exists (SQLite upsert).
- **`remove_from_watchlist(ticker)`**: deletes the ticker and reports whether it was actually there.

### Signal logic

`BULLISH` when the 20-day SMA is above the 50-day SMA (short-term momentum above the longer trend),
otherwise `BEARISH`. It is a trend-state indicator, not a trading recommendation.

### SQLite & caching

- Both tables are created automatically on startup (`CREATE TABLE IF NOT EXISTS`).
- Every query uses **parameterized `?` placeholders**, never string formatting, which prevents SQL injection.
- `quote_cache` stores the computed quote with a `cached_at` Unix timestamp. If a row is younger than
  **300 seconds** it is returned directly (`"source": "cache"`), so repeated questions don't trigger
  extra `yfinance` network calls or Yahoo rate-limit errors.
- `portfolio.db` is created next to `server.py`, so it works regardless of the working directory
  Claude Desktop launches the process from.

### Design notes

- **No `print()` in `server.py`.** The stdio transport uses stdout for JSON-RPC messages, so any
  stray print would corrupt the protocol stream.
- The core logic lives in plain helper functions (`fetch_quote`, `normalize_ticker`, `run_sql`). The tool
  and the resource both call the same helper, which avoids calling one MCP tool from another.
- Only NSE (`.NS`) tickers are supported.

---

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Test locally (no Claude Desktop needed)

```bash
python test_server.py
```

This connects to the server in-memory with `fastmcp.Client`, lists the registered tools, resources and
prompts, then adds `RELIANCE` to the watchlist, fetches `RELIANCE.NS`, tries an invalid ticker, and reads
`watchlist://summary`. It needs an internet connection for the live yfinance data.

## Connect to Claude Desktop

1. Open the config file (create it if missing):
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`
2. Add the server, using **absolute paths** and the Python from your virtual environment:

```json
{
  "mcpServers": {
    "nse-portfolio": {
      "command": "/absolute/path/to/nse-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/nse-mcp/server.py"]
    }
  }
}
```

On Windows use `C:\\path\\to\\nse-mcp\\.venv\\Scripts\\python.exe` and
`C:\\path\\to\\nse-mcp\\server.py`.

3. Fully quit and restart Claude Desktop. The server's tools appear in the tools menu.
4. Try: *"Add INFY and TCS to my watchlist"*, *"What's the signal for HDFCBANK?"*, or run the
   `portfolio_health_check` prompt.

## Project structure

```
server.py          # the entire MCP server
test_server.py     # local async test client
requirements.txt   # fastmcp, yfinance, pandas
portfolio.db       # created automatically on first run
```

> Market data comes from Yahoo Finance via yfinance and may be delayed. This project is for learning and
> is not financial advice.
