from __future__ import annotations

from typing import Any

import pytest

from knowledge_platform.api.cors import CorsMiddleware

ALLOWED = ("http://localhost:3000",)


async def _call(
    method: str, origin: str | None, *, allowed: tuple[str, ...] = ALLOWED
) -> tuple[int, dict[bytes, bytes]]:
    """Drives the middleware over a trivial inner app and returns the response."""
    inner_called = False

    async def inner(_scope: Any, _receive: Any, send: Any) -> None:
        nonlocal inner_called
        inner_called = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    headers = [(b"origin", origin.encode())] if origin else []
    scope = {"type": "http", "method": method, "path": "/readyz", "headers": headers}

    captured: dict[str, Any] = {}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            captured["status"] = message["status"]
            captured["headers"] = dict(message["headers"])

    async def receive() -> dict[str, Any]:
        return {"type": "http.request"}

    await CorsMiddleware(inner, allowed_origins=allowed)(scope, receive, send)
    captured["inner_called"] = inner_called
    return captured["status"], captured["headers"]


async def test_allowed_origin_receives_allow_header() -> None:
    status, headers = await _call("GET", "http://localhost:3000")
    assert status == 200
    assert headers[b"access-control-allow-origin"] == b"http://localhost:3000"
    assert headers[b"vary"] == b"Origin"


async def test_disallowed_origin_receives_no_allow_header() -> None:
    """The response body still returns; the browser is what enforces the block."""
    status, headers = await _call("GET", "https://evil.example")
    assert status == 200
    assert b"access-control-allow-origin" not in headers


async def test_origin_is_never_reflected_blindly() -> None:
    _, headers = await _call("GET", "http://localhost:3000.evil.example")
    assert b"access-control-allow-origin" not in headers


async def test_preflight_is_answered_without_reaching_the_handler() -> None:
    status, headers = await _call("OPTIONS", "http://localhost:3000")
    assert status == 204
    assert b"POST" in headers[b"access-control-allow-methods"]
    assert b"connect-protocol-version" in headers[b"access-control-allow-headers"]


async def test_preflight_from_disallowed_origin_carries_no_grant() -> None:
    status, headers = await _call("OPTIONS", "https://evil.example")
    assert status == 204
    assert b"access-control-allow-origin" not in headers


async def test_request_without_origin_is_untouched() -> None:
    status, headers = await _call("GET", None)
    assert status == 200
    assert b"access-control-allow-origin" not in headers


async def test_request_id_header_is_exposed_to_the_client() -> None:
    _, headers = await _call("GET", "http://localhost:3000")
    assert b"x-request-id" in headers[b"access-control-expose-headers"]


def test_wildcard_origin_is_rejected_at_startup() -> None:
    from knowledge_platform.infrastructure.config import Settings

    settings = Settings(cors_allowed_origins=("*",))
    with pytest.raises(ValueError, match="exact origins"):
        settings.validate_runtime()
