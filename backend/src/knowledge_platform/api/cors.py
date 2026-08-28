"""Cross-origin access control for the browser client.

The web app and the API are served from different origins in development
(:3000 and :8000), so the browser refuses to expose any response unless the
server opts in. This middleware is that opt-in, and it is deliberately strict:

- Allowed origins are an explicit list, never a wildcard and never a reflection
  of whatever `Origin` the caller sent. Reflecting the origin while also
  allowing credentials would let any website read authenticated responses.
- `Access-Control-Allow-Credentials` is set so cookie- or header-based auth
  works from Phase 12 onward, which is precisely why the origin list must stay
  exact.
- `Vary: Origin` prevents a cache from serving one origin's allow header to a
  different origin.
"""

from __future__ import annotations

from typing import Any

from knowledge_platform.api.middleware import ASGIApp, Receive, Scope, Send

# Headers a Connect client sends. Anything absent here is rejected by the
# browser during preflight rather than reaching a handler.
_ALLOWED_HEADERS = (
    "content-type,connect-protocol-version,connect-timeout-ms,"
    "authorization,x-request-id,x-user-agent"
)

# Headers a Connect client must be able to read off the response.
_EXPOSED_HEADERS = "content-type,connect-content-encoding,x-request-id"

_PREFLIGHT_MAX_AGE = "600"


class CorsMiddleware:
    def __init__(self, app: ASGIApp, *, allowed_origins: tuple[str, ...]) -> None:
        self._app = app
        self._allowed = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
        origin = next((v.decode() for k, v in headers if k == b"origin"), None)
        allowed = origin is not None and origin in self._allowed

        if scope["method"] == "OPTIONS" and origin is not None:
            await self._respond_preflight(send, origin if allowed else None)
            return

        async def send_wrapper(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start" and allowed and origin:
                response_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                response_headers.extend(
                    [
                        (b"access-control-allow-origin", origin.encode()),
                        (b"access-control-allow-credentials", b"true"),
                        (b"access-control-expose-headers", _EXPOSED_HEADERS.encode()),
                        (b"vary", b"Origin"),
                    ]
                )
                message = {**message, "headers": response_headers}
            await send(message)

        await self._app(scope, receive, send_wrapper)

    async def _respond_preflight(self, send: Send, origin: str | None) -> None:
        headers: list[tuple[bytes, bytes]] = [
            (b"content-length", b"0"),
            (b"vary", b"Origin"),
        ]
        if origin is not None:
            headers.extend(
                [
                    (b"access-control-allow-origin", origin.encode()),
                    (b"access-control-allow-credentials", b"true"),
                    (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                    (b"access-control-allow-headers", _ALLOWED_HEADERS.encode()),
                    (b"access-control-max-age", _PREFLIGHT_MAX_AGE.encode()),
                ]
            )

        # A disallowed origin still gets 204, just without the allow headers.
        # The browser enforces the block; the server does not need to error.
        await send({"type": "http.response.start", "status": 204, "headers": headers})
        await send({"type": "http.response.body", "body": b""})
