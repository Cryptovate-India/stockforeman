"""Remote HTTP entrypoint for the Groww MCP server.

The upstream `growmcp` package runs over **stdio**, which is only usable by a
local MCP client (e.g. Claude Desktop). To expose the server as a *remote*
endpoint that Claude.ai (web) can connect to, we run the same FastMCP instance
over the **Streamable HTTP** transport and put a lightweight bearer-token guard
in front of it.

Environment variables
---------------------
MCP_TRANSPORT     : "streamable-http" (default) or "sse"
PORT              : port to listen on (default 8080)
MCP_BEARER_TOKEN  : if set, every request must present this token via one of:
                      - Authorization: Bearer <token>
                      - X-API-Key: <token>
                      - ?token=<token> query parameter
                    If unset, the endpoint is OPEN (not recommended).

Groww credentials (consumed by growmcp.auth) - set at least one pair:
GROWW_TOTP_TOKEN + GROWW_TOTP_SECRET   (recommended, no daily approval)
GROWW_API_KEY    + GROWW_API_SECRET
"""

from __future__ import annotations

import os
import urllib.parse

import uvicorn

from mcp.server.transport_security import TransportSecuritySettings

# Import the already-configured FastMCP instance (all tools registered).
from growmcp.server import mcp



class BearerAuthMiddleware:
    """Pure-ASGI middleware enforcing a shared bearer token.

    Implemented as pure ASGI (not Starlette BaseHTTPMiddleware) so it does not
    buffer streaming / SSE responses used by the MCP transport.
    """

    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        # Pass through non-HTTP scopes (notably "lifespan") untouched.
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        # Unauthenticated health probe for Azure Container Apps.
        if path == "/health":
            await self._plain(send, 200, b"ok")
            return

        if self._authorized(scope):
            await self.app(scope, receive, send)
            return

        await self._plain(send, 401, b"unauthorized")

    def _authorized(self, scope) -> bool:
        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}

        auth = headers.get(b"authorization", b"").decode(errors="ignore")
        if auth == f"Bearer {self.token}":
            return True

        api_key = headers.get(b"x-api-key", b"").decode(errors="ignore")
        if api_key and api_key == self.token:
            return True

        qs = scope.get("query_string", b"").decode(errors="ignore")
        if qs:
            params = urllib.parse.parse_qs(qs)
            if self.token in params.get("token", []):
                return True

        return False

    @staticmethod
    async def _plain(send, status: int, body: bytes):
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def build_app():
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http").lower()

    # Bind FastMCP's internal server to all interfaces.
    mcp.settings.host = "0.0.0.0"
    mcp.settings.port = int(os.environ.get("PORT", "8080"))

    # FastMCP enables DNS-rebinding protection by default, which rejects any
    # Host header that isn't localhost with "421 Invalid Host header". Behind a
    # cloud ingress (e.g. Azure Container Apps) the Host is the public FQDN, so
    # we relax this. Access is still gated by the bearer token above.
    #   MCP_ALLOWED_HOSTS="*"                 -> disable the host check (default)
    #   MCP_ALLOWED_HOSTS="host1,host2"       -> allow only these hosts/origins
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
        app = mcp.sse_app()
    else:
        app = mcp.streamable_http_app()

    token = os.environ.get("MCP_BEARER_TOKEN")
    if token:
        app = BearerAuthMiddleware(app, token)
    else:
        print(
            "WARNING: MCP_BEARER_TOKEN is not set - the endpoint is OPEN to the "
            "public internet. Set MCP_BEARER_TOKEN before exposing it.",
            flush=True,
        )

    return app


def main():
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run(build_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
