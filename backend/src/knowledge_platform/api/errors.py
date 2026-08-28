"""Translation from domain errors to Connect wire errors.

This is the only place in the process that decides what a client sees when
something fails. Two rules are enforced here:

1. An unexpected exception becomes a generic INTERNAL error carrying only a
   request id. Python tracebacks and dependency messages never cross the wire.
2. Every deliberate failure keeps its stable `reason` string and its structured
   detail, so clients can branch on machine-readable values.

The structured detail travels as a `knowledge.v1.ErrorInfo` message in the
Connect error's `details`. That is the mechanism Connect actually serializes:
`ConnectError` has no metadata field, so an earlier attempt to attach one was
accepted by Python and silently dropped on the wire.
"""

from __future__ import annotations

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from knowledge.v1 import error_pb2

from knowledge_platform.domain.error_codes import ErrorCode
from knowledge_platform.domain.errors import DomainError
from knowledge_platform.infrastructure.logging import current_request_id, get_logger

_log = get_logger(__name__)

# Domain code -> Connect/gRPC code. The two enumerations are deliberately close
# but not identical, so the mapping is explicit rather than a name lookup: an
# implicit lookup would break silently the moment one gains a member the other
# lacks.
_CODE_MAP: dict[ErrorCode, Code] = {
    ErrorCode.INVALID_ARGUMENT: Code.INVALID_ARGUMENT,
    ErrorCode.NOT_FOUND: Code.NOT_FOUND,
    ErrorCode.ALREADY_EXISTS: Code.ALREADY_EXISTS,
    ErrorCode.PERMISSION_DENIED: Code.PERMISSION_DENIED,
    ErrorCode.UNAUTHENTICATED: Code.UNAUTHENTICATED,
    ErrorCode.RESOURCE_EXHAUSTED: Code.RESOURCE_EXHAUSTED,
    ErrorCode.FAILED_PRECONDITION: Code.FAILED_PRECONDITION,
    ErrorCode.DEADLINE_EXCEEDED: Code.DEADLINE_EXCEEDED,
    ErrorCode.INTERNAL: Code.INTERNAL,
    ErrorCode.UNAVAILABLE: Code.UNAVAILABLE,
    ErrorCode.UNIMPLEMENTED: Code.UNIMPLEMENTED,
}

# Domain code -> proto enum value, so the structured detail carries the same
# taxonomy the contract declares.
_PROTO_CODE_MAP: dict[ErrorCode, error_pb2.ErrorCode] = {
    ErrorCode.INVALID_ARGUMENT: error_pb2.ERROR_CODE_INVALID_ARGUMENT,
    ErrorCode.NOT_FOUND: error_pb2.ERROR_CODE_NOT_FOUND,
    ErrorCode.ALREADY_EXISTS: error_pb2.ERROR_CODE_ALREADY_EXISTS,
    ErrorCode.PERMISSION_DENIED: error_pb2.ERROR_CODE_PERMISSION_DENIED,
    ErrorCode.UNAUTHENTICATED: error_pb2.ERROR_CODE_UNAUTHENTICATED,
    ErrorCode.RESOURCE_EXHAUSTED: error_pb2.ERROR_CODE_RESOURCE_EXHAUSTED,
    ErrorCode.FAILED_PRECONDITION: error_pb2.ERROR_CODE_FAILED_PRECONDITION,
    ErrorCode.DEADLINE_EXCEEDED: error_pb2.ERROR_CODE_DEADLINE_EXCEEDED,
    ErrorCode.INTERNAL: error_pb2.ERROR_CODE_INTERNAL,
    ErrorCode.UNAVAILABLE: error_pb2.ERROR_CODE_UNAVAILABLE,
    ErrorCode.UNIMPLEMENTED: error_pb2.ERROR_CODE_UNIMPLEMENTED,
}


def to_connect_error(exc: Exception) -> ConnectError:
    request_id = current_request_id() or "unknown"

    if isinstance(exc, DomainError):
        # A deliberate failure is not an operational problem, so it logs at
        # info. `log_detail` carries what an operator needs and a caller must
        # not see.
        _log.info(
            "request_failed",
            reason=exc.reason,
            code=exc.code.value,
            detail=exc.log_detail,
        )
        return ConnectError(
            _CODE_MAP[exc.code],
            exc.message,
            details=[_error_info(exc, request_id)],
        )

    # Anything reaching here is a bug or an unhandled dependency fault. The
    # full exception goes to the log; the client gets an opaque identifier it
    # can quote in a support request. A traceback would reveal file paths,
    # library versions and local variables -- which in this system can hold
    # another tenant's document text.
    _log.error("unhandled_exception", exc_info=exc)
    return ConnectError(
        Code.INTERNAL,
        f"An internal error occurred. Reference: {request_id}",
        details=[
            error_pb2.ErrorInfo(
                code=error_pb2.ERROR_CODE_INTERNAL,
                reason="INTERNAL",
                message="An internal error occurred.",
                request_id=request_id,
            )
        ],
    )


def _error_info(exc: DomainError, request_id: str) -> error_pb2.ErrorInfo:
    return error_pb2.ErrorInfo(
        code=_PROTO_CODE_MAP[exc.code],
        reason=exc.reason,
        message=exc.message,
        request_id=request_id,
        field_violations=[
            error_pb2.FieldViolation(field=field, description=description)
            for field, description in sorted(exc.field_violations.items())
        ],
        retry_after_ms=exc.retry_after_ms,
    )
