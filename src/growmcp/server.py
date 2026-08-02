"""Main MCP server for Groww trading platform."""

from mcp.server.fastmcp import FastMCP

from .tools.orders import register_order_tools
from .tools.portfolio import register_portfolio_tools
from .tools.market_data import register_market_data_tools
from .tools.instruments import register_instrument_tools
from .tools.margin import register_margin_tools
from .tools.feeds import register_feed_tools
from .tools.storage import register_storage_tools

# Initialize the MCP server
mcp = FastMCP(
    "Groww Trading",
    instructions="""
    Groww Trading MCP Server - Access the Groww trading platform.

    Available capabilities:
    - Orders: Place, modify, and cancel orders across Equity, F&O, and Commodities
    - Portfolio: View holdings and positions
    - Market Data: Get quotes, LTP, OHLC, and historical candle data
    - Instruments: Search and lookup trading instruments
    - Margin: Check available margin and calculate order margin requirements
    - Live Feeds: Subscribe to real-time price updates via WebSocket
    - Data Storage: Persist arbitrary JSON documents that survive across
      sessions (trade journals, watchlists, strategy notes, analysis output).
      Call list_collections() at the start of a session to see what you
      previously saved.

    Exchanges: NSE, BSE, MCX
    Segments: CASH (equity), FNO (derivatives), COMMODITY
    Products: CNC (delivery), MIS (intraday), NRML (F&O normal)
    Order Types: LIMIT, MARKET, STOP_LOSS, STOP_LOSS_MARKET
    """,
)

# Register all tools
register_order_tools(mcp)
register_portfolio_tools(mcp)
register_market_data_tools(mcp)
register_instrument_tools(mcp)
register_margin_tools(mcp)
register_feed_tools(mcp)
register_storage_tools(mcp)


def main():
    """Run the MCP server with stdio transport."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
