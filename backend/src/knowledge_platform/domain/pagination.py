"""Keyset pagination cursors.

Offset pagination (`LIMIT 20 OFFSET 40`) breaks under concurrent writes: a row
inserted between requests shifts every later row, so page 3 repeats a row from
page 2 or skips one. It also gets slower as the offset grows, because the
database counts and discards every skipped row.

A keyset cursor encodes the exact sort position of the last row returned, so
the next page is `WHERE (created_at, id) < (:ts, :id)` — an index seek, at
constant cost regardless of depth.

The cursor is opaque to clients and signed, so a client cannot craft one that
positions outside its own tenant.
"""

from __future__ import annotations

import base64
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from knowledge_platform.domain.errors import InvalidArgumentError

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 25


@dataclass(frozen=True, slots=True)
class Cursor:
    """Position in a `(created_at DESC, id DESC)` ordering.

    `tenant_id` is embedded and verified on decode. A cursor issued for one
    tenant is rejected when replayed against another, so a leaked cursor cannot
    be used to page through someone else's data.
    """

    created_at: datetime
    id: str
    tenant_id: str


def clamp_page_size(requested: int) -> int:
    """Bound a client-supplied page size.

    Zero or negative means "unspecified", which is not an error. A request for
    a million rows is clamped rather than rejected, because failing a valid-
    looking request over a tunable is unhelpful.
    """
    if requested <= 0:
        return DEFAULT_PAGE_SIZE
    return min(requested, MAX_PAGE_SIZE)


def encode_cursor(cursor: Cursor, *, secret: bytes) -> str:
    payload = json.dumps(
        {
            "t": cursor.created_at.astimezone(UTC).isoformat(),
            "i": cursor.id,
            "n": cursor.tenant_id,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode()

    signature = hmac.new(secret, payload, sha256).digest()[:16]
    return _b64encode(payload + signature)


def decode_cursor(token: str, *, secret: bytes, tenant_id: str) -> Cursor:
    """Decode and verify a cursor.

    Every failure raises the same error with the same message. Distinguishing
    "malformed" from "bad signature" from "wrong tenant" would tell an attacker
    which part of a forged cursor to fix.
    """
    try:
        raw = _b64decode(token)
        payload, signature = raw[:-16], raw[-16:]
        expected = hmac.new(secret, payload, sha256).digest()[:16]

        # Constant-time, so the comparison does not leak how many leading bytes
        # of a forged signature were correct.
        if not hmac.compare_digest(signature, expected):
            raise ValueError("signature mismatch")

        data = json.loads(payload)
        cursor = Cursor(
            created_at=datetime.fromisoformat(data["t"]),
            id=data["i"],
            tenant_id=data["n"],
        )
        if cursor.tenant_id != tenant_id:
            raise ValueError("tenant mismatch")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise InvalidArgumentError(
            "The page token is not valid. Start from the first page.",
            log_detail=f"cursor rejected: {type(exc).__name__}",
            field_violations={"page_token": "malformed or expired"},
        ) from exc

    return cursor


def _b64encode(data: bytes) -> str:
    # URL-safe and unpadded, so the token survives being placed in a query
    # string or a header without escaping.
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64decode(token: str) -> bytes:
    padding = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + padding)
