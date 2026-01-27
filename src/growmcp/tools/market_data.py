"""Market data tools for Groww MCP server."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_market_data_tools(mcp: FastMCP) -> None:
    """Register market data tools with the MCP server."""

    @mcp.tool()
    def get_quote(trading_symbol: str, exchange: str, segment: str) -> dict:
        """Get a real-time quote for an individual instrument.

        Args:
            trading_symbol: Trading symbol as defined by exchange (e.g., "RELIANCE")
            exchange: Stock exchange - NSE, BSE, or MCX
            segment: Market segment - CASH or FNO

        Returns:
            dict with comprehensive quote data including:
            - Current and historical prices (open, high, low, close)
            - Bid/ask prices and quantities
            - Day change metrics
            - Circuit limits
            - Open interest and volume
            - Greeks (delta, gamma, theta, vega, rho) for derivatives
            - 52-week highs/lows
        """
        groww = get_groww_client()

        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_quote(
            trading_symbol=trading_symbol,
            exchange=exchange_map.get(exchange.upper(), exchange),
            segment=segment_map.get(segment.upper(), segment),
        )

    @mcp.tool()
    def get_ltp(segment: str, exchange_trading_symbols: list[str]) -> dict:
        """Get last traded price for multiple instruments.

        Args:
            segment: Market segment - CASH or FNO
            exchange_trading_symbols: List of symbols in format "EXCHANGE_SYMBOL"
                                     (e.g., ["NSE_RELIANCE", "NSE_TCS"])
                                     Maximum 50 symbols per call.

        Returns:
            dict mapping exchange_trading_symbols to their LTP values
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_ltp(
            segment=segment_map.get(segment.upper(), segment),
            exchange_trading_symbols=tuple(exchange_trading_symbols),
        )

    @mcp.tool()
    def get_ohlc(segment: str, exchange_trading_symbols: list[str]) -> dict:
        """Get OHLC (Open, High, Low, Close) for multiple instruments.

        Returns real-time snapshot OHLC data, not historical.

        Args:
            segment: Market segment - CASH for stocks/indices, FNO for derivatives
            exchange_trading_symbols: List of symbols in format "EXCHANGE_SYMBOL"
                                     (e.g., ["NSE_RELIANCE", "NSE_TCS"])
                                     Maximum 50 symbols per call.

        Returns:
            dict mapping exchange_trading_symbols to their OHLC values
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_ohlc(
            segment=segment_map.get(segment.upper(), segment),
            exchange_trading_symbols=tuple(exchange_trading_symbols),
        )

    @mcp.tool()
    def get_historical_candles(
        trading_symbol: str,
        exchange: str,
        segment: str,
        start_time: str,
        end_time: str,
        interval_in_minutes: Optional[int] = None,
    ) -> dict:
        """Get historical candle data for an instrument.

        Time interval constraints:
        - 1 min: max 7 days, last 3 months available
        - 5 min: max 15 days, last 3 months available
        - 10 min: max 30 days, last 3 months available
        - 1 hour (60): max 150 days, last 3 months available
        - 4 hours (240): max 365 days, last 3 months available
        - 1 day (1440): max 1080 days (~3 years), full history
        - 1 week (10080): no limit, full history

        Args:
            trading_symbol: Trading symbol as defined by exchange
            exchange: Stock exchange - NSE, BSE, or MCX
            segment: Market segment - CASH or FNO
            start_time: Start time in "YYYY-MM-DD HH:mm:ss" format or epoch milliseconds
            end_time: End time in "YYYY-MM-DD HH:mm:ss" format or epoch milliseconds
            interval_in_minutes: Candle interval (1, 5, 10, 60, 240, 1440, 10080)

        Returns:
            dict with candle data arrays: [timestamp, open, high, low, close, volume]
        """
        groww = get_groww_client()

        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        kwargs = {
            "trading_symbol": trading_symbol,
            "exchange": exchange_map.get(exchange.upper(), exchange),
            "segment": segment_map.get(segment.upper(), segment),
            "start_time": start_time,
            "end_time": end_time,
        }

        if interval_in_minutes is not None:
            kwargs["interval_in_minutes"] = interval_in_minutes

        return groww.get_historical_candle_data(**kwargs)
