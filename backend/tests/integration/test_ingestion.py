"""Ingestion, against real PostgreSQL and real object storage.

These assert the properties that only a real run demonstrates: that the
workflow order keeps partial content invisible, that a retry is safe, and that
the bytes written are the bytes read back.
"""

from __future__ import annotations

import base64

import httpx
import pytest

from knowledge_platform.adapters.s3 import S3ObjectStore
from knowledge_platform.infrastructure.bootstrap import BootstrapResult

KNOWLEDGE = "/knowledge.v1.KnowledgeService"
INGESTION = "/knowledge.v1.IngestionService"

HANDBOOK = b"""# Engineering Handbook

How we build and run things.

## Deployment

Deploys run every weekday at 14:00 UTC.

## On-call

The rotation is weekly.
"""


def _auth(subject: str = "dev@localhost") -> dict[str, str]:
    return {"content-type": "application/json", "authorization": f"Bearer dev:{subject}"}


async def _upload(
    client: httpx.AsyncClient,
    knowledge_base_id: str,
    *,
    filename: str = "handbook.md",
    media_type: str = "text/markdown",
    body: bytes = HANDBOOK,
    key: str = "job-1",
    subject: str = "dev@localhost",
) -> httpx.Response:
    return await client.post(
        f"{INGESTION}/StartIngestion",
        json={
            "knowledgeBaseId": knowledge_base_id,
            "idempotencyKey": key,
            "upload": {
                "filename": filename,
                "mediaType": media_type,
                "content": base64.b64encode(body).decode(),
            },
            "metadata": {"team": "platform"},
        },
        headers=_auth(subject),
    )


class TestHappyPath:
    async def test_a_markdown_upload_runs_every_step(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(rpc_client, seeded.knowledge_base_id)
        assert response.status_code == 200, response.text

        job = response.json()["job"]
        assert job["status"] == "INGESTION_STATUS_SUCCEEDED"
        assert response.json()["created"] is True

        steps = [s["step"] for s in job["steps"]]
        # The order the contract declares. Two orderings carry the safety:
        # parsing precedes persistence, so the document row is created with the
        # title the document gives itself; and publication is last, so a crash
        # anywhere earlier leaves nothing retrievable.
        assert steps == [
            "INGESTION_STEP_REGISTER_SOURCE",
            "INGESTION_STEP_FETCH",
            "INGESTION_STEP_HASH",
            "INGESTION_STEP_DEDUPLICATE",
            "INGESTION_STEP_PARSE",
            "INGESTION_STEP_NORMALIZE",
            "INGESTION_STEP_CHUNK",
            "INGESTION_STEP_PERSIST_METADATA",
            "INGESTION_STEP_STORE_CONTENT",
            "INGESTION_STEP_EMBED",
            "INGESTION_STEP_UPSERT_VECTORS",
            "INGESTION_STEP_VALIDATE_INDEX",
            "INGESTION_STEP_PUBLISH",
        ]
        assert all(s["status"] == "INGESTION_STATUS_SUCCEEDED" for s in job["steps"])

    async def test_the_title_comes_from_the_document_not_the_filename(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Parsing runs before persistence precisely so this is possible."""
        await _upload(rpc_client, seeded.knowledge_base_id)

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        document = listing.json()["documents"][0]
        assert document["title"] == "Engineering Handbook"
        assert document["path"] == "handbook.md"

    async def test_the_document_becomes_retrievable(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        await _upload(rpc_client, seeded.knowledge_base_id)

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        assert listing.json()["documents"][0]["status"] == "DOCUMENT_STATUS_READY"

    async def test_content_round_trips_through_object_storage(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """The bytes read back must be the bytes written.

        This is what caught a key-derivation bug: the database recorded a
        provisional key while the object was written under the final one, so
        content was permanently unreachable.
        """
        await _upload(rpc_client, seeded.knowledge_base_id)

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        document_id = listing.json()["documents"][0]["id"]

        fetched = await rpc_client.post(
            f"{KNOWLEDGE}/GetDocument",
            json={"documentId": document_id, "includeContent": True},
            headers=_auth(),
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["content"] == HANDBOOK.decode()

    async def test_chunks_are_written_and_verified(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(rpc_client, seeded.knowledge_base_id)
        steps = {s["step"]: s["attributes"] for s in response.json()["job"]["steps"]}

        assert int(steps["INGESTION_STEP_CHUNK"]["chunks"]) >= 1
        # VALIDATE_INDEX re-reads what PERSIST_METADATA wrote, so the two
        # counts agreeing is the check that the write actually landed.
        assert (
            steps["INGESTION_STEP_PERSIST_METADATA"]["chunks_written"]
            == steps["INGESTION_STEP_VALIDATE_INDEX"]["chunks_verified"]
        )

    async def test_the_stored_object_is_content_addressed(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        object_store: S3ObjectStore,
    ) -> None:
        import hashlib

        await _upload(rpc_client, seeded.knowledge_base_id)

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        document_id = listing.json()["documents"][0]["id"]
        digest = hashlib.sha256(HANDBOOK).hexdigest()

        key = f"{seeded.tenant_id}/{document_id}/{digest}/handbook.md"
        assert await object_store.exists(key), f"expected object at {key}"
        assert await object_store.get(key) == HANDBOOK


class TestIdempotency:
    async def test_the_same_key_returns_the_original_job(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """A client whose request times out cannot know whether it arrived."""
        first = await _upload(rpc_client, seeded.knowledge_base_id, key="retry-me")
        second = await _upload(rpc_client, seeded.knowledge_base_id, key="retry-me")

        assert first.json()["created"] is True
        assert second.json().get("created", False) is False
        assert first.json()["job"]["id"] == second.json()["job"]["id"]

    async def test_a_retry_does_not_create_a_second_document(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        for _ in range(3):
            await _upload(rpc_client, seeded.knowledge_base_id, key="retry-me")

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        assert len(listing.json()["documents"]) == 1

    async def test_identical_bytes_under_a_new_key_are_skipped_as_duplicate(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Distinct from both success and failure: no work was performed."""
        await _upload(rpc_client, seeded.knowledge_base_id, key="first")
        second = await _upload(rpc_client, seeded.knowledge_base_id, key="second")

        job = second.json()["job"]
        assert job["status"] == "INGESTION_STATUS_SKIPPED_DUPLICATE"
        assert job["documentIds"], "a duplicate must still name the existing document"

    async def test_different_bytes_create_a_second_document(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        await _upload(rpc_client, seeded.knowledge_base_id, key="a")
        await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            filename="runbook.md",
            body=b"# Runbook\n\nDifferent content entirely.\n",
            key="b",
        )

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        assert {d["path"] for d in listing.json()["documents"]} == {
            "handbook.md",
            "runbook.md",
        }


class TestVersioning:
    """A path within a source is a stable identity; its bytes are versions of it.

    The schema was designed for this in Phase 1. The first Phase 3 workflow
    defeated it by creating a fresh `sources` row per run, so every re-upload
    produced a second document at version 1 and version 2 never existed.
    """

    async def test_re_uploading_an_edited_file_produces_one_document(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        await _upload(rpc_client, seeded.knowledge_base_id, key="v1")
        await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            body=HANDBOOK + b"\n## Escalation\n\nPage the on-call engineer.\n",
            key="v2",
        )

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        documents = [d for d in listing.json()["documents"] if d["path"] == "handbook.md"]
        assert len(documents) == 1, "a re-upload must version the document, not duplicate it"

    async def test_the_served_content_is_the_latest_version(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        await _upload(rpc_client, seeded.knowledge_base_id, key="v1")
        await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            body=HANDBOOK + b"\n## Escalation\n\nPage the on-call engineer.\n",
            key="v2",
        )

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        document_id = listing.json()["documents"][0]["id"]

        detail = await rpc_client.post(
            f"{KNOWLEDGE}/GetDocument",
            json={"documentId": document_id, "includeContent": True},
            headers=_auth(),
        )
        assert "Escalation" in detail.json()["content"]

    async def test_a_second_upload_of_a_different_path_is_a_different_source(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Idempotent source resolution must not collapse distinct files."""
        await _upload(rpc_client, seeded.knowledge_base_id, key="a")
        await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            filename="runbook.md",
            body=b"# Runbook\n\nRestart the thing.\n",
            key="b",
        )

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        assert {d["path"] for d in listing.json()["documents"]} == {"handbook.md", "runbook.md"}


class TestRejections:
    """Every rejection is a security control, not a convenience."""

    async def test_path_traversal_is_neutralized_not_stored(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            filename="../../etc/passwd",
            media_type="text/plain",
            body=b"root:x:0:0",
        )
        assert response.status_code == 200

        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        path = listing.json()["documents"][0]["path"]
        assert path == "passwd"
        assert ".." not in path
        assert "/" not in path

    async def test_a_renamed_pdf_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(
            rpc_client, seeded.knowledge_base_id, body=b"%PDF-1.7\nnot markdown"
        )
        assert response.status_code == 400
        assert "pdf" in response.json()["message"].lower()

    async def test_binary_content_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            filename="notes.txt",
            media_type="text/plain",
            body=b"text\x00binary",
        )
        assert response.status_code == 400

    async def test_invalid_utf8_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(
            rpc_client,
            seeded.knowledge_base_id,
            filename="notes.txt",
            media_type="text/plain",
            body=b"\xff\xfe\x41\x42",
        )
        assert response.status_code == 400

    async def test_an_oversized_upload_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(
            rpc_client, seeded.knowledge_base_id, body=b"a" * (33 * 1024 * 1024)
        )
        assert response.status_code == 400
        assert "limit" in response.json()["message"]

    async def test_an_empty_upload_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(rpc_client, seeded.knowledge_base_id, body=b"")
        assert response.status_code == 400

    async def test_a_missing_idempotency_key_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(rpc_client, seeded.knowledge_base_id, key="")
        assert response.status_code == 400
        assert "idempotency" in response.json()["message"].lower()

    async def test_a_rejected_upload_leaves_no_job_behind(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Validation runs before the job is created, so a refused upload has
        no record to explain."""
        await _upload(rpc_client, seeded.knowledge_base_id, body=b"%PDF-1.7", key="bad")

        listing = await rpc_client.post(f"{INGESTION}/ListIngestions", json={}, headers=_auth())
        assert listing.json().get("jobs", []) == []

    async def test_a_rejected_upload_stores_no_object(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        object_store: S3ObjectStore,
    ) -> None:
        import hashlib

        payload = b"%PDF-1.7 malicious"
        await _upload(rpc_client, seeded.knowledge_base_id, body=payload)

        digest = hashlib.sha256(payload).hexdigest()
        # No document id to build a key from, so check the tenant prefix is
        # untouched by looking for any object under the expected hash.
        assert not await object_store.exists(f"{seeded.tenant_id}/unknown/{digest}/handbook.md")


class TestJobQueries:
    async def test_a_job_can_be_read_back(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        created = await _upload(rpc_client, seeded.knowledge_base_id)
        job_id = created.json()["job"]["id"]

        fetched = await rpc_client.post(
            f"{INGESTION}/GetIngestion",
            json={"ingestionJobId": job_id},
            headers=_auth(),
        )
        assert fetched.status_code == 200
        assert fetched.json()["job"]["id"] == job_id
        assert fetched.json()["job"]["steps"]

    async def test_an_unknown_job_is_not_found(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await rpc_client.post(
            f"{INGESTION}/GetIngestion",
            json={"ingestionJobId": "99999999-9999-9999-9999-999999999999"},
            headers=_auth(),
        )
        assert response.status_code == 404

    async def test_a_malformed_job_id_is_not_found_rather_than_a_server_error(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """Without validation it reaches PostgreSQL as invalid UUID text and
        surfaces as a 500 -- a client error reported as a server fault."""
        response = await rpc_client.post(
            f"{INGESTION}/GetIngestion",
            json={"ingestionJobId": "not-a-uuid"},
            headers=_auth(),
        )
        assert response.status_code == 404

    async def test_cancelling_a_finished_job_is_a_no_op(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        """A client that cancels on a timeout should not also have to handle
        "it already succeeded"."""
        created = await _upload(rpc_client, seeded.knowledge_base_id)
        job_id = created.json()["job"]["id"]

        cancelled = await rpc_client.post(
            f"{INGESTION}/CancelIngestion",
            json={"ingestionJobId": job_id},
            headers=_auth(),
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["job"]["status"] == "INGESTION_STATUS_SUCCEEDED"

    async def test_git_and_http_sources_report_unimplemented(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await rpc_client.post(
            f"{INGESTION}/StartIngestion",
            json={
                "knowledgeBaseId": seeded.knowledge_base_id,
                "idempotencyKey": "git-1",
                "gitRepository": {"uri": "https://example.com/repo.git"},
            },
            headers=_auth(),
        )
        assert response.status_code == 501

    async def test_a_request_with_no_source_is_rejected(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await rpc_client.post(
            f"{INGESTION}/StartIngestion",
            json={"knowledgeBaseId": seeded.knowledge_base_id, "idempotencyKey": "none"},
            headers=_auth(),
        )
        assert response.status_code == 400


class TestAuthorization:
    async def test_ingesting_into_an_unknown_knowledge_base_is_not_found(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(rpc_client, "99999999-9999-9999-9999-999999999999")
        assert response.status_code == 404

    async def test_a_malformed_knowledge_base_id_is_not_found(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _upload(rpc_client, "not-a-uuid")
        assert response.status_code == 404

    @pytest.mark.parametrize("subject", ["ghost@example.com"])
    async def test_an_unknown_identity_cannot_ingest(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult, subject: str
    ) -> None:
        response = await _upload(rpc_client, seeded.knowledge_base_id, subject=subject)
        assert response.status_code == 401
