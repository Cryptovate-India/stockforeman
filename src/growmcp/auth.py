"""Authentication helpers for Groww API.

Includes automatic token refresh:

* Groww access tokens are **not** permanent - they expire server-side.
* ``get_groww_client()`` caches a ``GrowwAPI`` instance with the freshly
  fetched token and transparently rebuilds it once the cached token is older
  than ``TOKEN_REFRESH_INTERVAL``.
* Every public method on the cached client is wrapped so that a 401
  (``GrowwAPIAuthenticationException``) triggers a one-time re-authentication
  and retry. This self-heals the deployment if Groww revokes/expires a token
  early (e.g. mid-day, or after a reconnect), which previously left every tool
  call failing with an auth error until the container was restarted.
"""

import functools
import os
import threading
import time
from typing import Callable, Optional

import pyotp
from growwapi import GrowwAPI, GrowwFeed
from growwapi.groww.exceptions import (
    GrowwAPIAuthenticationException,
    GrowwAPIException,
)

_groww_client: Optional[GrowwAPI] = None
_groww_feed: Optional[GrowwFeed] = None
_client_created_at: Optional[float] = None
_last_refresh_at: float = 0.0
_lock = threading.Lock()

# Groww access tokens are short-lived. Proactive rebuild interval before a
# cached token goes stale. Set to 600 hours (25 days) to effectively disable
# proactive refresh; the 401-retry path (see `refresh_client`) is the primary
# mechanism that self-heals on expiry/revocation.
TOKEN_REFRESH_INTERVAL: float = 6 * 60 * 60 * 100  # 600 hours (25 days)

# Minimum gap between automatic re-authentications. Rate-limits the 401 retry
# path so a permanently bad credential can't spin on token requests.
MIN_REAUTH_INTERVAL: float = 30.0


class AuthenticationError(Exception):
    """Raised when authentication fails."""

    pass


def _fetch_access_token() -> str:
    """Obtain a fresh Groww access token.

    Prefers the TOTP flow (no daily approval needed); falls back to the
    API-key + secret flow.
    """
    totp_token = os.environ.get("GROWW_TOTP_TOKEN")
    totp_secret = os.environ.get("GROWW_TOTP_SECRET")

    if totp_token and totp_secret:
        totp = pyotp.TOTP(totp_secret).now()
        return GrowwAPI.get_access_token(api_key=totp_token, totp=totp)

    api_key = os.environ.get("GROWW_API_KEY")
    api_secret = os.environ.get("GROWW_API_SECRET")

    if api_key and api_secret:
        return GrowwAPI.get_access_token(api_key=api_key, secret=api_secret)

    raise AuthenticationError(
        "Missing Groww API credentials. Set either:\n"
        "  - GROWW_TOTP_TOKEN and GROWW_TOTP_SECRET (recommended), or\n"
        "  - GROWW_API_KEY and GROWW_API_SECRET"
    )


def _is_auth_error(exc: Exception) -> bool:
    """Return True when a Groww error indicates an expired/invalid token.

    ``growwapi`` raises ``GrowwAPIAuthenticationException`` ("401") on an HTTP
    401, but it also raises a plain ``GrowwAPIException`` when Groww responds
    with ``status: FAILURE`` plus a business-logic error. Match on HTTP-style
    codes (401) *and* common auth-style codes sent in the response payload.
    """
    if isinstance(exc, GrowwAPIAuthenticationException):
        return True
    if isinstance(exc, GrowwAPIException):
        code = str(getattr(exc, "code", "") or "").upper()
        if code in {"401", "AUTH", "AUTH_", "UNAUTHORIZED", "UNAUTHORISED",
                    "TOKEN_EXPIRED", "INVALID_TOKEN", "ACCESS_TOKEN_EXPIRED",
                    "SESSION_EXPIRED"}:
            return True
        if any(tok in code for tok in ("TOKEN", "AUTH", "SESSION")):
            return True
    return False


def _retry_on_auth_error(fn: Callable) -> Callable:
    """Wrap a client method so a Groww auth error triggers one re-auth + retry.

    The ``retrying`` re-entrancy flag guarantees at most one re-auth per call,
    even though the freshly-built client's methods are themselves wrapped (see
    ``_build_client``). If the retried call also fails with an auth error, the
    error is surfaced to the caller instead of looping.
    """
    retrying = False

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        nonlocal retrying
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            if retrying or not _is_auth_error(exc):
                raise
            retrying = True
            try:
                client = refresh_client()
                return getattr(client, fn.__name__)(*args, **kwargs)
            finally:
                retrying = False

    return wrapper


def _wrap_client_methods(client: GrowwAPI) -> GrowwAPI:
    """Attach retry-on-401 wrappers to the client's public methods."""
    for name in dir(client):
        if name.startswith("_") or name == "get_access_token":
            continue
        attr = getattr(client, name)
        if callable(attr):
            setattr(client, name, _retry_on_auth_error(attr))
    return client


def _build_client() -> GrowwAPI:
    token = _fetch_access_token()
    return _wrap_client_methods(GrowwAPI(token))


def _rebuild_locked() -> GrowwAPI:
    """Rebuild the singleton with a fresh token (caller must hold ``_lock``)."""
    global _groww_client, _groww_feed, _client_created_at, _last_refresh_at

    now = time.time()
    if now - _last_refresh_at < MIN_REAUTH_INTERVAL:
        # Rate-limited: keep the current client. The retry wrapper's
        # re-entrancy guard turns a second 401 into a hard error, so we
        # never spin on token requests.
        return _groww_client

    _groww_feed = None  # Feed holds a reference to the old client/token.
    _groww_client = _build_client()
    _client_created_at = now
    _last_refresh_at = now
    return _groww_client


def get_groww_client() -> GrowwAPI:
    """Get (or lazily create) the Groww API client singleton.

    Supports two authentication methods:
    1. API Key + Secret (requires daily approval)
       - GROWW_API_KEY: Your API key
       - GROWW_API_SECRET: Your API secret

    2. TOTP Flow (no expiry)
       - GROWW_TOTP_TOKEN: Your TOTP token
       - GROWW_TOTP_SECRET: Your TOTP secret

    The client is transparently rebuilt with a fresh token when the cached
    token is older than ``TOKEN_REFRESH_INTERVAL``. On top of that, every
    method is wrapped so an unexpected 401 re-authenticates and retries once.

    Returns:
        GrowwAPI: Authenticated Groww API client

    Raises:
        AuthenticationError: If required environment variables are missing
    """
    global _groww_client, _client_created_at

    with _lock:
        if _groww_client is None:
            _groww_client = _build_client()
            _client_created_at = time.time()
            return _groww_client

        # Proactive refresh: token too old -> rebuild (best-effort).
        if (
            _client_created_at is not None
            and time.time() - _client_created_at > TOKEN_REFRESH_INTERVAL
        ):
            try:
                return _rebuild_locked()
            except Exception:
                # Keep the old client; the 401 wrapper will retry on call.
                pass

        return _groww_client


def refresh_client() -> GrowwAPI:
    """Force-rebuild the Groww client with a fresh token (thread-safe)."""
    global _groww_client, _client_created_at

    with _lock:
        if _groww_client is None:
            _groww_client = _build_client()
            _client_created_at = time.time()
            return _groww_client
        return _rebuild_locked()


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
    global _groww_client, _groww_feed, _client_created_at, _last_refresh_at

    with _lock:
        _groww_client = None
        _groww_feed = None
        _client_created_at = None
        _last_refresh_at = 0.0