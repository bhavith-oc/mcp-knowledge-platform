from __future__ import annotations

from datetime import UTC, datetime

import pytest

from knowledge_platform.domain.errors import InvalidArgumentError
from knowledge_platform.domain.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    Cursor,
    clamp_page_size,
    decode_cursor,
    encode_cursor,
)

SECRET = b"test-signing-secret"
TENANT = "11111111-1111-1111-1111-111111111111"
OTHER_TENANT = "22222222-2222-2222-2222-222222222222"


def _cursor(tenant_id: str = TENANT) -> Cursor:
    return Cursor(
        created_at=datetime(2026, 8, 27, 12, 0, tzinfo=UTC),
        id="abc-123",
        tenant_id=tenant_id,
    )


def test_roundtrip_preserves_position() -> None:
    original = _cursor()
    decoded = decode_cursor(encode_cursor(original, secret=SECRET), secret=SECRET, tenant_id=TENANT)
    assert decoded == original


def test_cursor_is_opaque_and_url_safe() -> None:
    token = encode_cursor(_cursor(), secret=SECRET)
    # No padding and no characters needing escaping, so the token survives a
    # query string or a header untouched.
    assert "=" not in token
    assert "+" not in token
    assert "/" not in token
    # The position must not be readable without decoding.
    assert "abc-123" not in token


def test_cursor_from_another_tenant_is_rejected() -> None:
    """A leaked cursor cannot be replayed against a different tenant."""
    token = encode_cursor(_cursor(tenant_id=OTHER_TENANT), secret=SECRET)
    with pytest.raises(InvalidArgumentError):
        decode_cursor(token, secret=SECRET, tenant_id=TENANT)


def test_forged_cursor_is_rejected() -> None:
    token = encode_cursor(_cursor(), secret=SECRET)
    with pytest.raises(InvalidArgumentError):
        decode_cursor(token, secret=b"a-different-secret", tenant_id=TENANT)


def test_tampered_cursor_is_rejected() -> None:
    token = encode_cursor(_cursor(), secret=SECRET)
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(InvalidArgumentError):
        decode_cursor(tampered, secret=SECRET, tenant_id=TENANT)


@pytest.mark.parametrize("token", ["", "not-base64!!", "aaaa", "e30"])
def test_malformed_cursors_are_rejected(token: str) -> None:
    with pytest.raises(InvalidArgumentError):
        decode_cursor(token, secret=SECRET, tenant_id=TENANT)


def test_every_rejection_gives_the_same_message() -> None:
    """Distinguishing failure modes would tell a forger which part to fix."""
    messages = set()
    for token in ["not-base64!!", encode_cursor(_cursor(OTHER_TENANT), secret=SECRET)]:
        with pytest.raises(InvalidArgumentError) as exc:
            decode_cursor(token, secret=SECRET, tenant_id=TENANT)
        messages.add(exc.value.message)
    assert len(messages) == 1


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        (0, DEFAULT_PAGE_SIZE),
        (-1, DEFAULT_PAGE_SIZE),
        (10, 10),
        (MAX_PAGE_SIZE, MAX_PAGE_SIZE),
        (MAX_PAGE_SIZE + 1, MAX_PAGE_SIZE),
        (1_000_000, MAX_PAGE_SIZE),
    ],
)
def test_page_size_is_clamped_not_rejected(requested: int, expected: int) -> None:
    """An absurd page size is a tunable, not a client error."""
    assert clamp_page_size(requested) == expected
