"""The domain error taxonomy and the Protobuf error enum must stay aligned.

The domain layer deliberately does not import generated code, so nothing stops
the two from drifting apart except this test.
"""

from __future__ import annotations

from knowledge.v1 import error_pb2

from knowledge_platform.domain.error_codes import ErrorCode
from knowledge_platform.domain.errors import (
    DomainError,
    InvalidArgumentError,
    NotFoundError,
    PermissionDeniedError,
)


def _proto_code_names() -> set[str]:
    names = set(error_pb2.ErrorCode.keys())
    return {n.removeprefix("ERROR_CODE_") for n in names if n != "ERROR_CODE_UNSPECIFIED"}


def test_every_domain_code_exists_in_the_proto_enum() -> None:
    assert {c.value for c in ErrorCode} <= _proto_code_names()


def test_every_proto_code_exists_in_the_domain_enum() -> None:
    assert _proto_code_names() <= {c.value for c in ErrorCode}


def test_unspecified_is_absent_from_the_domain_enum() -> None:
    # Zero values exist so an unset proto field is decodable. They are never a
    # legitimate application state and must not be constructible in the domain.
    assert "UNSPECIFIED" not in {c.value for c in ErrorCode}


def test_reason_strings_are_stable_and_unique() -> None:
    subclasses = [cls for cls in DomainError.__subclasses__() if cls is not DomainError]
    reasons = [cls.reason for cls in subclasses]
    assert len(reasons) == len(set(reasons))


def test_log_detail_is_kept_separate_from_client_message() -> None:
    error = NotFoundError("Document not found.", log_detail="tenant=t1 doc=abc missing in shard 3")
    assert "shard" not in error.message
    assert error.log_detail is not None and "shard" in error.log_detail


def test_field_violations_are_carried_on_invalid_argument() -> None:
    error = InvalidArgumentError(
        "Invalid request.", field_violations={"page_size": "must be between 1 and 100"}
    )
    assert error.code is ErrorCode.INVALID_ARGUMENT
    assert error.field_violations["page_size"].startswith("must be")


def test_permission_denied_and_not_found_are_distinct_codes() -> None:
    assert PermissionDeniedError("x").code is not NotFoundError("x").code
