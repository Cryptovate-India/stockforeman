"""Authentication helpers for Groww API."""

import os
from typing import Optional

import pyotp
from growwapi import GrowwAPI, GrowwFeed

_groww_client: Optional[GrowwAPI] = None
_groww_feed: Optional[GrowwFeed] = None


class AuthenticationError(Exception):
    """Raised when authentication fails."""

    pass


def get_groww_client() -> GrowwAPI:
    """Get or create the Groww API client singleton.

    Supports two authentication methods:
    1. API Key + Secret (requires daily approval)
       - GROWW_API_KEY: Your API key
       - GROWW_API_SECRET: Your API secret

    2. TOTP Flow (no expiry)
       - GROWW_TOTP_TOKEN: Your TOTP token
       - GROWW_TOTP_SECRET: Your TOTP secret

    Returns:
        GrowwAPI: Authenticated Groww API client

    Raises:
        AuthenticationError: If required environment variables are missing
    """
    global _groww_client

    if _groww_client is not None:
        return _groww_client

    # Try TOTP flow first (preferred - no daily approval needed)
    totp_token = os.environ.get("GROWW_TOTP_TOKEN")
    totp_secret = os.environ.get("GROWW_TOTP_SECRET")

    if totp_token and totp_secret:
        totp_gen = pyotp.TOTP(totp_secret)
        totp = totp_gen.now()
        access_token = GrowwAPI.get_access_token(api_key=totp_token, totp=totp)
        _groww_client = GrowwAPI(access_token)
        return _groww_client

    # Fall back to API Key + Secret flow
    api_key = os.environ.get("GROWW_API_KEY")
    api_secret = os.environ.get("GROWW_API_SECRET")

    if api_key and api_secret:
        access_token = GrowwAPI.get_access_token(api_key=api_key, secret=api_secret)
        _groww_client = GrowwAPI(access_token)
        return _groww_client

    raise AuthenticationError(
        "Missing Groww API credentials. Set either:\n"
        "  - GROWW_TOTP_TOKEN and GROWW_TOTP_SECRET (recommended), or\n"
        "  - GROWW_API_KEY and GROWW_API_SECRET"
    )


def get_groww_feed() -> GrowwFeed:
    """Get or create the Groww Feed client singleton for live data.

    Returns:
        GrowwFeed: Groww feed client for WebSocket subscriptions

    Raises:
        AuthenticationError: If authentication fails
    """
    global _groww_feed

    if _groww_feed is not None:
        return _groww_feed

    client = get_groww_client()
    _groww_feed = GrowwFeed(client)
    return _groww_feed


def reset_clients() -> None:
    """Reset the client singletons. Useful for testing or re-authentication."""
    global _groww_client, _groww_feed
    _groww_client = None
    _groww_feed = None
