"""NSE Stock Market & Portfolio MCP Server (FastMCP + yfinance + SQLite).

NOTE: Never call print() here. stdio transport uses stdout for JSON-RPC
messages, so a stray print would corrupt the protocol stream.
"""
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import yfinance as yf
from fastmcp import FastMCP

mcp = FastMCP("NSE Stock Market & Portfolio Server")

# Store the DB next to this file so it works no matter where Claude Desktop launches us.
DB_PATH = Path(__file__).parent / "portfolio.db"
CACHE_TTL_SECONDS = 300  # 5-minute cache to avoid hammering yfinance
TICKER_PATTERN = re.compile(r"^[A-Z0-9&-]{1,20}\.NS$")  # e.g. RELIANCE.NS, M&M.NS


# ---- Database helpers ----
def run_sql(query: str, params: tuple = (), fetch: bool = False):
    """Run ONE parameterized query (? placeholders prevent SQL injection).

    Returns rows if fetch=True, otherwise the number of affected rows.
    """
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(query, params)
        result = cursor.fetchall() if fetch else cursor.rowcount
        conn.commit()
        return result


def init_db() -> None:
    """Create both tables on startup if they don't exist yet."""
    run_sql("""CREATE TABLE IF NOT EXISTS watchlist (ticker TEXT PRIMARY KEY, notes TEXT,
               added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    run_sql("""CREATE TABLE IF NOT EXISTS quote_cache (ticker TEXT PRIMARY KEY, price REAL,
               change_pct REAL, sma_20 REAL, sma_50 REAL, signal TEXT, cached_at REAL)""")


init_db()


# ---- Core logic (plain functions, so tools and resources can both reuse them) ----
def normalize_ticker(ticker: str) -> str | None:
    """Uppercase, trim, append '.NS' if missing; return None if the format is invalid."""
    ticker = ticker.strip().upper()
    if not ticker.endswith(".NS"):
        ticker += ".NS"
    return ticker if TICKER_PATTERN.match(ticker) else None


def fetch_quote(ticker: str) -> dict:
    """Return a quote dict for an NSE ticker (cache first, then yfinance).

    Never raises: any problem comes back as {"error": "..."} instead.
    """
    symbol = normalize_ticker(ticker)
    if symbol is None:
        return {"error": f"Invalid ticker format: '{ticker}'"}

    # 1) Cache lookup: reuse the row if it is younger than 5 minutes.
    rows = run_sql("SELECT * FROM quote_cache WHERE ticker = ?", (symbol,), fetch=True)
    if rows and time.time() - rows[0]["cached_at"] < CACHE_TTL_SECONDS:
        cached = {k: rows[0][k] for k in ("ticker", "price", "change_pct", "sma_20", "sma_50", "signal")}
        return {**cached, "source": "cache"}

    # 2) Cache miss: download ~3 months of daily prices.
    try:
        df = yf.download(symbol, period="3mo", progress=False, multi_level_index=False)
    except Exception as exc:  # network errors, rate limits, etc.
        return {"error": f"Could not fetch data for {symbol}: {exc}"}

    if df is None or df.empty or "Close" not in df.columns:
        return {"error": f"No market data found for {symbol}. Is it a valid NSE ticker?"}
    close = df["Close"].dropna()
    if len(close) < 50:  # need 50 trading days for the 50-day SMA
        return {"error": f"Not enough price history for {symbol} to compute SMAs."}

    # 3) Calculate indicators with Pandas.
    price = float(close.iloc[-1])
    change_pct = float((close.iloc[-1] / close.iloc[-2] - 1) * 100)
    sma_20 = float(close.rolling(20).mean().iloc[-1])
    sma_50 = float(close.rolling(50).mean().iloc[-1])
    # Short-term average above long-term average = bullish trend, otherwise bearish.
    signal = "BULLISH" if sma_20 > sma_50 else "BEARISH"

    quote = {"ticker": symbol, "price": round(price, 2), "change_pct": round(change_pct, 2),
             "sma_20": round(sma_20, 2), "sma_50": round(sma_50, 2), "signal": signal}

    # 4) Save to cache (INSERT OR REPLACE overwrites any stale row).
    run_sql(
        "INSERT OR REPLACE INTO quote_cache VALUES (?, ?, ?, ?, ?, ?, ?)",
        (symbol, quote["price"], quote["change_pct"], quote["sma_20"],
         quote["sma_50"], signal, time.time()),
    )
    return {**quote, "source": "live"}


# ---- MCP Tools: actions the AI can call ----
@mcp.tool
def get_stock_quote(ticker: str) -> dict:
    """Get the latest price, daily % change, 20/50-day SMA and bullish/bearish
    signal for an NSE stock. '.NS' is added automatically (e.g. 'TCS' -> 'TCS.NS')."""
    return fetch_quote(ticker)


@mcp.tool
def add_to_watchlist(ticker: str, notes: str = "") -> str:
    """Add an NSE stock to the watchlist (or update its notes if already saved)."""
    quote = fetch_quote(ticker)  # doubles as ticker validation; also warms the cache
    if "error" in quote:
        return f"Not added. {quote['error']}"
    # ON CONFLICT keeps the original added_at and only updates the notes.
    run_sql(
        """INSERT INTO watchlist (ticker, notes) VALUES (?, ?)
           ON CONFLICT(ticker) DO UPDATE SET notes = excluded.notes""",
        (quote["ticker"], notes),
    )
    return f"{quote['ticker']} saved to watchlist."


@mcp.tool
def remove_from_watchlist(ticker: str) -> str:
    """Remove an NSE stock from the watchlist."""
    symbol = normalize_ticker(ticker)
    if symbol is None:
        return f"Invalid ticker format: '{ticker}'"
    deleted = run_sql("DELETE FROM watchlist WHERE ticker = ?", (symbol,))
    return f"{symbol} removed from watchlist." if deleted else f"{symbol} was not in the watchlist."


# ---- MCP Resource: read-only data the AI can load as context ----
@mcp.resource("watchlist://summary")
def watchlist_summary() -> str:
    """Formatted summary of every watchlist stock with its latest SMA signal."""
    rows = run_sql("SELECT ticker, notes FROM watchlist ORDER BY ticker", fetch=True)
    if not rows:
        return "Watchlist is empty. Use add_to_watchlist to add NSE stocks."

    lines = ["PORTFOLIO WATCHLIST SUMMARY", "=" * 27]
    for row in rows:
        q = fetch_quote(row["ticker"])
        if "error" in q:
            lines.append(f"{row['ticker']}: data unavailable ({q['error']})")
            continue
        line = (f"{q['ticker']}: Rs {q['price']} ({q['change_pct']:+.2f}%) | "
                f"SMA20 {q['sma_20']} | SMA50 {q['sma_50']} | {q['signal']}")
        lines.append(line + (f" | Note: {row['notes']}" if row["notes"] else ""))
    return "\n".join(lines)


# ---- MCP Prompt: a reusable instruction template the user can trigger ----
@mcp.prompt
def portfolio_health_check() -> str:
    """Prompt template for reviewing the health of the saved watchlist."""
    return (
        "Read the resource watchlist://summary and review my NSE watchlist. "
        "Count how many stocks have BULLISH vs BEARISH SMA signals (20-day vs 50-day), "
        "list which are which, and highlight risks such as heavy bearish concentration, "
        "large daily drops, or stocks with unavailable data. "
        "Finish with a short, balanced summary. This is not financial advice."
    )


if __name__ == "__main__":
    mcp.run()  # default transport is stdio
