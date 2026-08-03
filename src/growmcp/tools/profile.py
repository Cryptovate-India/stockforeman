"""User profile and mutual fund tools for Groww MCP server."""

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_profile_tools(mcp: FastMCP) -> None:
    """Register user profile and MF tools with the MCP server."""

    @mcp.tool()
    def get_user_profile() -> dict:
        """Get the current user's profile information.

        Returns:
            dict with user profile details including name, email,
            and account information
        """
        groww = get_groww_client()
        return groww.get_user_profile()

    @mcp.tool()
    def get_mf_details(query: str, limit: int = 20) -> dict:
        """Fetch mutual fund details.

        Searches the instrument database for mutual fund instruments
        matching the query.

        Args:
            query: Search query for mutual fund name or symbol
            limit: Maximum results to return (default: 20, max: 100)

        Returns:
            dict with mutual fund details
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        # Look for MF-related instruments
        mask = (
            df["instrument_type"].str.contains("MF", case=False, na=False)
            | df["trading_symbol"].str.contains("MF", case=False, na=False)
            | df["groww_symbol"].str.contains("MF", case=False, na=False)
        )
        mfs = df[mask]

        # Apply query filter
        if query:
            mfs = mfs[
                mfs["trading_symbol"].str.contains(query.upper(), case=False, na=False)
                | mfs["groww_symbol"].str.contains(query.upper(), case=False, na=False)
            ]

        limit = min(limit, 100)
        return {
            "query": query,
            "total_found": len(mfs),
            "mutual_funds": mfs.head(limit).to_dict(orient="records"),
            "note": "Mutual fund NAV and performance data requires the Groww web API. This returns instrument-level details from the database.",
        }