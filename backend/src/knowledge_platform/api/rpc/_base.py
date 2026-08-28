"""Shared handler plumbing.

Every handler needs the same two things: the caller's principal, and a
guarantee that no exception escapes as anything other than a Connect error.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TypeVar

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

from knowledge_platform.api.auth import Authenticator
from knowledge_platform.api.errors import to_connect_error
from knowledge_platform.application.context import CallContext
from knowledge_platform.infrastructure.logging import current_request_id

T = TypeVar("T")


class HandlerBase:
    """Resolves the principal and normalizes error handling."""

    def __init__(self, authenticator: Authenticator) -> None:
        self._authenticator = authenticator

    async def _context(self, ctx: RequestContext[object, object]) -> CallContext:
        """Build the CallContext for this request.

        The credential comes from the request headers. The tenant comes from
        the database, keyed on the verified identity -- never from the request
        body, which is why no request message in `knowledge.v1` has a tenant
        field.
        """
        authorization = ctx.request_headers().get("authorization")
        principal = await self._authenticator.authenticate(authorization)
        return CallContext(principal=principal, request_id=current_request_id() or "")

    async def _guard(self, work: Callable[[], Awaitable[T]]) -> T:
        """Run a handler body, converting any failure into a Connect error.

        Without this, an unexpected exception would propagate as a bare
        internal error with whatever text the exception carried -- which for a
        database driver means a DSN, and for a `KeyError` means an internal
        field name.
        """
        try:
            return await work()
        except ConnectError:
            # Already shaped for the wire, including UNIMPLEMENTED raised by a
            # not-yet-built method.
            raise
        except Exception as exc:
            raise to_connect_error(exc) from exc


def unimplemented(method: str, phase: str) -> ConnectError:
    """A method the contract declares but this phase does not implement.

    Returned rather than omitted from the service: the contract is the whole
    surface, and a client discovering a method exists but is not ready yet is
    better served by an explicit code than by a 404.
    """
    return ConnectError(
        Code.UNIMPLEMENTED,
        f"{method} is not implemented yet. It arrives in {phase}.",
    )
