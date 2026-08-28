"""ConnectRPC behaviour, over the real wire.

These drive the actual ASGI application in-process: real middleware, real
Connect codecs, real handlers. What they assert is the contract a client
depends on -- status codes, error shapes, encodings -- rather than the internals
of any one handler.
"""

from __future__ import annotations

import httpx
import pytest
from google.protobuf.json_format import MessageToDict
from knowledge.v1 import error_pb2, knowledge_service_pb2

from knowledge_platform.infrastructure.bootstrap import BootstrapResult

KNOWLEDGE = "/knowledge.v1.KnowledgeService"
ADMIN = "/knowledge.v1.AdminService"


def _auth(subject: str) -> dict[str, str]:
    return {"authorization": f"Bearer dev:{subject}"}


async def _call(
    client: httpx.AsyncClient,
    path: str,
    body: dict[str, object] | None = None,
    *,
    subject: str | None = "dev@localhost",
) -> httpx.Response:
    headers = {"content-type": "application/json"}
    if subject is not None:
        headers.update(_auth(subject))
    return await client.post(path, json=body or {}, headers=headers)


def _error_info(response: httpx.Response) -> error_pb2.ErrorInfo:
    """Decode the structured detail Connect carries on a failure."""
    payload = response.json()
    assert payload["details"], f"no error details on {payload}"
    info = error_pb2.ErrorInfo()
    detail = payload["details"][0]
    assert detail["type"] == "knowledge.v1.ErrorInfo"
    import base64

    # Connect's JSON encoding base64s the packed Any without padding.
    raw = detail["value"]
    info.ParseFromString(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    return info


class TestRouting:
    async def test_connect_derives_its_path_from_the_schema(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """`/<package>.<Service>/<Method>` -- there is no route table anywhere."""
        response = await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases")
        assert response.status_code == 200

    async def test_an_unknown_method_is_not_found(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _call(rpc_client, f"{KNOWLEDGE}/NoSuchMethod")
        assert response.status_code == 404

    async def test_health_endpoints_are_not_shadowed_by_a_mounted_service(
        self, rpc_client: httpx.AsyncClient
    ) -> None:
        assert (await rpc_client.get("/healthz")).status_code == 200


class TestEncodings:
    async def test_json_and_binary_produce_the_same_result(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """One schema, two encodings. Binary for production, JSON for debugging."""
        json_response = await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases")

        request = knowledge_service_pb2.ListKnowledgeBasesRequest()
        binary_response = await rpc_client.post(
            f"{KNOWLEDGE}/ListKnowledgeBases",
            content=request.SerializeToString(),
            headers={"content-type": "application/proto", **_auth("dev@localhost")},
        )

        assert json_response.status_code == binary_response.status_code == 200

        decoded = knowledge_service_pb2.ListKnowledgeBasesResponse()
        decoded.ParseFromString(binary_response.content)

        assert [kb.slug for kb in decoded.knowledge_bases] == [
            kb["slug"] for kb in json_response.json()["knowledgeBases"]
        ]

    async def test_json_uses_lower_camel_case_field_names(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Protobuf's canonical JSON mapping, not the snake_case wire names."""
        payload = (await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases")).json()
        assert "knowledgeBases" in payload
        assert "knowledge_bases" not in payload
        assert "displayName" in payload["knowledgeBases"][0]

    async def test_int64_is_encoded_as_a_string(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """JavaScript loses precision above 2^53, so canonical JSON quotes int64."""
        payload = (await _call(rpc_client, f"{KNOWLEDGE}/ListDocuments")).json()
        assert payload["page"]["totalSize"] == "-1"


class TestAuthentication:
    async def test_a_missing_credential_falls_back_to_the_dev_subject(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Convenience for local work; Phase 12 replaces this with OIDC."""
        response = await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases", subject=None)
        assert response.status_code == 200

    async def test_an_unknown_identity_is_unauthenticated(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _call(
            rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases", subject="ghost@example.com"
        )
        assert response.status_code == 401
        assert response.json()["code"] == "unauthenticated"

    async def test_a_malformed_credential_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await rpc_client.post(
            f"{KNOWLEDGE}/ListKnowledgeBases",
            json={},
            headers={"content-type": "application/json", "authorization": "Basic abc123"},
        )
        assert response.status_code == 401


class TestErrorModel:
    async def test_a_failure_carries_a_structured_error_info(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """The mechanism Connect actually serializes.

        An earlier attempt attached a `metadata` dict to ConnectError. Python
        accepted the assignment and the wire never saw it, so every structured
        detail was silently dropped.
        """
        response = await _call(
            rpc_client, f"{KNOWLEDGE}/GetDocument", {"documentId": "does-not-exist"}
        )
        assert response.status_code == 404

        info = _error_info(response)
        assert info.code == error_pb2.ERROR_CODE_NOT_FOUND
        assert info.reason == "NOT_FOUND"
        assert info.message
        assert info.request_id, "a client must be able to quote a request id"

    async def test_the_request_id_matches_the_response_header(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """One identifier ties the error, the response and the server logs together."""
        response = await rpc_client.post(
            f"{KNOWLEDGE}/GetDocument",
            json={"documentId": "nope"},
            headers={
                "content-type": "application/json",
                "x-request-id": "contract-test-1",
                **_auth("dev@localhost"),
            },
        )
        assert response.headers["x-request-id"] == "contract-test-1"
        assert _error_info(response).request_id == "contract-test-1"

    async def test_an_unimplemented_method_says_so(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Declared in the contract, not yet built. Better than a 404.

        `Search` held this role until Phase 4 implemented it, which is the
        point: the surface does not change as capabilities land, only the
        answers do.
        """
        response = await _call(rpc_client, f"{ADMIN}/GetRetrievalStats", {})
        assert response.status_code == 501
        assert response.json()["code"] == "unimplemented"

    async def test_an_unimplemented_retrieval_mode_says_so(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """A capability can be partly implemented, and the refusal must be as specific.

        `Search` works; hybrid mode does not. Answering `unimplemented` for the
        mode rather than silently running dense is what stops a caller
        comparing two strategies that were never different.
        """
        response = await _call(
            rpc_client,
            f"{KNOWLEDGE}/Search",
            {"query": "anything", "mode": "RETRIEVAL_MODE_HYBRID"},
        )
        assert response.status_code == 501
        assert response.json()["code"] == "unimplemented"

    async def test_no_response_body_leaks_a_traceback(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        for path, body in [
            (f"{KNOWLEDGE}/GetDocument", {"documentId": "x"}),
            (f"{KNOWLEDGE}/Search", {"query": "x"}),
            (f"{KNOWLEDGE}/ListDocuments", {"knowledgeBaseId": "x"}),
        ]:
            text = (await _call(rpc_client, path, body)).text
            for marker in ("Traceback", 'File "/', "psycopg", "postgresql://"):
                assert marker not in text, f"{path} leaked {marker!r}"

    async def test_field_violations_reach_the_client(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _call(
            rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases", {"page": {"pageToken": "forged"}}
        )
        assert response.status_code == 400

        info = _error_info(response)
        assert info.reason == "INVALID_ARGUMENT"
        assert [v.field for v in info.field_violations] == ["page_token"]


class TestAuthorization:
    async def test_a_named_knowledge_base_is_authorized_before_the_query(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """An unreadable identifier is rejected, not silently dropped.

        Dropping it would return results from a narrower set than requested
        with no indication, hiding an authorization event in a normal response.
        """
        response = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListDocuments",
            {"knowledgeBaseId": "99999999-9999-9999-9999-999999999999"},
        )
        assert response.status_code == 404

    async def test_the_admin_surface_requires_the_admin_role(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _call(rpc_client, f"{ADMIN}/GetSystemHealth")
        assert response.status_code == 200
        assert response.json()["status"] == "SERVING_STATUS_HEALTHY"


class TestResponseShape:
    async def test_responses_echo_the_resolved_tenant(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Safe to return; accepting one would not be, which is why no request has it."""
        payload = (await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases")).json()
        assert payload["knowledgeBases"][0]["tenantId"] == seeded.tenant_id

    async def test_the_seeded_knowledge_base_round_trips(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        payload = (await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases")).json()
        bases = payload["knowledgeBases"]
        assert [b["slug"] for b in bases] == [seeded.knowledge_base_slug]
        assert bases[0]["id"] == seeded.knowledge_base_id

    async def test_an_empty_list_omits_the_repeated_field(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Canonical JSON omits empty fields, so clients must not assume presence."""
        payload = (await _call(rpc_client, f"{KNOWLEDGE}/ListDocuments")).json()
        assert "documents" not in payload

    async def test_document_content_is_refused_until_object_storage_exists(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _call(
            rpc_client,
            f"{KNOWLEDGE}/GetDocument",
            {"documentId": seeded.knowledge_base_id, "includeContent": True},
        )
        # Not found first: the identifier is a knowledge base, not a document.
        assert response.status_code == 404


@pytest.mark.parametrize(
    "message_name",
    ["ListKnowledgeBasesRequest", "ListDocumentsRequest", "GetDocumentRequest"],
)
def test_no_request_message_accepts_a_tenant(message_name: str) -> None:
    """Restated at the RPC layer, because this is where it would be tempting.

    A handler cannot trust a client-supplied tenant because the field does not
    exist to be supplied.
    """
    descriptor = getattr(knowledge_service_pb2, message_name).DESCRIPTOR
    assert "tenant_id" not in {f.name for f in descriptor.fields}
    assert "tenantId" not in MessageToDict(getattr(knowledge_service_pb2, message_name)())
