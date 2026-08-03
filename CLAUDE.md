# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an MCP (Model Context Protocol) server for the Groww trading platform, built using the `growwapi` Python SDK and the `mcp` Python SDK (FastMCP). It exposes Groww trading functionality as MCP tools that can be consumed by LLM applications.

## Build & Development Commands

```bash
# Install dependencies
uv add growwapi "mcp[cli]"

# Or with pip
pip install growwapi "mcp[cli]"

# Run MCP server
python server.py
# Or with uv
uv run python server.py

# Run with specific transport
python server.py --transport stdio
python server.py --transport streamable-http
```

## Architecture

### MCP Server Structure

```python
from mcp.server.fastmcp import FastMCP
from growwapi import GrowwAPI, GrowwFeed

mcp = FastMCP("Groww Trading")

@mcp.tool()
def tool_name(param: type) -> return_type:
    """Tool description"""
    # Implementation
```

### Data Storage Layer

`src/growmcp/storage.py` is a standalone SQLite-backed JSON document store used
by the `store_data` / `get_data` / ... tools in `src/growmcp/tools/storage.py`.
It has **no Groww dependency** and is deliberately kept in a separate DB file
from the admin console's `admin.db`.

```python
from growmcp.storage import get_data_store
store = get_data_store()                  # singleton, path from MCP_DATA_DB_PATH
store.put("trade_journal", key="2024-01-15", data={...}, tags=["nifty"])
store.get("trade_journal", "2024-01-15")
store.query("trade_journal", json_path="$.symbol", equals="INFY")
store.collections()
```

Key points when editing:
- Documents are keyed by `(collection, key)`; `collection`/`key` are validated
  against `^[A-Za-z0-9._:-]{1,128}$` before touching SQL.
- `query()` builds a `json_extract(data, ?)` predicate — the path is
  pattern-validated and all values are bound parameters, never interpolated.
- **Do not enable WAL**: WAL needs a shared-memory file that Azure Files (SMB)
  doesn't support, and the snapshotter would have to copy the side files too.
  The store uses `journal_mode=TRUNCATE` + `busy_timeout` + a module-level
  `threading.Lock`.
- **SQLite never runs on the SMB share itself.** `MCP_DATA_DB_PATH` is the
  *durable* path; `growmcp/dbsync.py` restores it to local disk at startup, runs
  SQLite there, and snapshots back periodically. Keep it that way — pointing
  SQLite straight at `/app/data` reproduces the `database is locked` crash-loop.
- Limits (`MCP_DATA_MAX_DOC_BYTES`, `MCP_DATA_MAX_DOCS`, `limit` capped at 500)
  exist to protect the model's context window — keep them when adding tools.

### Groww SDK Authentication

Two authentication methods:

1. **API Key + Secret** (requires daily approval):
```python
access_token = GrowwAPI.get_access_token(api_key="KEY", secret="SECRET")
groww = GrowwAPI(access_token)
```

2. **TOTP Flow** (no expiry):
```python
import pyotp
totp = pyotp.TOTP('TOTP_SECRET').now()
access_token = GrowwAPI.get_access_token(api_key="TOTP_TOKEN", totp=totp)
```

## Groww SDK Key Methods

### Orders
- `place_order(trading_symbol, quantity, validity, exchange, segment, product, order_type, transaction_type, price?, trigger_price?, order_reference_id?)`
- `modify_order(quantity, order_type, segment, groww_order_id, price?, trigger_price?)`
- `cancel_order(segment, groww_order_id)`

### Portfolio
- `get_holdings_for_user(timeout=5)`
- `get_positions_for_user(segment=None)` - segments: SEGMENT_CASH, SEGMENT_FNO, SEGMENT_COMMODITY
- `get_position_for_trading_symbol(trading_symbol, segment)`

### Market Data
- `get_quote(exchange, segment, trading_symbol)` - full quote with bid/ask, greeks, circuit limits
- `get_ltp(segment, exchange_trading_symbols)` - up to 50 symbols
- `get_ohlc(segment, exchange_trading_symbols)` - up to 50 symbols
- `get_historical_candles(exchange, segment, trading_symbol, start_time, end_time, interval_in_minutes?)`

### Instruments
- `get_instrument_by_groww_symbol(groww_symbol)` - e.g., "NSE-RELIANCE"
- `get_instrument_by_exchange_and_trading_symbol(exchange, trading_symbol)`
- `get_instrument_by_exchange_token(exchange_token)`
- `get_all_instruments()` - returns pandas DataFrame

### Margin
- `get_available_margin_details()`
- `get_order_margin_details(trading_symbol, quantity, exchange, segment, product, order_type, transaction_type, price?)`

### Live Feed (WebSocket)
```python
feed = GrowwFeed(groww)
feed.subscribe_ltp(instruments_list, on_data_received=callback)
feed.consume()  # blocking
feed.get_ltp()  # polling
feed.unsubscribe_ltp(instruments_list)
```

Additional feeds: `subscribe_index_value()`, `subscribe_market_depth()`, `subscribe_fno_order_updates()`, `subscribe_equity_order_updates()`, `subscribe_fno_position_updates()`

### Analysis & F&O
- `get_greeks(exchange, underlying, trading_symbol, expiry)` - Greeks for a specific option
- `get_option_chain(exchange, underlying, expiry_date)` - Full option chain with Greeks
- `get_contracts(exchange, underlying_symbol, expiry_date)` - F&O contracts for a symbol
- `get_expiries(exchange, underlying_symbol, year?, month?)` - Expiry dates for a symbol
- `get_user_profile()` - User profile details
- `get_historical_candles(exchange, segment, groww_symbol, start_time, end_time, candle_interval)` - V2 bulk candles

## SDK Constants

```python
groww.EXCHANGE_NSE, groww.EXCHANGE_BSE, groww.EXCHANGE_MCX
groww.SEGMENT_CASH, groww.SEGMENT_FNO, groww.SEGMENT_COMMODITY
groww.VALIDITY_DAY, groww.VALIDITY_IOC
groww.ORDER_TYPE_LIMIT, groww.ORDER_TYPE_MARKET, groww.ORDER_TYPE_STOP_LOSS, groww.ORDER_TYPE_STOP_LOSS_MARKET
groww.TRANSACTION_TYPE_BUY, groww.TRANSACTION_TYPE_SELL
groww.PRODUCT_CNC, groww.PRODUCT_MIS
```

## Rate Limits

| Category | Per Second | Per Minute |
|----------|-----------|-----------|
| Orders (create/modify/cancel) | 15 | 250 |
| Live Data (quote, LTP, OHLC) | 10 | 300 |
| Non-Trading (status, positions, holdings, margin) | 20 | 500 |

Live feed: max 1000 concurrent subscriptions.

## Historical Data Constraints

| Interval | Max Duration | Data Availability |
|----------|--------------|-------------------|
| 1 min | 7 days | Last 3 months |
| 5 min | 15 days | Last 3 months |
| 1 hour | 150 days | Last 3 months |
| 1 day | 1080 days | Full history |
| 1 week | No limit | Full history |

## Additional Tool Modules

The MCP server exposes tools from these modules:

| Module | Tools |
|--------|-------|
| `analysis.py` | `get_greeks_for_contract`, `aggregate_greeks`, `get_oi_analysis`, `get_atm_straddle`, `get_options_payoff` |
| `indicators.py` | `get_technical_indicators`, `detect_candlestick_patterns` |
| `screener.py` | `screen_etfs`, `screen_fundamental_signals`, `screen_technical_signals` |
| `fno.py` | `get_fno_expiries`, `get_fno_contracts`, `get_filtered_fno_data` |
| `market_info.py` | `get_ipo_details`, `get_ipo_listings`, `get_trending_stocks` |
| `profile.py` | `get_user_profile`, `get_mf_details` |
| `utils.py` | `compute_numbers` |

## Data Storage Tools

Generic JSON document store for persisting state across sessions (trade
journals, watchlists, strategy notes). Backed by `src/growmcp/storage.py`.

| Tool | Signature (key args) |
|------|----------------------|
| `store_data` | `(collection, data, key?, tags?, ttl_seconds?)` — create/replace |
| `get_data` | `(collection, key)` |
| `list_data` | `(collection, key_prefix?, tag?, limit?, offset?, include_data?)` |
| `query_data` | `(collection, json_path, equals?/contains?, limit?)` |
| `update_data` | `(collection, key, data, merge?)` — never creates |
| `delete_data` | `(collection, key)` |
| `delete_collection` | `(collection, confirm=True)` |
| `list_collections` | `()` — call first to discover existing data |

Config: `MCP_DATA_DB_PATH` (default `/app/data/mcpdata.db`, falls back to
`~/.growmcp/mcpdata.db`), `MCP_DATA_MAX_DOC_BYTES`, `MCP_DATA_MAX_DOCS`.

Every tool returns a JSON string and reports failures as
`{"ok": false, "error": "..."}` rather than raising, so the model can recover.

> **This store is durable.** In the Azure deployment it is backed by an Azure
> Files share, so documents survive restarts and redeploys. SQLite runs on local
> disk and is snapshotted to the share every 10s (see `src/growmcp/dbsync.py`),
> so an ungraceful kill can lose at most the last ~10s of writes; a normal
> restart loses nothing.
>
> Still call `list_collections` at the start of a session to see what exists,
> rather than assuming a particular collection or key is present.

