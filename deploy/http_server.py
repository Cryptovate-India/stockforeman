"""Remote HTTP entrypoint for the Groww MCP server (Claude.ai-compatible).

The upstream `growmcp` package runs over **stdio**. To expose it as a *remote*
endpoint that Claude.ai (web) can use, we run the same FastMCP instance over the
**Streamable HTTP** transport and put an OAuth 2.1 gateway in front of it.

Why OAuth?  Claude.ai custom connectors authenticate remote MCP servers using
OAuth 2.1 with Dynamic Client Registration (RFC 7591) and discovery via
RFC 9728 (protected-resource metadata) + RFC 8414 (authorization-server
metadata). A static bearer token in the URL is NOT supported by the web client:
when the server returns a plain 401, Claude tries to register with a non-existent
sign-in service and fails ("Couldn't register with ...'s sign-in service").

This module implements the minimal OAuth surface Claude needs and gates access
with a single shared secret that YOU type into a browser login page during the
one-time connect. After that Claude holds a bearer token and calls the MCP API.

Environment variables
---------------------
MCP_TRANSPORT     : "streamable-http" (default) or "sse"
PORT              : port to listen on (default 8080)
MCP_BEARER_TOKEN  : the shared secret. Doubles as (a) the browser login password
                    on the /authorize page and (b) the bearer token accepted by
                    the MCP endpoint. Also still accepted via ?token= / X-API-Key
                    for non-Claude clients (curl, MCP Inspector, Claude Desktop).
MCP_LOGIN_PASSWORD: optional separate browser login password (defaults to
                    MCP_BEARER_TOKEN).

Groww credentials (consumed by growmcp.auth) - set at least one pair:
GROWW_TOTP_TOKEN + GROWW_TOTP_SECRET   (recommended, no daily approval)
GROWW_API_KEY    + GROWW_API_SECRET
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import time
import urllib.parse

import uvicorn

from mcp.server.transport_security import TransportSecuritySettings

# Import the already-configured FastMCP instance (all tools registered).
from growmcp.server import mcp

# Admin console (in-process scheduler management + run history).
from admin.routes import AdminApp
from admin.store import Store


# ---------------------------------------------------------------------------
# Small ASGI helpers
# ---------------------------------------------------------------------------
async def _read_body(receive) -> bytes:
    body = b""
    more = True
    while more:
        msg = await receive()
        body += msg.get("body", b"")
        more = msg.get("more_body", False)
    return body


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


async def _send(send, status: int, body: bytes, content_type: str, extra=None):
    headers = [
        (b"content-type", content_type.encode()),
        (b"content-length", str(len(body)).encode()),
    ]
    for k, v in (extra or []):
        headers.append((k, v))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _json(send, status: int, obj, extra=None):
    payload = json.dumps(obj).encode()
    cors = [(b"access-control-allow-origin", b"*")]
    await _send(send, status, payload, "application/json", cors + (extra or []))


async def _redirect(send, location: str):
    await _send(send, 302, b"", "text/plain", [(b"location", location.encode())])


def _headers(scope) -> dict:
    return {k.lower(): v for k, v in (scope.get("headers") or [])}


def _base_url(scope) -> str:
    h = _headers(scope)
    host = h.get(b"host", b"").decode()
    proto = h.get(b"x-forwarded-proto", b"https").decode().split(",")[0].strip()
    return f"{proto}://{host}"


# ---------------------------------------------------------------------------
# Accept-header compatibility shim
# ---------------------------------------------------------------------------
class AcceptHeaderShim:
    """Normalize ``Accept`` so lenient clients don't get -32600.

    The MCP Streamable HTTP transport rejects requests whose ``Accept`` header
    lacks BOTH ``application/json`` and ``text/event-stream``. Browsers / minimal
    clients often send only one; we force both. Auth is enforced upstream.
    """

    REQUIRED = b"application/json, text/event-stream"

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            headers = [
                (k, v)
                for (k, v) in (scope.get("headers") or [])
                if k.lower() != b"accept"
            ]
            headers.append((b"accept", self.REQUIRED))
            scope = dict(scope)
            scope["headers"] = headers
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# OAuth 2.1 gateway (discovery + DCR + PKCE + browser-login), gated by a secret
# ---------------------------------------------------------------------------
class OAuthGateway:
    """Front the MCP app with the minimal OAuth surface Claude.ai requires.

    Endpoints served here (all unauthenticated except the MCP app itself):
      GET  /health
      GET  /.well-known/oauth-protected-resource[...]   (RFC 9728)
      GET  /.well-known/oauth-authorization-server[...]  (RFC 8414)
      GET  /.well-known/openid-configuration             (alias)
      POST /register                                     (RFC 7591 DCR)
      GET  /authorize                                    (browser login form)
      POST /authorize                                    (verify secret -> code)
      POST /token                                        (PKCE code/refresh -> token)

    Everything else is treated as the protected MCP resource and requires a
    valid bearer token (the shared secret). Missing/invalid tokens get a 401
    with a ``WWW-Authenticate`` header pointing at the protected-resource
    metadata, which is what triggers Claude's OAuth flow.
    """

    CODE_TTL = 300  # seconds

    def __init__(self, app, secret: str, login_password: str | None = None):
        self.app = app
        self.secret = secret
        self.login_password = login_password or secret
        self._codes: dict[str, dict] = {}

    # -- token validation -------------------------------------------------
    def _authorized(self, scope) -> bool:
        h = _headers(scope)
        auth = h.get(b"authorization", b"").decode(errors="ignore")
        if auth.startswith("Bearer ") and secrets.compare_digest(
            auth[len("Bearer ") :], self.secret
        ):
            return True
        api_key = h.get(b"x-api-key", b"").decode(errors="ignore")
        if api_key and secrets.compare_digest(api_key, self.secret):
            return True
        qs = scope.get("query_string", b"").decode(errors="ignore")
        if qs:
            for tok in urllib.parse.parse_qs(qs).get("token", []):
                if secrets.compare_digest(tok, self.secret):
                    return True
        return False

    # -- code store -------------------------------------------------------
    def _new_code(self, challenge, method, redirect_uri) -> str:
        code = secrets.token_urlsafe(32)
        self._codes[code] = {
            "challenge": challenge,
            "method": (method or "plain").lower(),
            "redirect_uri": redirect_uri,
            "exp": time.time() + self.CODE_TTL,
        }
        return code

    def _pop_code(self, code):
        rec = self._codes.pop(code, None)
        if not rec or rec["exp"] < time.time():
            return None
        return rec

    # -- ASGI entrypoint --------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        if path == "/health":
            await _send(send, 200, b"ok", "text/plain; charset=utf-8")
            return

        # Admin console is served OUTSIDE the OAuth gateway (no auth for now).
        if path == "/admin" or path.startswith("/admin/"):
            await self.app(scope, receive, send)
            return

        if method == "OPTIONS":
            await _send(
                send, 204, b"", "text/plain",
                [
                    (b"access-control-allow-origin", b"*"),
                    (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                    (b"access-control-allow-headers", b"authorization, content-type"),
                ],
            )
            return

        if path.startswith("/.well-known/oauth-protected-resource"):
            await self._protected_resource_metadata(scope, send)
            return

        if path.startswith("/.well-known/oauth-authorization-server") or path == (
            "/.well-known/openid-configuration"
        ):
            await self._authorization_server_metadata(scope, send)
            return

        if path == "/register" and method == "POST":
            await self._register(receive, send)
            return

        if path == "/authorize":
            await self._authorize(scope, receive, send, method)
            return

        if path == "/token" and method == "POST":
            await self._token(receive, send)
            return

        # Everything else = the protected MCP resource.
        if self._authorized(scope):
            await self.app(scope, receive, send)
            return

        base = _base_url(scope)
        www = (
            f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'
        )
        await _json(
            send,
            401,
            {"error": "invalid_token", "error_description": "authentication required"},
            [(b"www-authenticate", www.encode())],
        )

    # -- metadata ---------------------------------------------------------
    async def _protected_resource_metadata(self, scope, send):
        base = _base_url(scope)
        await _json(
            send,
            200,
            {
                "resource": f"{base}/mcp",
                "authorization_servers": [base],
                "bearer_methods_supported": ["header"],
            },
        )

    async def _authorization_server_metadata(self, scope, send):
        base = _base_url(scope)
        await _json(
            send,
            200,
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
                "registration_endpoint": f"{base}/register",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256", "plain"],
                "token_endpoint_auth_methods_supported": ["none"],
            },
        )

    # -- dynamic client registration -------------------------------------
    async def _register(self, receive, send):
        raw = await _read_body(receive)
        try:
            req = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            req = {}
        client_id = "mcp-" + secrets.token_hex(12)
        await _json(
            send,
            201,
            {
                "client_id": client_id,
                "client_id_issued_at": int(time.time()),
                "redirect_uris": req.get("redirect_uris", []),
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "client_name": req.get("client_name", "MCP Client"),
            },
        )

    # -- authorization (browser login) -----------------------------------
    async def _authorize(self, scope, receive, send, method):
        if method == "GET":
            q = urllib.parse.parse_qs(scope.get("query_string", b"").decode())
            fields = {
                "client_id": q.get("client_id", [""])[0],
                "redirect_uri": q.get("redirect_uri", [""])[0],
                "state": q.get("state", [""])[0],
                "code_challenge": q.get("code_challenge", [""])[0],
                "code_challenge_method": q.get("code_challenge_method", ["plain"])[0],
                "scope": q.get("scope", [""])[0],
            }
            await _send(send, 200, self._form(fields, error="").encode(), "text/html; charset=utf-8")
            return

        # POST -> verify secret
        raw = await _read_body(receive)
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
        redirect_uri = form.get("redirect_uri", "")
        if not secrets.compare_digest(form.get("secret", ""), self.login_password):
            await _send(
                send, 401, self._form(form, error="Incorrect secret.").encode(),
                "text/html; charset=utf-8",
            )
            return
        code = self._new_code(
            form.get("code_challenge", ""),
            form.get("code_challenge_method", "plain"),
            redirect_uri,
        )
        sep = "&" if "?" in redirect_uri else "?"
        loc = f"{redirect_uri}{sep}code={urllib.parse.quote(code)}"
        if form.get("state"):
            loc += f"&state={urllib.parse.quote(form['state'])}"
        await _redirect(send, loc)

    def _form(self, f, error: str) -> str:
        def esc(x):
            return html.escape(x or "")

        err = f'<p style="color:#c00">{esc(error)}</p>' if error else ""
        hidden = "".join(
            f'<input type="hidden" name="{k}" value="{esc(f.get(k, ""))}">'
            for k in (
                "client_id",
                "redirect_uri",
                "state",
                "code_challenge",
                "code_challenge_method",
                "scope",
            )
        )
        return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connect Groww MCP</title></head>
<body style="font-family:system-ui;max-width:420px;margin:60px auto;padding:0 16px">
<h2>Connect to Groww MCP</h2>
<p>Enter the shared secret to authorize this connection.</p>
{err}
<form method="post" action="/authorize">
{hidden}
<input type="password" name="secret" placeholder="Shared secret" autofocus
 style="width:100%;padding:10px;font-size:16px;box-sizing:border-box">
<button type="submit"
 style="margin-top:12px;width:100%;padding:10px;font-size:16px">Authorize</button>
</form>
</body></html>"""

    # -- token ------------------------------------------------------------
    async def _token(self, receive, send):
        raw = await _read_body(receive)
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
        grant = form.get("grant_type", "")

        if grant == "refresh_token":
            if not secrets.compare_digest(form.get("refresh_token", ""), self.secret):
                await _json(send, 400, {"error": "invalid_grant"})
                return
            await self._issue(send)
            return

        if grant != "authorization_code":
            await _json(send, 400, {"error": "unsupported_grant_type"})
            return

        rec = self._pop_code(form.get("code", ""))
        if not rec:
            await _json(send, 400, {"error": "invalid_grant", "error_description": "bad code"})
            return

        # PKCE verification
        verifier = form.get("code_verifier", "")
        challenge = rec["challenge"]
        if challenge:
            if rec["method"] == "s256":
                calc = _b64url(hashlib.sha256(verifier.encode()).digest())
            else:
                calc = verifier
            if not secrets.compare_digest(calc, challenge):
                await _json(send, 400, {"error": "invalid_grant", "error_description": "pkce"})
                return

        await self._issue(send)

    async def _issue(self, send):
        # The issued access token IS the shared secret, so the MCP endpoint's
        # token check remains stateless and survives restarts. Access is gated
        # by the browser-login secret at /authorize.
        await _json(
            send,
            200,
            {
                "access_token": self.secret,
                "token_type": "Bearer",
                "expires_in": 7776000,  # 90 days
                "refresh_token": self.secret,
                "scope": "mcp",
            },
        )


# ---------------------------------------------------------------------------
# App assembly
# ---------------------------------------------------------------------------
def build_app(store: Store | None = None, scheduler=None, holder=None):
    """Build the ASGI app.

    ``holder`` is an optional mutable object with ``store``/``scheduler`` attrs
    that the background thread updates after initialization. When provided, the
    admin router reads from the holder on each request so it always sees the
    latest references.
    """
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http").lower()

    mcp.settings.host = "0.0.0.0"
    mcp.settings.port = int(os.environ.get("PORT", "8080"))

    # Relax FastMCP's DNS-rebinding host check (we sit behind a cloud ingress
    # whose Host is the public FQDN). Access is gated by OAuth above.
    allowed_hosts_env = os.environ.get("MCP_ALLOWED_HOSTS", "*").strip()
    allowed = [h.strip() for h in allowed_hosts_env.split(",") if h.strip()]
    if not allowed or "*" in allowed:
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        )
    else:
        origins = [h if "://" in h else f"https://{h}" for h in allowed]
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed,
            allowed_origins=origins,
        )

    if transport == "sse":
        mcp_app = mcp.sse_app()
    else:
        mcp_app = mcp.streamable_http_app()

    # Normalize Accept header for lenient clients, then front with OAuth.
    mcp_app = AcceptHeaderShim(mcp_app)

    # Admin console (served OUTSIDE the OAuth gateway; no auth for now).
    # Always register the admin router so /admin works even while the
    # store/scheduler are still initializing in the background thread.
    # Use a mutable holder so the background thread can update the store
    # and scheduler references after initialization completes.
    if holder is None:
        holder = type("Holder", (), {})()
        holder.store = store
        holder.scheduler = scheduler
    ref_store = holder.store if holder.store is not None else store
    ref_scheduler = holder.scheduler if holder.scheduler is not None else scheduler
    holder.store = ref_store
    holder.scheduler = ref_scheduler

    async def _router(scope, receive, send):
        path = scope.get("path", "")
        if path == "/admin" or path.startswith("/admin/"):
            admin_app = AdminApp(holder.store, holder.scheduler)
            await admin_app(scope, receive, send)
            return
        await mcp_app(scope, receive, send)

    app = _router

    secret = os.environ.get("MCP_BEARER_TOKEN")
    if not secret:
        print(
            "WARNING: MCP_BEARER_TOKEN is not set - the endpoint is OPEN to the "
            "public internet. Set MCP_BEARER_TOKEN before exposing it.",
            flush=True,
        )
        return app

    login_password = os.environ.get("MCP_LOGIN_PASSWORD")
    return OAuthGateway(app, secret, login_password)


def main():
    port = int(os.environ.get("PORT", "8080"))

    # Admin store (SQLite) + in-process scheduler. The scheduler fires the
    # Claude routine on a schedule and records every run in the store. Settings
    # are editable at runtime from the admin console (no redeploy needed).
    #
    # The store lives on an Azure Files (SMB) share, which can hold stale
    # SQLite locks for a while after a container stops. NEVER let a store
    # failure block the MCP server - the trading tools must stay available.
    # Start the store/scheduler in a background thread so the MCP server
    # comes up immediately even if the SQLite lock is still held.
    #
    # The holder is shared between the background thread (which writes the
    # initialized store/scheduler) and the ASGI app (which reads them on each
    # /admin request), so the admin console comes alive once initialization
    # succeeds without blocking MCP startup.
    holder = type("Holder", (), {})()
    holder.store = None
    holder.scheduler = None

    def _start_admin():
        try:
            holder.store = Store()
            from routine_scheduler import RoutineScheduler

            holder.scheduler = RoutineScheduler(holder.store)
            holder.scheduler.start()
            print("INFO: admin store + routine scheduler started.", flush=True)
        except Exception as exc:  # pragma: no cover - never block the MCP server
            print(f"WARNING: admin store/scheduler failed to start: {exc}", flush=True)

    import threading

    threading.Thread(target=_start_admin, daemon=True).start()

    uvicorn.run(
        build_app(holder=holder),
        host="0.0.0.0",
        port=port,
    )



if __name__ == "__main__":
    main()
