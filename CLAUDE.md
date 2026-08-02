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

### Persistent Storage
The MCP server exposes tools to store/retrieve raw JSON data in a persistent store (Azure Files share mounted at `/app/data` in production):

- `store_data(key, data, overwrite=True)` - store raw JSON under a key
- `get_data(key)` - retrieve stored JSON by key
- `list_data()` - list all stored keys with metadata
- `delete_data(key)` - delete stored data by key

Keys must be 1-128 chars of `[A-Za-z0-9_.-]`. Data is stored as individual `.json` files under `/app/data/storage` (override with `MCP_STORAGE_DIR` env var).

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
