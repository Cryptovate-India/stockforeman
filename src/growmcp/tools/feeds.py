"""Live feed subscription tools for Groww MCP server."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_feed, get_groww_client

# Store for active subscriptions
_active_subscriptions: dict = {}


def register_feed_tools(mcp: FastMCP) -> None:
    """Register live feed subscription tools with the MCP server."""

    @mcp.tool()
    def subscribe_ltp(instruments: list[dict]) -> dict:
        """Subscribe to live LTP (Last Traded Price) updates for instruments.

        Subscribes to real-time price updates via WebSocket. After subscribing,
        use get_live_ltp() to retrieve the latest prices.

        Maximum 1000 concurrent subscriptions allowed.

        Args:
            instruments: List of instruments to subscribe to. Each instrument
                        should be a dict with:
                        - exchange: NSE, BSE, or MCX
                        - segment: CASH, FNO, or COMMODITY
                        - exchange_token: Unique exchange token (e.g., "2885")

        Returns:
            dict with subscription status and count of subscribed instruments

        Example:
            subscribe_ltp([
                {"exchange": "NSE", "segment": "CASH", "exchange_token": "2885"},
                {"exchange": "NSE", "segment": "FNO", "exchange_token": "35241"}
            ])
        """
        global _active_subscriptions

        feed = get_groww_feed()

        # Store the subscription info
        for inst in instruments:
            key = f"{inst['exchange']}_{inst['segment']}_{inst['exchange_token']}"
            _active_subscriptions[key] = inst

        feed.subscribe_ltp(instruments)

        return {
            "status": "subscribed",
            "instruments_count": len(instruments),
            "total_active_subscriptions": len(_active_subscriptions),
        }

    @mcp.tool()
    def get_live_ltp() -> dict:
        """Get the latest LTP data from active subscriptions.

        Returns the most recent Last Traded Price data for all instruments
        that have been subscribed via subscribe_ltp().

        Must call subscribe_ltp() first before using this method.

        Returns:
            dict with LTP data organized by exchange/segment/token:
            {
                "ltp": {
                    "NSE": {
                        "CASH": {
                            "2885": {"tsInMillis": 1746174479582.0, "ltp": 1419.1}
                        }
                    }
                }
            }
        """
        feed = get_groww_feed()
        return feed.get_ltp()

    @mcp.tool()
    def unsubscribe_ltp(instruments: list[dict]) -> dict:
        """Unsubscribe from LTP updates for specific instruments.

        Args:
            instruments: List of instruments to unsubscribe from. Each instrument
                        should be a dict with:
                        - exchange: NSE, BSE, or MCX
                        - segment: CASH, FNO, or COMMODITY
                        - exchange_token: Unique exchange token

        Returns:
            dict with unsubscription status
        """
        global _active_subscriptions

        feed = get_groww_feed()
        feed.unsubscribe_ltp(instruments)

        # Remove from our tracking
        for inst in instruments:
            key = f"{inst['exchange']}_{inst['segment']}_{inst['exchange_token']}"
            _active_subscriptions.pop(key, None)

        return {
            "status": "unsubscribed",
            "instruments_count": len(instruments),
            "remaining_subscriptions": len(_active_subscriptions),
        }

    @mcp.tool()
    def get_active_subscriptions() -> dict:
        """Get list of all active LTP subscriptions.

        Returns:
            dict with list of currently subscribed instruments
        """
        return {
            "count": len(_active_subscriptions),
            "instruments": list(_active_subscriptions.values()),
        }

    @mcp.tool()
    def subscribe_market_depth(instruments: list[dict]) -> dict:
        """Subscribe to market depth (order book) updates for instruments.

        Args:
            instruments: List of instruments to subscribe to. Each instrument
                        should be a dict with exchange, segment, and exchange_token.

        Returns:
            dict with subscription status
        """
        feed = get_groww_feed()
        feed.subscribe_market_depth(instruments)

        return {
            "status": "subscribed",
            "instruments_count": len(instruments),
        }

    @mcp.tool()
    def get_market_depth() -> dict:
        """Get the latest market depth data from active subscriptions.

        Returns order book data with bid/ask levels for subscribed instruments.

        Returns:
            dict with market depth data organized by exchange/segment/token
        """
        feed = get_groww_feed()
        return feed.get_market_depth()

    @mcp.tool()
    def subscribe_index_value(indices: list[dict]) -> dict:
        """Subscribe to live index value updates.

        Args:
            indices: List of indices to subscribe to. Each should be a dict
                    with exchange and exchange_token.

        Returns:
            dict with subscription status
        """
        feed = get_groww_feed()
        feed.subscribe_index_value(indices)

        return {
            "status": "subscribed",
            "indices_count": len(indices),
        }

    @mcp.tool()
    def get_index_value() -> dict:
        """Get the latest index values from active subscriptions.

        Returns:
            dict with index values for subscribed indices
        """
        feed = get_groww_feed()
        return feed.get_index_value()

    @mcp.tool()
    def subscribe_order_updates(segment: str) -> dict:
        """Subscribe to real-time order updates.

        Receive notifications when orders are placed, modified, executed,
        or cancelled.

        Args:
            segment: Market segment - "EQUITY" or "FNO"

        Returns:
            dict with subscription status
        """
        feed = get_groww_feed()

        if segment.upper() == "EQUITY":
            feed.subscribe_equity_order_updates()
        elif segment.upper() == "FNO":
            feed.subscribe_fno_order_updates()
        else:
            return {"status": "error", "message": f"Unknown segment: {segment}"}

        return {
            "status": "subscribed",
            "segment": segment.upper(),
        }

    @mcp.tool()
    def subscribe_position_updates() -> dict:
        """Subscribe to real-time F&O position updates.

        Receive notifications when positions change in the F&O segment.

        Returns:
            dict with subscription status
        """
        feed = get_groww_feed()
        feed.subscribe_fno_position_updates()

        return {
            "status": "subscribed",
            "type": "fno_position_updates",
        }
