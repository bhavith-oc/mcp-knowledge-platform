"""ASGI middleware, written against the raw ASGI interface.

An ASGI application is a callable `(scope, receive, send)`. Middleware is just
an application that wraps another one, which is why no framework is needed to
add cross-cutting behaviour here.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from knowledge_platform.infrastructure.logging import bind_request_context, get_logger

_log = get_logger(__name__)

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

_REQUEST_ID_HEADER = b"x-request-id"


class RequestContextMiddleware:
    """Assigns a request id, binds it to the logging context, echoes it back.

    An inbound `x-request-id` is trusted for correlation only. It is never used
    for authorization or as a database key, so a client cannot cause harm by
    choosing its value. Length is capped so a caller cannot inflate every log
    line with a megabyte-long identifier.
    """

    MAX_INBOUND_ID_LENGTH = 128

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = self._resolve_request_id(scope)
        bind_request_context(request_id=request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((_REQUEST_ID_HEADER, request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self._app(scope, receive, send_wrapper)
        finally:
            _log.info(
                "http_request",
                method=scope.get("method"),
                path=scope.get("path"),
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

    def _resolve_request_id(self, scope: Scope) -> str:
        headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
        for name, value in headers:
            if name == _REQUEST_ID_HEADER and 0 < len(value) <= self.MAX_INBOUND_ID_LENGTH:
                return value.decode("ascii", errors="replace")
        return str(uuid.uuid4())
