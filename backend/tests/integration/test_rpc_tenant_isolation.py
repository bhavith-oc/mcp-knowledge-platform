"""Tenant isolation, over the RPC surface.

Phase 1 proved the database holds the line. These prove the line survives the
whole request path: authentication, the application service, the repository and
the Connect codec.

Two tenants, two users, one server. Every assertion is that a caller from one
organization cannot observe the other's existence through any RPC.
"""

from __future__ import annotations

import httpx
import psycopg
import pytest

from knowledge_platform.api.auth import DEV_ISSUER
from knowledge_platform.infrastructure.bootstrap import BootstrapResult
from knowledge_platform.infrastructure.config import Settings

KNOWLEDGE = "/knowledge.v1.KnowledgeService"


@pytest.fixture
def rival(rpc_settings: Settings, seeded: BootstrapResult) -> dict[str, str]:
    """A second organization with its own user, admin, and knowledge base.

    Created with raw SQL as the owner role, because the application deliberately
    provides no way for one tenant to create another.
    """
    with psycopg.connect(rpc_settings.database.dsn, autocommit=True) as conn:
        tenant = conn.execute(
            "INSERT INTO tenants (slug, display_name) VALUES ('globex', 'Globex') RETURNING id"
        ).fetchone()
        assert tenant is not None
        tenant_id = str(tenant[0])

        user = conn.execute(
            """
            INSERT INTO users (issuer, subject, email, display_name)
            VALUES (%s, 'rival@globex.example', 'rival@globex.example', 'Rival')
            RETURNING id
            """,
            (DEV_ISSUER,),
        ).fetchone()
        assert user is not None
        user_id = str(user[0])

        conn.execute(f"SET app.tenant_id = '{tenant_id}'")
        conn.execute(
            "INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, 'admin')",
            (tenant_id, user_id),
        )
        kb = conn.execute(
            """
            INSERT INTO knowledge_bases (tenant_id, slug, display_name)
            VALUES (%s, 'secrets', 'Globex Secrets')
            RETURNING id
            """,
            (tenant_id,),
        ).fetchone()
        assert kb is not None

    return {
        "tenant_id": tenant_id,
        "subject": "rival@globex.example",
        "knowledge_base_id": str(kb[0]),
    }


async def _call(
    client: httpx.AsyncClient, path: str, body: dict[str, object], subject: str
) -> httpx.Response:
    return await client.post(
        path,
        json=body,
        headers={
            "content-type": "application/json",
            "authorization": f"Bearer dev:{subject}",
        },
    )


class TestListing:
    async def test_listing_returns_only_the_callers_organization(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        mine = await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases", {}, seeded.subject)
        theirs = await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases", {}, rival["subject"])

        assert [b["slug"] for b in mine.json()["knowledgeBases"]] == ["handbook"]
        assert [b["slug"] for b in theirs.json()["knowledgeBases"]] == ["secrets"]

    async def test_each_caller_sees_only_their_own_tenant_id(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        response = await _call(rpc_client, f"{KNOWLEDGE}/ListKnowledgeBases", {}, rival["subject"])
        tenants = {b["tenantId"] for b in response.json()["knowledgeBases"]}
        assert tenants == {rival["tenant_id"]}
        assert seeded.tenant_id not in tenants


class TestDirectAccess:
    async def test_naming_another_tenants_knowledge_base_is_not_found(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Knowing the identifier must not be enough.

        Both callers are administrators of their own organization, so this is
        not a role check — it is the tenant boundary.
        """
        response = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListDocuments",
            {"knowledgeBaseId": rival["knowledge_base_id"]},
            seeded.subject,
        )
        assert response.status_code == 404

    async def test_the_error_does_not_reveal_that_the_resource_exists(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """A real identifier and a fabricated one must be indistinguishable.

        Otherwise a caller can enumerate which identifiers are real by watching
        which error comes back.
        """
        real = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListDocuments",
            {"knowledgeBaseId": rival["knowledge_base_id"]},
            seeded.subject,
        )
        fake = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListDocuments",
            {"knowledgeBaseId": "99999999-9999-9999-9999-999999999999"},
            seeded.subject,
        )

        assert real.status_code == fake.status_code == 404
        assert real.json()["code"] == fake.json()["code"]
        assert real.json()["message"] == fake.json()["message"]

    async def test_timing_of_the_two_errors_is_not_wildly_different(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Both paths reach the same lookup, so neither short-circuits earlier."""
        import time

        async def timed(kb_id: str) -> float:
            start = time.perf_counter()
            await _call(
                rpc_client,
                f"{KNOWLEDGE}/ListDocuments",
                {"knowledgeBaseId": kb_id},
                seeded.subject,
            )
            return time.perf_counter() - start

        real = await timed(rival["knowledge_base_id"])
        fake = await timed("99999999-9999-9999-9999-999999999999")

        # Deliberately loose: this catches a structural difference such as one
        # path skipping the database entirely, not microsecond variation.
        assert max(real, fake) < 10 * min(real, fake) + 0.05


class TestCursorIsolation:
    async def test_a_cursor_cannot_be_replayed_across_tenants(
        self,
        rpc_client: httpx.AsyncClient,
        rpc_settings: Settings,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Cursors are signed and carry the tenant they were issued for."""
        # Give the first tenant enough rows to produce a cursor.
        with psycopg.connect(rpc_settings.database.dsn, autocommit=True) as conn:
            conn.execute(f"SET app.tenant_id = '{seeded.tenant_id}'")
            for i in range(4):
                conn.execute(
                    """
                    INSERT INTO knowledge_bases (tenant_id, slug, display_name)
                    VALUES (%s, %s, %s)
                    """,
                    (seeded.tenant_id, f"extra-{i}", f"Extra {i}"),
                )

        first = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListKnowledgeBases",
            {"page": {"pageSize": 2}},
            seeded.subject,
        )
        token = first.json()["page"].get("nextPageToken")
        assert token, "expected a cursor for a partial page"

        replayed = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListKnowledgeBases",
            {"page": {"pageSize": 2, "pageToken": token}},
            rival["subject"],
        )
        assert replayed.status_code == 400
        assert replayed.json()["code"] == "invalid_argument"

    async def test_a_cursor_works_for_the_tenant_it_was_issued_to(
        self,
        rpc_client: httpx.AsyncClient,
        rpc_settings: Settings,
        seeded: BootstrapResult,
    ) -> None:
        with psycopg.connect(rpc_settings.database.dsn, autocommit=True) as conn:
            conn.execute(f"SET app.tenant_id = '{seeded.tenant_id}'")
            for i in range(4):
                conn.execute(
                    """
                    INSERT INTO knowledge_bases (tenant_id, slug, display_name)
                    VALUES (%s, %s, %s)
                    """,
                    (seeded.tenant_id, f"extra-{i}", f"Extra {i}"),
                )

        first = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListKnowledgeBases",
            {"page": {"pageSize": 2}},
            seeded.subject,
        )
        token = first.json()["page"]["nextPageToken"]

        second = await _call(
            rpc_client,
            f"{KNOWLEDGE}/ListKnowledgeBases",
            {"page": {"pageSize": 2, "pageToken": token}},
            seeded.subject,
        )
        assert second.status_code == 200

        first_ids = {b["id"] for b in first.json()["knowledgeBases"]}
        second_ids = {b["id"] for b in second.json()["knowledgeBases"]}
        assert first_ids.isdisjoint(second_ids)


class TestIngestionIsolation:
    """Ingestion must not become a way to reach across a tenant boundary."""

    async def test_cannot_ingest_into_another_tenants_knowledge_base(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Both callers are administrators of their own organization, so this
        is the tenant boundary rather than a role check."""
        import base64

        response = await rpc_client.post(
            "/knowledge.v1.IngestionService/StartIngestion",
            json={
                "knowledgeBaseId": rival["knowledge_base_id"],
                "idempotencyKey": "cross-tenant",
                "upload": {
                    "filename": "planted.md",
                    "mediaType": "text/markdown",
                    "content": base64.b64encode(b"# Planted").decode(),
                },
            },
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer dev:{seeded.subject}",
            },
        )
        assert response.status_code == 404

    async def test_deduplication_does_not_leak_across_tenants(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Otherwise uploading a file and being told it is a duplicate reveals
        that another organization holds those exact bytes -- an information
        leak through a feature that looks purely internal.
        """
        import base64

        shared = base64.b64encode(b"# Shared secret content\n").decode()

        async def upload(subject: str, kb: str, key: str) -> httpx.Response:
            return await rpc_client.post(
                "/knowledge.v1.IngestionService/StartIngestion",
                json={
                    "knowledgeBaseId": kb,
                    "idempotencyKey": key,
                    "upload": {
                        "filename": "shared.md",
                        "mediaType": "text/markdown",
                        "content": shared,
                    },
                },
                headers={
                    "content-type": "application/json",
                    "authorization": f"Bearer dev:{subject}",
                },
            )

        first = await upload(rival["subject"], rival["knowledge_base_id"], "rival-1")
        assert first.status_code == 200
        assert first.json()["job"]["status"] == "INGESTION_STATUS_SUCCEEDED"

        # The same bytes, uploaded by the other organization. It must ingest
        # normally rather than being reported as an existing duplicate.
        second = await upload(seeded.subject, seeded.knowledge_base_id, "acme-1")
        assert second.status_code == 200
        assert second.json()["job"]["status"] == "INGESTION_STATUS_SUCCEEDED"

    async def test_ingestion_jobs_are_invisible_across_tenants(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        import base64

        created = await rpc_client.post(
            "/knowledge.v1.IngestionService/StartIngestion",
            json={
                "knowledgeBaseId": rival["knowledge_base_id"],
                "idempotencyKey": "rival-job",
                "upload": {
                    "filename": "rival.md",
                    "mediaType": "text/markdown",
                    "content": base64.b64encode(b"# Rival").decode(),
                },
            },
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer dev:{rival['subject']}",
            },
        )
        job_id = created.json()["job"]["id"]

        fetched = await _call(
            rpc_client,
            "/knowledge.v1.IngestionService/GetIngestion",
            {"ingestionJobId": job_id},
            seeded.subject,
        )
        assert fetched.status_code == 404

        listing = await _call(
            rpc_client, "/knowledge.v1.IngestionService/ListIngestions", {}, seeded.subject
        )
        assert listing.json().get("jobs", []) == []

    async def test_document_content_is_invisible_across_tenants(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Object storage holds both tenants' bytes in one bucket, so the only
        thing standing between them is the key never being reachable."""
        import base64

        await rpc_client.post(
            "/knowledge.v1.IngestionService/StartIngestion",
            json={
                "knowledgeBaseId": rival["knowledge_base_id"],
                "idempotencyKey": "rival-doc",
                "upload": {
                    "filename": "secret.md",
                    "mediaType": "text/markdown",
                    "content": base64.b64encode(b"# Confidential\n\nDo not leak.").decode(),
                },
            },
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer dev:{rival['subject']}",
            },
        )

        rival_docs = await _call(rpc_client, f"{KNOWLEDGE}/ListDocuments", {}, rival["subject"])
        document_id = rival_docs.json()["documents"][0]["id"]

        stolen = await _call(
            rpc_client,
            f"{KNOWLEDGE}/GetDocument",
            {"documentId": document_id, "includeContent": True},
            seeded.subject,
        )
        assert stolen.status_code == 404
        assert "Confidential" not in stolen.text


class TestRetrievalIsolation:
    """Retrieval is the sharpest boundary in the system.

    The vector index has no equivalent of row-level security: any caller who
    can name a point can read it. Isolation there is a filter applied *inside*
    the query, so these tests exercise the one control that exists.

    Both callers are administrators of their own organization, so every failure
    below would be a tenant-boundary failure rather than a role check.
    """

    SECRET = b"""# Acquisition plan

## Project Nightingale

Globex will acquire Initech for four hundred million pounds in the third
quarter. The board approved the offer on Tuesday and the announcement is
embargoed until the deal closes.
"""

    async def _plant(self, rpc_client: httpx.AsyncClient, rival: dict[str, str]) -> None:
        """Ingest a document into the rival tenant, as the rival's own admin."""
        import base64

        response = await rpc_client.post(
            "/knowledge.v1.IngestionService/StartIngestion",
            json={
                "knowledgeBaseId": rival["knowledge_base_id"],
                "idempotencyKey": "rival-secret",
                "upload": {
                    "filename": "acquisition.md",
                    "mediaType": "text/markdown",
                    "content": base64.b64encode(self.SECRET).decode(),
                },
            },
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer dev:{rival['subject']}",
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["job"]["status"] == "INGESTION_STATUS_SUCCEEDED"

    async def _search(
        self, rpc_client: httpx.AsyncClient, subject: str, query: str, **extra: object
    ) -> httpx.Response:
        return await rpc_client.post(
            "/knowledge.v1.KnowledgeService/Search",
            json={"query": query, "limit": 10, **extra},
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer dev:{subject}",
            },
        )

    async def test_another_tenants_content_is_never_retrieved(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """The query is written to match the rival's document as closely as possible."""
        await self._plant(rpc_client, rival)

        response = await self._search(
            rpc_client, seeded.subject, "acquisition of Initech for four hundred million"
        )
        assert response.status_code == 200
        assert response.json().get("results", []) == []

    async def test_the_owner_can_retrieve_it(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """The negative test above is only meaningful if the positive one passes.

        Without this, an isolation test would also pass against a search that
        is simply broken for everyone.
        """
        await self._plant(rpc_client, rival)

        response = await self._search(
            rpc_client, rival["subject"], "acquisition of Initech for four hundred million"
        )
        results = response.json()["results"]
        assert results
        assert results[0]["chunk"]["location"]["path"] == "acquisition.md"

    async def test_naming_another_tenants_knowledge_base_is_not_found(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """Not-found rather than forbidden, so the filter is not an existence oracle."""
        await self._plant(rpc_client, rival)

        response = await self._search(
            rpc_client,
            seeded.subject,
            "acquisition",
            filter={"knowledgeBaseIds": [rival["knowledge_base_id"]]},
        )
        assert response.status_code == 404

    async def test_naming_another_tenants_document_returns_nothing(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """A document id is a filter value, so it narrows to nothing rather than raising.

        The tenant predicate is still applied inside the index, so combining a
        foreign document id with a matching query yields no points at all --
        the filter cannot widen scope, only narrow it.
        """
        await self._plant(rpc_client, rival)

        listing = await rpc_client.post(
            "/knowledge.v1.KnowledgeService/ListDocuments",
            json={},
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer dev:{rival['subject']}",
            },
        )
        rival_document = listing.json()["documents"][0]["id"]

        response = await self._search(
            rpc_client,
            seeded.subject,
            "acquisition of Initech",
            filter={"documentIds": [rival_document]},
        )
        assert response.status_code == 200
        assert response.json().get("results", []) == []

    async def test_a_trace_never_reveals_another_tenants_candidates(
        self,
        rpc_client: httpx.AsyncClient,
        seeded: BootstrapResult,
        rival: dict[str, str],
    ) -> None:
        """The trace is the most revealing thing the API returns.

        It carries every candidate the pipeline considered, which is exactly
        the shape of a leak if the tenant filter were applied after scoring
        rather than inside the query.
        """
        await self._plant(rpc_client, rival)

        response = await self._search(
            rpc_client,
            seeded.subject,
            "acquisition of Initech for four hundred million",
            includeTrace=True,
        )
        body = response.text
        assert "Nightingale" not in body
        assert "Initech" not in body.replace("acquisition of Initech for four hundred million", "")

        for stage in response.json()["trace"]["stages"]:
            assert stage.get("candidates", []) == []
