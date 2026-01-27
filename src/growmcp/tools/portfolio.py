"""Portfolio management tools for Groww MCP server."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_portfolio_tools(mcp: FastMCP) -> None:
    """Register portfolio management tools with the MCP server."""

    @mcp.tool()
    def get_holdings() -> dict:
        """Get all holdings in your DEMAT account.

        Holdings represent long-term equity delivery stocks stored in the user's
        DEMAT account. Assets remain indefinitely unless sold, delisted, or
        modified by exchanges.

        Returns:
            dict containing list of holdings with fields:
            - isin: International Securities Identification number
            - trading_symbol: Stock symbol
            - quantity: Net quantity held
            - average_price: Average cost in rupees
            - pledge_quantity, demat_locked_quantity, etc.
        """
        groww = get_groww_client()
        return groww.get_holdings_for_user()

    @mcp.tool()
    def get_positions(segment: Optional[str] = None) -> dict:
        """Get all positions across segments.

        Positions represent current day's trading positions including intraday
        and carry-forward positions.

        Args:
            segment: Optional filter by segment - CASH, FNO, or COMMODITY.
                    If not provided, returns positions across all segments.

        Returns:
            dict containing list of positions with fields:
            - trading_symbol, segment, exchange, symbol_isin, product
            - credit_quantity, credit_price, debit_quantity, debit_price
            - quantity, net_price, realised_pnl
            - carry_forward quantities and prices
        """
        groww = get_groww_client()

        if segment:
            segment_map = {
                "CASH": groww.SEGMENT_CASH,
                "FNO": groww.SEGMENT_FNO,
                "COMMODITY": groww.SEGMENT_COMMODITY,
            }
            return groww.get_positions_for_user(
                segment=segment_map.get(segment.upper(), segment)
            )

        return groww.get_positions_for_user()

    @mcp.tool()
    def get_position_by_symbol(trading_symbol: str, segment: str) -> dict:
        """Get position details for a specific trading symbol.

        Args:
            trading_symbol: The trading symbol (e.g., "RELIANCE", "NIFTY24JAN23000CE")
            segment: Market segment - CASH, FNO, or COMMODITY

        Returns:
            dict containing position details for the specified symbol:
            - trading_symbol, segment, exchange, symbol_isin, product
            - credit_quantity, credit_price, debit_quantity, debit_price
            - quantity, net_price, realised_pnl
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_position_for_trading_symbol(
            trading_symbol=trading_symbol,
            segment=segment_map.get(segment.upper(), segment),
        )
