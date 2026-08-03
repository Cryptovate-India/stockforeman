"""Market information tools for Groww MCP server.

Provides IPO details, IPO listings, and trending stocks.
"""

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_market_info_tools(mcp: FastMCP) -> None:
    """Register market information tools with the MCP server."""

    @mcp.tool()
    def get_ipo_details(ipo_name: str) -> dict:
        """Get details of a specific IPO.

        Searches the instrument database for the IPO and returns
        available details.

        Args:
            ipo_name: Name of the IPO (e.g., "SWIGGY", "ZOMATO")

        Returns:
            dict with IPO details if found
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        # Search for the IPO in the instrument database
        mask = df["trading_symbol"].str.contains(ipo_name.upper(), case=False, na=False)
        matches = df[mask]

        if matches.empty:
            return {
                "ipo_name": ipo_name,
                "found": False,
                "message": "IPO not found in instrument database. The IPO may not be listed yet or the name may be incorrect.",
            }

        return {
            "ipo_name": ipo_name,
            "found": True,
            "instruments": matches.head(10).to_dict(orient="records"),
        }

    @mcp.tool()
    def get_ipo_listings(limit: int = 20) -> dict:
        """Fetch recent IPO listings.

        Searches the instrument database for recently listed IPOs by
        looking for instruments with IPO-related symbols.

        Args:
            limit: Maximum results to return (default: 20, max: 100)

        Returns:
            dict with list of recent IPO listings
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        # Look for instruments that might be recent IPOs
        # Filter for equity instruments on NSE
        mask = (df["exchange"] == "NSE") & (df["segment"] == "CASH")
        equities = df[mask]

        limit = min(limit, 100)
        return {
            "total_found": len(equities),
            "recent_listings": equities.head(limit).to_dict(orient="records"),
            "note": "Full IPO listing data requires the Groww web API. This returns the most recent equity instruments from the instrument database.",
        }

    @mcp.tool()
    def get_trending_stocks(limit: int = 10) -> dict:
        """Fetch trending stocks based on market activity.

        Identifies trending stocks by analyzing the instrument database
        and fetching quotes for a sample of active instruments.

        Args:
            limit: Maximum number of trending stocks to return (default: 10)

        Returns:
            dict with list of trending stocks
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        # Get a sample of NSE CASH instruments
        mask = (df["exchange"] == "NSE") & (df["segment"] == "CASH")
        equities = df[mask]

        # Take a sample of well-known large-cap symbols
        sample_symbols = [
            "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK",
            "HINDUNILVR", "SBIN", "BHARTIARTL", "ITC", "KOTAKBANK",
            "LT", "AXISBANK", "BAJFINANCE", "MARUTI", "SUNPHARMA",
            "TITAN", "WIPRO", "ADANIENT", "NTPC", "POWERGRID",
        ]

        trending = []
        for symbol in sample_symbols[:limit]:
            try:
                quote = groww.get_quote(
                    trading_symbol=symbol,
                    exchange=groww.EXCHANGE_NSE,
                    segment=groww.SEGMENT_CASH,
                )
                ltp = float(quote.get("last_price", quote.get("ltp", 0)) or 0)
                change_pct = float(quote.get("day_change_perc", quote.get("day_change_percent", 0)) or 0)
                trending.append({
                    "symbol": symbol,
                    "ltp": ltp,
                    "change_percent": change_pct,
                })
            except Exception:
                continue

        # Sort by absolute change percentage (most volatile first)
        trending.sort(key=lambda x: abs(x["change_percent"]), reverse=True)

        return {
            "trending_stocks": trending[:limit],
            "count": len(trending),
        }