"""Guards on the shape of the generated contract.

These assertions encode decisions that are easy to reverse by accident:
tenant identifiers must never be client-supplied, field numbers must not move,
and enums must reserve zero for "unspecified".
"""

from __future__ import annotations

import pytest
from google.protobuf.descriptor import Descriptor, FieldDescriptor
from knowledge.v1 import (
    admin_service_pb2,
    common_pb2,
    ingestion_service_pb2,
    knowledge_service_pb2,
)

REQUEST_MESSAGES: list[Descriptor] = [
    knowledge_service_pb2.SearchRequest.DESCRIPTOR,
    knowledge_service_pb2.AskRequest.DESCRIPTOR,
    knowledge_service_pb2.GetDocumentRequest.DESCRIPTOR,
    knowledge_service_pb2.ListDocumentsRequest.DESCRIPTOR,
    knowledge_service_pb2.ListKnowledgeBasesRequest.DESCRIPTOR,
    knowledge_service_pb2.RetrievalFilter.DESCRIPTOR,
    ingestion_service_pb2.StartIngestionRequest.DESCRIPTOR,
    ingestion_service_pb2.GetIngestionRequest.DESCRIPTOR,
    ingestion_service_pb2.ListIngestionsRequest.DESCRIPTOR,
    admin_service_pb2.GetRetrievalStatsRequest.DESCRIPTOR,
]


@pytest.mark.parametrize("descriptor", REQUEST_MESSAGES, ids=lambda d: d.name)
def test_no_request_message_accepts_a_tenant_id(descriptor: Descriptor) -> None:
    """Tenant scope is resolved from the authenticated principal.

    If a request carried a tenant_id, a handler could be written that trusts
    it, which is the shortest path to a cross-tenant data leak. Removing the
    field from the contract makes that mistake impossible to express.
    """
    assert "tenant_id" not in {f.name for f in descriptor.fields}


def test_response_messages_may_echo_tenant_id() -> None:
    # Echoing the resolved tenant on the way out is safe and useful for clients.
    assert "tenant_id" in {f.name for f in common_pb2.Document.DESCRIPTOR.fields}


ENUMS = [
    common_pb2.SourceKind.DESCRIPTOR,
    common_pb2.DocumentStatus.DESCRIPTOR,
    knowledge_service_pb2.RetrievalMode.DESCRIPTOR,
    knowledge_service_pb2.RetrievalStage.DESCRIPTOR,
    ingestion_service_pb2.IngestionStatus.DESCRIPTOR,
    ingestion_service_pb2.IngestionStep.DESCRIPTOR,
    admin_service_pb2.ServingStatus.DESCRIPTOR,
]


@pytest.mark.parametrize("enum", ENUMS, ids=lambda e: e.name)
def test_enum_zero_value_is_unspecified(enum: object) -> None:
    """proto3 cannot distinguish an unset enum from its zero value.

    Reserving zero for UNSPECIFIED means a field the sender never set decodes
    to an obviously-invalid sentinel rather than to a real state such as READY.
    """
    zero = enum.values_by_number[0]  # type: ignore[attr-defined]
    assert zero.name.endswith("_UNSPECIFIED")


# Field numbers are the wire format. Renaming a field is compatible; changing
# its number is not, because an old peer will decode the new number as an
# unknown field and the old number as garbage. This table pins the numbers that
# clients are already generating against.
PINNED_FIELD_NUMBERS: dict[str, dict[str, int]] = {
    "SearchRequest": {"query": 1, "filter": 2, "limit": 3, "mode": 4, "include_trace": 5},
    "Document": {"id": 1, "tenant_id": 2, "knowledge_base_id": 3, "content_hash": 9},
    "StartIngestionRequest": {"knowledge_base_id": 1, "idempotency_key": 5},
}

_DESCRIPTORS: dict[str, Descriptor] = {
    "SearchRequest": knowledge_service_pb2.SearchRequest.DESCRIPTOR,
    "Document": common_pb2.Document.DESCRIPTOR,
    "StartIngestionRequest": ingestion_service_pb2.StartIngestionRequest.DESCRIPTOR,
}


@pytest.mark.parametrize("message_name", sorted(PINNED_FIELD_NUMBERS))
def test_field_numbers_have_not_moved(message_name: str) -> None:
    descriptor = _DESCRIPTORS[message_name]
    actual = {f.name: f.number for f in descriptor.fields}
    for field_name, number in PINNED_FIELD_NUMBERS[message_name].items():
        assert actual[field_name] == number


def test_ask_is_server_streaming() -> None:
    """Answer generation streams so a user sees tokens before it completes."""
    method = knowledge_service_pb2.DESCRIPTOR.services_by_name["KnowledgeService"].methods_by_name[
        "Ask"
    ]
    assert method.server_streaming
    assert not method.client_streaming


def test_ask_response_is_a_closed_event_union() -> None:
    """A oneof lets the stream carry heterogeneous events with one message type.

    Adding a new event later is backwards compatible: an old client decodes the
    unknown variant as "nothing set" rather than failing to parse the stream.
    """
    oneofs = {o.name for o in knowledge_service_pb2.AskResponse.DESCRIPTOR.oneofs}
    assert oneofs == {"payload"}
    variants = {
        f.name
        for f in knowledge_service_pb2.AskResponse.DESCRIPTOR.oneofs_by_name["payload"].fields
    }
    assert variants == {"started", "delta", "completed"}


def test_start_ingestion_source_is_a_oneof() -> None:
    names = {o.name for o in ingestion_service_pb2.StartIngestionRequest.DESCRIPTOR.oneofs}
    assert "source" in names


def test_upload_content_is_bytes_not_string() -> None:
    """A proto3 `string` must be valid UTF-8; arbitrary file bytes are not."""
    field = ingestion_service_pb2.UploadSource.DESCRIPTOR.fields_by_name["content"]
    assert field.type == FieldDescriptor.TYPE_BYTES


def test_every_service_method_uses_dedicated_request_and_response_types() -> None:
    """Sharing a message across RPCs couples their evolution.

    Once two methods share a type, a field one of them needs is forced onto the
    other, and neither can change independently.
    """
    seen: dict[str, str] = {}
    for module in (knowledge_service_pb2, ingestion_service_pb2, admin_service_pb2):
        for service in module.DESCRIPTOR.services_by_name.values():
            for method in service.methods:
                for message in (method.input_type, method.output_type):
                    key = message.full_name
                    owner = f"{service.name}.{method.name}"
                    assert key not in seen, f"{key} shared by {seen[key]} and {owner}"
                    seen[key] = owner
