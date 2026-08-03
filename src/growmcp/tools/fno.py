"""F&O (Futures and Options) tools for Groww MCP server.

Provides filtered F&O data, contract search, and expiry date lookups.
"""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_fno_tools(mcp: FastMCP) -> None:
    """Register F&O tools with the MCP server."""

    @mcp.tool()
    def get_fno_expiries(
        exchange: str,
        underlying_symbol: str,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> dict:
        """Get expiry dates for a given F&O symbol.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying_symbol: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
            year: Year to fetch expiries for (default: current year)
            month: Month to fetch expiries for (1-12). If not provided,
                   gets all expiries for the year.

        Returns:
            dict with list of expiry dates
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        return groww.get_expiries(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying_symbol=underlying_symbol.upper(),
            year=year,
            month=month,
        )

    @mcp.tool()
    def get_fno_contracts(
        exchange: str,
        underlying_symbol: str,
        expiry_date: str,
    ) -> dict:
        """Get F&O contracts for a given symbol and expiry date.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying_symbol: Underlying symbol (e.g., "NIFTY", "RELIANCE")
            expiry_date: Expiry date in YYYY-MM-DD format

        Returns:
            dict with list of contracts including strike prices,
            option types, and contract details
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        return groww.get_contracts(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying_symbol=underlying_symbol.upper(),
            expiry_date=expiry_date,
        )

    @mcp.tool()
    def get_filtered_fno_data(
        exchange: str,
        underlying: str,
        expiry_date: str,
        option_type: Optional[str] = None,
        min_strike: Optional[float] = None,
        max_strike: Optional[float] = None,
        min_oi: Optional[float] = None,
        sort_by: Optional[str] = None,
        limit: int = 50,
    ) -> dict:
        """Fetch filtered F&O data from the option chain.

        Retrieves the option chain for a symbol and applies filters for
        option type (CE/PE), strike price range, and open interest.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
            expiry_date: Expiry date in YYYY-MM-DD format
            option_type: Filter by option type - "CE" or "PE"
            min_strike: Minimum strike price to include
            max_strike: Maximum strike price to include
            min_oi: Minimum open interest to include
            sort_by: Sort field - "strike", "oi", "ltp", "volume"
            limit: Maximum results to return (default: 50, max: 200)

        Returns:
            dict with filtered option chain data
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        chain = groww.get_option_chain(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying=underlying.upper(),
            expiry_date=expiry_date,
        )

        # Option chain structure: {"underlying_ltp": float, "strikes": {strike: {"CE": {...}, "PE": {...}}}}
        strikes = chain.get("strikes", {})
        underlying_ltp = chain.get("underlying_ltp")

        # Flatten the strikes dict into a list of contracts
        contracts = []
        for strike_str, strike_data in strikes.items():
            strike = float(strike_str)
            for opt_type in ("CE", "PE"):
                if option_type is not None and opt_type != option_type.upper():
                    continue
                contract = strike_data.get(opt_type)
                if contract is None:
                    continue
                contract = dict(contract)
                contract["strike_price"] = strike
                contract["option_type"] = opt_type
                contracts.append(contract)

        # Apply filters
        filtered = []
        for c in contracts:
            strike = float(c.get("strike_price", 0) or 0)
            oi = float(c.get("open_interest", 0) or 0)

            if min_strike is not None and strike < min_strike:
                continue
            if max_strike is not None and strike > max_strike:
                continue
            if min_oi is not None and oi < min_oi:
                continue

            filtered.append(c)

        # Sort
        if sort_by:
            sort_key = sort_by.lower()
            if sort_key == "strike":
                filtered.sort(key=lambda x: float(x.get("strike_price", 0) or 0))
            elif sort_key == "oi":
                filtered.sort(key=lambda x: float(x.get("open_interest", 0) or 0), reverse=True)
            elif sort_key == "ltp":
                filtered.sort(key=lambda x: float(x.get("ltp", 0) or 0), reverse=True)
            elif sort_key == "volume":
                filtered.sort(key=lambda x: float(x.get("volume", 0) or 0), reverse=True)

        limit = min(limit, 200)
        filtered = filtered[:limit]

        return {
            "exchange": exchange.upper(),
            "underlying": underlying.upper(),
            "expiry": expiry_date,
            "underlying_ltp": underlying_ltp,
            "total_contracts": len(filtered),
            "option_type_filter": option_type.upper() if option_type else "ALL",
            "contracts": filtered,
        }
