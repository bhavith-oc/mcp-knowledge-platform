"""Resource identifier validation.

Every identifier in this system is a UUID. A client-supplied string that is not
one cannot name an existing resource, so it is rejected before it reaches a
query.

Without this, a malformed identifier reaches PostgreSQL and raises
`InvalidTextRepresentation`, which surfaces as a 500. That is wrong three ways:
it reports a client error as a server fault, it logs an "unhandled exception"
for ordinary bad input, and it lets any caller generate 500s at will.
"""

from __future__ import annotations

import re

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def is_identifier(value: str) -> bool:
    return bool(_UUID.match(value))
