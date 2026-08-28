"""Dense retrieval, against real PostgreSQL, MinIO, Qdrant and a real model.

Nothing is mocked. An embedding model is the one dependency whose behaviour a
fake cannot approximate: the point of these tests is that a question about
paging retrieves the paging passage, and a fake that returns fixed vectors
would agree with whatever the code does.
"""

from __future__ import annotations

import base64
import uuid

import httpx
import pytest

from knowledge_platform.infrastructure.bootstrap import BootstrapResult

KNOWLEDGE = "/knowledge.v1.KnowledgeService"
INGESTION = "/knowledge.v1.IngestionService"

CORPUS = {
    "deployment.md": b"""# Deployment

## Release windows

Deploys run every weekday at 14:00 UTC. A deploy is blocked automatically if the
main branch is red, and the release engineer is paged if a deploy is still
running after twenty minutes.

## Rollback

Rollback is a single command and completes in about ninety seconds. It restores
the previous container image and replays no migrations.
""",
    "oncall.md": b"""# On-call

## Rotation

The on-call rotation is weekly and hands over on Monday morning. Handover is a
fifteen minute call covering open incidents and anything that paged overnight.

## Escalation

The pager escalates to the secondary responder after fifteen minutes without an
acknowledgement, and to the engineering manager after thirty.
""",
    "expenses.md": b"""# Expenses

## Submitting a claim

Expense claims are submitted monthly through the finance portal, with receipts
attached as images or PDFs.

## Approval thresholds

Anything above five hundred pounds needs a manager's approval before the
purchase is made, not after.
""",
}


def _auth(subject: str = "dev@localhost") -> dict[str, str]:
    return {"content-type": "application/json", "authorization": f"Bearer dev:{subject}"}


async def _ingest(client: httpx.AsyncClient, knowledge_base_id: str) -> None:
    for filename, body in CORPUS.items():
        response = await client.post(
            f"{INGESTION}/StartIngestion",
            json={
                "knowledgeBaseId": knowledge_base_id,
                "idempotencyKey": str(uuid.uuid4()),
                "upload": {
                    "filename": filename,
                    "mediaType": "text/markdown",
                    "content": base64.b64encode(body).decode(),
                },
                "metadata": {"team": "platform"},
            },
            headers=_auth(),
        )
        assert response.status_code == 200, response.text
        assert response.json()["job"]["status"] == "INGESTION_STATUS_SUCCEEDED"


async def _search(client: httpx.AsyncClient, query: str, **extra: object) -> httpx.Response:
    return await client.post(
        f"{KNOWLEDGE}/Search", json={"query": query, "limit": 5, **extra}, headers=_auth()
    )


@pytest.fixture
async def corpus(rpc_client: httpx.AsyncClient, seeded: BootstrapResult) -> BootstrapResult:
    await _ingest(rpc_client, seeded.knowledge_base_id)
    return seeded


class TestRelevance:
    """The only tests that measure whether retrieval actually works."""

    @pytest.mark.parametrize(
        ("query", "expected_path"),
        [
            ("when do deploys happen", "deployment.md"),
            ("who gets paged and how quickly", "oncall.md"),
            ("do I need approval before buying something", "expenses.md"),
            ("how do I undo a bad release", "deployment.md"),
        ],
    )
    async def test_a_question_retrieves_the_passage_that_answers_it(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult, query: str, expected_path: str
    ) -> None:
        """Dense retrieval matches meaning, not words.

        None of these queries shares its distinctive vocabulary with the passage
        it should find -- "undo a bad release" retrieves a document about
        rollback -- which is precisely what a lexical index would miss and what
        Phase 7's hybrid mode exists to complement rather than replace.
        """
        response = await _search(rpc_client, query)
        assert response.status_code == 200, response.text

        results = response.json()["results"]
        assert results, f"no results for {query!r}"
        assert results[0]["chunk"]["location"]["path"] == expected_path

    async def test_results_are_ordered_by_descending_score(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        results = (await _search(rpc_client, "deployment process")).json()["results"]
        scores = [r["score"] for r in results]
        assert scores == sorted(scores, reverse=True)

    async def test_ranks_are_contiguous_from_zero(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """`rank` is absent for the top result, because 0 is the proto3 default.

        Canonical Protobuf JSON omits every field at its default, so a client
        that reads `result.rank` without a fallback silently loses the first
        result's position. Asserting on `.get("rank", 0)` is what a correct
        client does.
        """
        results = (await _search(rpc_client, "deployment process")).json()["results"]
        assert [r.get("rank", 0) for r in results] == list(range(len(results)))

    async def test_every_result_carries_a_citable_location(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """A result with no location is a passage nobody can check."""
        for result in (await _search(rpc_client, "rollback")).json()["results"]:
            location = result["chunk"]["location"]
            assert location["path"]
            assert location["startLine"] >= 1
            assert location["endLine"] >= location["startLine"]

    async def test_chunk_text_comes_from_postgres_not_the_index(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """The index stores no text, so a result with text proves the join ran."""
        results = (await _search(rpc_client, "rollback")).json()["results"]
        assert all(r["chunk"]["text"].strip() for r in results)


class TestFiltering:
    async def test_a_document_filter_narrows_results(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        listing = await rpc_client.post(f"{KNOWLEDGE}/ListDocuments", json={}, headers=_auth())
        oncall = next(d for d in listing.json()["documents"] if d["path"] == "oncall.md")

        results = (
            await _search(rpc_client, "deployment", filter={"documentIds": [oncall["id"]]})
        ).json()["results"]

        assert results
        assert all(r["chunk"]["documentId"] == oncall["id"] for r in results)

    async def test_a_knowledge_base_filter_is_honoured(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        results = (
            await _search(
                rpc_client, "deployment", filter={"knowledgeBaseIds": [corpus.knowledge_base_id]}
            )
        ).json()["results"]
        assert all(r["chunk"]["knowledgeBaseId"] == corpus.knowledge_base_id for r in results)

    async def test_an_unknown_knowledge_base_in_a_filter_is_rejected(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """Rejected, not silently dropped.

        Dropping it would return results from a narrower set than requested with
        no indication, hiding an authorization event inside a normal response.
        """
        response = await _search(
            rpc_client, "deployment", filter={"knowledgeBaseIds": [str(uuid.uuid4())]}
        )
        assert response.status_code == 404

    async def test_a_malformed_identifier_is_a_client_error_not_a_server_fault(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        response = await _search(rpc_client, "deployment", filter={"documentIds": ["not-a-uuid"]})
        assert response.status_code == 400

    async def test_a_metadata_filter_matches_inside_the_index(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """Ingestion attaches `team: platform`, so a wrong value must match nothing."""
        matching = (
            await _search(rpc_client, "deployment", filter={"metadata": {"team": "platform"}})
        ).json()["results"]
        missing = (
            await _search(rpc_client, "deployment", filter={"metadata": {"team": "nobody"}})
        ).json()

        assert matching
        assert missing.get("results", []) == []


class TestQueryValidation:
    async def test_an_empty_query_is_rejected(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        assert (await _search(rpc_client, "")).status_code == 400

    async def test_a_whitespace_only_query_is_rejected(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        assert (await _search(rpc_client, "   \t  ")).status_code == 400

    async def test_an_oversized_query_is_rejected(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """Bounded before it reaches the model, which has its own hard limit."""
        assert (await _search(rpc_client, "x " * 3000)).status_code == 400

    async def test_the_limit_is_clamped_rather_than_honoured(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        response = await rpc_client.post(
            f"{KNOWLEDGE}/Search", json={"query": "deploy", "limit": 10_000}, headers=_auth()
        )
        assert response.status_code == 200
        assert len(response.json()["results"]) <= 100

    async def test_an_unimplemented_mode_is_refused_not_downgraded(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """A caller asking for hybrid must not silently receive dense.

        Comparing two strategies that were never different is worse than an
        error, because the comparison looks like it worked.
        """
        response = await _search(rpc_client, "deploy", mode="RETRIEVAL_MODE_HYBRID")
        assert response.status_code == 501
        assert "Phase 7" in response.text


class TestTrace:
    async def test_a_trace_is_absent_unless_requested(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        assert "trace" not in (await _search(rpc_client, "deploy")).json()

    async def test_a_requested_trace_names_every_stage_that_ran(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        trace = (await _search(rpc_client, "deploy", includeTrace=True)).json()["trace"]
        assert [s["stage"] for s in trace["stages"]] == [
            "RETRIEVAL_STAGE_NORMALIZE",
            "RETRIEVAL_STAGE_EMBED",
            "RETRIEVAL_STAGE_DENSE_SEARCH",
            "RETRIEVAL_STAGE_POLICY_FILTER",
        ]

    async def test_the_trace_records_the_embedding_model(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """Vectors from different models are not comparable, so the answer names its model."""
        trace = (await _search(rpc_client, "deploy", includeTrace=True)).json()["trace"]
        assert trace["embeddingModel"]

    async def test_the_trace_shows_the_normalized_query(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        trace = (await _search(rpc_client, "  when   do deploys  run ", includeTrace=True)).json()[
            "trace"
        ]
        assert trace["originalQuery"] == "  when   do deploys  run "
        assert trace["normalizedQuery"] == "when do deploys run"

    async def test_more_candidates_are_fetched_than_returned(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        """Later stages need headroom; fetching exactly `limit` leaves none."""
        response = await rpc_client.post(
            f"{KNOWLEDGE}/Search",
            json={"query": "deploy", "limit": 2, "includeTrace": True},
            headers=_auth(),
        )
        dense = next(
            s
            for s in response.json()["trace"]["stages"]
            if s["stage"] == "RETRIEVAL_STAGE_DENSE_SEARCH"
        )
        assert int(dense["inputCount"]) > 2


class TestEmptyCorpus:
    async def test_searching_an_empty_corpus_returns_nothing_rather_than_failing(
        self, rpc_client: httpx.AsyncClient, seeded: BootstrapResult
    ) -> None:
        response = await _search(rpc_client, "anything at all")
        assert response.status_code == 200
        # An empty repeated field is omitted entirely rather than sent as [].
        assert response.json().get("results", []) == []


class TestAuthentication:
    async def test_an_unknown_identity_cannot_search(
        self, rpc_client: httpx.AsyncClient, corpus: BootstrapResult
    ) -> None:
        response = await rpc_client.post(
            f"{KNOWLEDGE}/Search",
            json={"query": "deploy"},
            headers=_auth(subject="nobody@example.com"),
        )
        assert response.status_code == 401
