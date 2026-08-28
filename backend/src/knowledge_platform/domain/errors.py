"""Domain error taxonomy.

The application layer raises these. Transport adapters (ConnectRPC, MCP, any
future REST layer) translate them into their own error representation. Because
the taxonomy lives here rather than in a handler, every transport reports the
same failure the same way.

Each class carries a stable `reason` string that clients may branch on. Adding
a new reason is backwards compatible; changing an existing one is not.
"""

from __future__ import annotations

from knowledge_platform.domain.error_codes import ErrorCode


class DomainError(Exception):
    """Base class for every expected failure.

    `message` is safe to return to a caller: it must never contain credentials,
    stack traces, or data belonging to another tenant. Anything an operator
    needs but a caller must not see goes into `log_detail`, which is written to
    logs and traces only.
    """

    code: ErrorCode = ErrorCode.INTERNAL
    reason: str = "INTERNAL"

    def __init__(
        self,
        message: str,
        *,
        log_detail: str | None = None,
        field_violations: dict[str, str] | None = None,
        retry_after_ms: int = 0,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.log_detail = log_detail
        self.field_violations = field_violations or {}
        self.retry_after_ms = retry_after_ms


class InvalidArgumentError(DomainError):
    code = ErrorCode.INVALID_ARGUMENT
    reason = "INVALID_ARGUMENT"


class NotFoundError(DomainError):
    code = ErrorCode.NOT_FOUND
    reason = "NOT_FOUND"


class AlreadyExistsError(DomainError):
    code = ErrorCode.ALREADY_EXISTS
    reason = "ALREADY_EXISTS"


class PermissionDeniedError(DomainError):
    """Caller is authenticated but lacks the required role.

    Only raise this when the caller is already allowed to know the resource
    exists. When they are not, raise `NotFoundError` instead: distinguishing
    "forbidden" from "absent" tells an attacker which identifiers are real.
    """

    code = ErrorCode.PERMISSION_DENIED
    reason = "PERMISSION_DENIED"


class UnauthenticatedError(DomainError):
    code = ErrorCode.UNAUTHENTICATED
    reason = "UNAUTHENTICATED"


class ResourceExhaustedError(DomainError):
    code = ErrorCode.RESOURCE_EXHAUSTED
    reason = "RESOURCE_EXHAUSTED"


class FailedPreconditionError(DomainError):
    """The request is well formed but the system state forbids it.

    Distinct from InvalidArgumentError: retrying an identical request may succeed
    once the system reaches a different state.
    """

    code = ErrorCode.FAILED_PRECONDITION
    reason = "FAILED_PRECONDITION"


class DeadlineExceededError(DomainError):
    code = ErrorCode.DEADLINE_EXCEEDED
    reason = "DEADLINE_EXCEEDED"


class DependencyUnavailableError(DomainError):
    """An external system could not be reached.

    The only category in this taxonomy that is generally safe for a client to
    retry without further reasoning, because no server-side state changed.
    """

    code = ErrorCode.UNAVAILABLE
    reason = "UNAVAILABLE"

    def __init__(self, dependency: str, *, log_detail: str | None = None) -> None:
        super().__init__(
            f"The {dependency} service is temporarily unavailable.",
            log_detail=log_detail,
            retry_after_ms=1000,
        )
        self.dependency = dependency


class UnimplementedError(DomainError):
    """A capability the contract declares that this build does not provide yet.

    Lives in the domain rather than only in the API layer, because the
    application services are what MCP will call in Phase 11. A refusal raised
    here reaches every transport identically; one built as a transport error in
    a handler reaches only that transport.

    Deliberately not a silent downgrade. A caller asking for hybrid retrieval
    and receiving dense would compare two strategies that were never different.
    """

    code = ErrorCode.UNIMPLEMENTED
    reason = "UNIMPLEMENTED"

    def __init__(self, capability: str, *, arrives_in: str) -> None:
        super().__init__(
            f"{capability} is not implemented yet. It arrives in {arrives_in}.",
            log_detail=f"{capability} requested before {arrives_in}",
        )
        self.capability = capability
