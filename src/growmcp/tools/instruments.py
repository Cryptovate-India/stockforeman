"""Instrument lookup tools for Groww MCP server."""

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_instrument_tools(mcp: FastMCP) -> None:
    """Register instrument lookup tools with the MCP server."""

    @mcp.tool()
    def search_instrument_by_groww_symbol(groww_symbol: str) -> dict:
        """Search for an instrument using Groww's proprietary identifier.

        Args:
            groww_symbol: Groww's internal identifier (e.g., "NSE-RELIANCE")

        Returns:
            dict with instrument details including:
            - exchange, exchange_token, trading_symbol
            - instrument_type, segment, lot_size
            - strike_price, expiry_date (for derivatives)
            - buy_allowed, sell_allowed
        """
        groww = get_groww_client()
        return groww.get_instrument_by_groww_symbol(groww_symbol=groww_symbol)

    @mcp.tool()
    def search_instrument_by_trading_symbol(
        exchange: str, trading_symbol: str
    ) -> dict:
        """Search for an instrument using exchange and trading symbol.

        Args:
            exchange: Stock exchange - NSE, BSE, or MCX
            trading_symbol: Standard trading symbol (e.g., "RELIANCE")

        Returns:
            dict with instrument details including:
            - exchange, exchange_token, trading_symbol, groww_symbol
            - instrument_type, segment, lot_size
            - strike_price, expiry_date (for derivatives)
        """
        groww = get_groww_client()

        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }

        return groww.get_instrument_by_exchange_and_trading_symbol(
            exchange=exchange_map.get(exchange.upper(), exchange),
            trading_symbol=trading_symbol,
        )

    @mcp.tool()
    def search_instrument_by_exchange_token(exchange_token: str) -> dict:
        """Search for an instrument using the unique exchange-assigned token.

        Args:
            exchange_token: Unique identifier assigned by the exchange (e.g., "2885" for RELIANCE on NSE)

        Returns:
            dict with instrument details including:
            - exchange, exchange_token, trading_symbol, groww_symbol
            - instrument_type, segment, lot_size
        """
        groww = get_groww_client()
        return groww.get_instrument_by_exchange_token(exchange_token=exchange_token)

    @mcp.tool()
    def get_all_instruments_summary() -> dict:
        """Get a summary of all available instruments.

        Returns a summarized view of the instrument database including
        counts by exchange, segment, and instrument type.

        Note: The full instrument list can be very large (100k+ instruments).
        Use the search methods for specific lookups.

        Returns:
            dict with:
            - total_count: Total number of instruments
            - by_exchange: Count per exchange (NSE, BSE, MCX)
            - by_segment: Count per segment (CASH, FNO, COMMODITY)
            - by_type: Count per instrument type (EQ, CE, PE, FUT)
            - sample_instruments: First 10 instruments as examples
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        summary = {
            "total_count": len(df),
            "by_exchange": df["exchange"].value_counts().to_dict(),
            "by_segment": df["segment"].value_counts().to_dict(),
            "by_type": df["instrument_type"].value_counts().to_dict(),
            "sample_instruments": df.head(10).to_dict(orient="records"),
        }

        return summary

    @mcp.tool()
    def search_instruments(
        query: str,
        exchange: str = None,
        segment: str = None,
        instrument_type: str = None,
        limit: int = 20,
    ) -> list:
        """Search instruments by trading symbol pattern.

        Args:
            query: Search query to match against trading_symbol (case-insensitive)
            exchange: Optional filter by exchange - NSE, BSE, or MCX
            segment: Optional filter by segment - CASH, FNO, or COMMODITY
            instrument_type: Optional filter by type - EQ, CE, PE, FUT
            limit: Maximum results to return (default: 20, max: 100)

        Returns:
            list of matching instruments with their details
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        # Filter by query (case-insensitive match on trading_symbol)
        mask = df["trading_symbol"].str.contains(query.upper(), case=False, na=False)
        filtered = df[mask]

        # Apply additional filters
        if exchange:
            filtered = filtered[filtered["exchange"] == exchange.upper()]
        if segment:
            filtered = filtered[filtered["segment"] == segment.upper()]
        if instrument_type:
            filtered = filtered[filtered["instrument_type"] == instrument_type.upper()]

        # Limit results
        limit = min(limit, 100)
        return filtered.head(limit).to_dict(orient="records")
