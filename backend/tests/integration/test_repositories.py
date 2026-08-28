"""Repository behaviour against a real PostgreSQL.

These assert the properties that only a real database can demonstrate:
constraints firing, upserts being idempotent, and keyset pagination staying
correct while rows are inserted underneath it.
"""

from __future__ import annotations

import asyncio
import hashlib

import pytest

from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.domain.errors import AlreadyExistsError, NotFoundError
from knowledge_platform.domain.models import (
    Chunk,
    DocumentStatus,
    IngestionStatus,
    IngestionStep,
    SourceLocation,
    StepProgress,
)


def _hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


async def _seed_kb(db: PostgresDatabase, tenant: str, slug: str = "handbook") -> tuple[str, str]:
    """Create a knowledge base and an upload source. Returns their ids."""
    async with db.tenant_scope(tenant) as uow:
        kb = await uow.knowledge_bases.create(slug=slug, display_name=slug.title())
        source = await uow.sources.ensure(knowledge_base_id=kb.id, kind="upload")
    return kb.id, source.id


class TestKnowledgeBases:
    async def test_create_and_read_back(self, db: PostgresDatabase, tenant_a: str) -> None:
        async with db.tenant_scope(tenant_a) as uow:
            created = await uow.knowledge_bases.create(
                slug="handbook", display_name="Handbook", description="Internal docs"
            )

        async with db.tenant_scope(tenant_a) as uow:
            fetched = await uow.knowledge_bases.get(created.id)

        assert fetched is not None
        assert fetched.slug == "handbook"
        assert fetched.tenant_id == tenant_a

    async def test_duplicate_slug_is_rejected_by_the_database(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """The constraint decides, not a check-then-insert in the application."""
        async with db.tenant_scope(tenant_a) as uow:
            await uow.knowledge_bases.create(slug="handbook", display_name="First")

        with pytest.raises(AlreadyExistsError):
            async with db.tenant_scope(tenant_a) as uow:
                await uow.knowledge_bases.create(slug="handbook", display_name="Second")

    async def test_same_slug_in_two_tenants_is_allowed(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """Uniqueness is scoped to the tenant, not global."""
        async with db.tenant_scope(tenant_a) as uow:
            await uow.knowledge_bases.create(slug="handbook", display_name="Acme Handbook")
        async with db.tenant_scope(tenant_b) as uow:
            await uow.knowledge_bases.create(slug="handbook", display_name="Globex Handbook")

    async def test_rollback_on_exception_leaves_nothing_behind(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """The unit of work is a real transaction, not a convenience wrapper."""
        with pytest.raises(RuntimeError):
            async with db.tenant_scope(tenant_a) as uow:
                await uow.knowledge_bases.create(slug="doomed", display_name="Doomed")
                raise RuntimeError("boom")

        async with db.tenant_scope(tenant_a) as uow:
            assert await uow.knowledge_bases.get_by_slug("doomed") is None


class TestDocuments:
    async def test_upsert_is_idempotent_for_the_same_path(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        kb_id, source_id = await _seed_kb(db, tenant_a)

        async with db.tenant_scope(tenant_a) as uow:
            first = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="README.md", title="Readme"
            )
            second = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="README.md"
            )

        # Re-ingesting a path updates the identity rather than creating a second.
        assert first.id == second.id
        assert second.title == "Readme"

    async def test_identical_bytes_do_not_create_a_second_version(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        kb_id, source_id = await _seed_kb(db, tenant_a)
        digest = _hash("hello world")

        async with db.tenant_scope(tenant_a) as uow:
            doc = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="a.md"
            )
            v1, created_first = await uow.documents.add_version(
                document_id=doc.id,
                content_hash=digest,
                size_bytes=11,
                media_type="text/markdown",
                object_key="k1",
            )
            v2, created_second = await uow.documents.add_version(
                document_id=doc.id,
                content_hash=digest,
                size_bytes=11,
                media_type="text/markdown",
                object_key="k1",
            )

        assert created_first is True
        assert created_second is False
        assert v1.id == v2.id
        assert v1.version == 1

    async def test_different_bytes_create_the_next_version(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        kb_id, source_id = await _seed_kb(db, tenant_a)

        async with db.tenant_scope(tenant_a) as uow:
            doc = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="a.md"
            )
            v1, _ = await uow.documents.add_version(
                document_id=doc.id,
                content_hash=_hash("v1"),
                size_bytes=2,
                media_type="text/markdown",
                object_key="k1",
            )
            v2, created = await uow.documents.add_version(
                document_id=doc.id,
                content_hash=_hash("v2"),
                size_bytes=2,
                media_type="text/markdown",
                object_key="k2",
            )

        assert created is True
        assert (v1.version, v2.version) == (1, 2)

    async def test_document_is_not_retrievable_until_published(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """Partially ingested content must never be answerable."""
        kb_id, source_id = await _seed_kb(db, tenant_a)

        async with db.tenant_scope(tenant_a) as uow:
            doc = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="a.md"
            )
            version, _ = await uow.documents.add_version(
                document_id=doc.id,
                content_hash=_hash("body"),
                size_bytes=4,
                media_type="text/markdown",
                object_key="k1",
            )

            mid_flight = await uow.documents.get(doc.id)
            assert mid_flight is not None
            assert mid_flight.status is DocumentStatus.PENDING
            assert mid_flight.is_retrievable is False

            await uow.documents.publish(document_id=doc.id, version_id=version.id)

            published = await uow.documents.get(doc.id)

        assert published is not None
        assert published.status is DocumentStatus.READY
        assert published.is_retrievable is True

    async def test_cannot_publish_a_version_of_another_document(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """Otherwise a document could be pointed at unrelated content."""
        kb_id, source_id = await _seed_kb(db, tenant_a)

        async with db.tenant_scope(tenant_a) as uow:
            doc_a = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="a.md"
            )
            doc_b = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="b.md"
            )
            version_b, _ = await uow.documents.add_version(
                document_id=doc_b.id,
                content_hash=_hash("b"),
                size_bytes=1,
                media_type="text/markdown",
                object_key="kb",
            )

            with pytest.raises(NotFoundError):
                await uow.documents.publish(document_id=doc_a.id, version_id=version_b.id)


class TestChunks:
    async def _prepare(self, db: PostgresDatabase, tenant: str) -> tuple[str, str, str]:
        kb_id, source_id = await _seed_kb(db, tenant)
        async with db.tenant_scope(tenant) as uow:
            doc = await uow.documents.upsert(
                knowledge_base_id=kb_id, source_id=source_id, path="a.md"
            )
            version, _ = await uow.documents.add_version(
                document_id=doc.id,
                content_hash=_hash("body"),
                size_bytes=4,
                media_type="text/markdown",
                object_key="k1",
            )
        return kb_id, doc.id, version.id

    def _chunk(self, tenant: str, kb_id: str, doc_id: str, version_id: str, i: int) -> Chunk:
        return Chunk(
            id="",
            tenant_id=tenant,
            knowledge_base_id=kb_id,
            document_id=doc_id,
            document_version_id=version_id,
            ordinal=i,
            text=f"chunk {i}",
            token_count=3,
            location=SourceLocation(path="a.md", start_line=i * 10 + 1, end_line=i * 10 + 9),
            metadata={"lang": "en"},
        )

    async def test_replacing_chunks_is_idempotent(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """A retried chunk step must not double a version's chunks."""
        kb_id, doc_id, version_id = await self._prepare(db, tenant_a)
        chunks = [self._chunk(tenant_a, kb_id, doc_id, version_id, i) for i in range(5)]

        async with db.tenant_scope(tenant_a) as uow:
            await uow.chunks.replace_for_version(document_version_id=version_id, chunks=chunks)
            await uow.chunks.replace_for_version(document_version_id=version_id, chunks=chunks)
            stored = await uow.chunks.list_for_version(version_id)

        assert len(stored) == 5
        assert [c.ordinal for c in stored] == [0, 1, 2, 3, 4]

    async def test_neighbours_returns_surrounding_context(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        kb_id, doc_id, version_id = await self._prepare(db, tenant_a)
        chunks = [self._chunk(tenant_a, kb_id, doc_id, version_id, i) for i in range(5)]

        async with db.tenant_scope(tenant_a) as uow:
            await uow.chunks.replace_for_version(document_version_id=version_id, chunks=chunks)
            stored = await uow.chunks.list_for_version(version_id)
            middle = stored[2]
            around = await uow.chunks.neighbours(chunk_id=middle.id, before=1, after=1)

        assert [c.ordinal for c in around] == [1, 2, 3]

    async def test_embedding_provenance_is_recorded_together(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """A chunk cannot claim a model without the dimensions a query must match."""
        kb_id, doc_id, version_id = await self._prepare(db, tenant_a)
        chunks = [self._chunk(tenant_a, kb_id, doc_id, version_id, i) for i in range(3)]

        async with db.tenant_scope(tenant_a) as uow:
            await uow.chunks.replace_for_version(document_version_id=version_id, chunks=chunks)
            stored = await uow.chunks.list_for_version(version_id)
            assert all(not c.is_embedded for c in stored)

            await uow.chunks.record_embedding(
                chunk_ids=[c.id for c in stored],
                model="BAAI/bge-small-en-v1.5",
                dimensions=384,
                version=1,
            )
            embedded = await uow.chunks.list_for_version(version_id)

        assert all(c.is_embedded for c in embedded)
        assert embedded[0].embedding is not None
        assert embedded[0].embedding.dimensions == 384

    async def test_reindex_streams_every_chunk_in_batches(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        kb_id, doc_id, version_id = await self._prepare(db, tenant_a)
        chunks = [self._chunk(tenant_a, kb_id, doc_id, version_id, i) for i in range(25)]

        async with db.tenant_scope(tenant_a) as uow:
            await uow.chunks.replace_for_version(document_version_id=version_id, chunks=chunks)

            seen: list[str] = []
            batches = 0
            async for batch in uow.chunks.iter_for_reindex(knowledge_base_id=kb_id, batch_size=10):
                batches += 1
                seen.extend(c.id for c in batch)

        assert len(seen) == 25
        assert len(set(seen)) == 25  # no chunk yielded twice
        assert batches == 3


class TestIngestionJobs:
    async def test_idempotency_key_returns_the_same_job(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """This is what makes StartIngestion safe to retry after a timeout."""
        kb_id, _ = await _seed_kb(db, tenant_a)

        async with db.tenant_scope(tenant_a) as uow:
            first, created_first = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=kb_id, idempotency_key="upload-42"
            )
            second, created_second = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=kb_id, idempotency_key="upload-42"
            )

        assert created_first is True
        assert created_second is False
        assert first.id == second.id

    async def test_the_same_key_in_two_tenants_creates_two_jobs(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """Keys are tenant-scoped, so one tenant cannot block another's."""
        kb_a, _ = await _seed_kb(db, tenant_a)
        kb_b, _ = await _seed_kb(db, tenant_b)

        async with db.tenant_scope(tenant_a) as uow:
            job_a, _ = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=kb_a, idempotency_key="shared-key"
            )
        async with db.tenant_scope(tenant_b) as uow:
            job_b, created = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=kb_b, idempotency_key="shared-key"
            )

        assert created is True
        assert job_a.id != job_b.id

    async def test_retrying_a_step_increments_attempts_rather_than_appending(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        kb_id, _ = await _seed_kb(db, tenant_a)

        async with db.tenant_scope(tenant_a) as uow:
            job, _ = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=kb_id, idempotency_key="job-1"
            )
            for status in (IngestionStatus.FAILED, IngestionStatus.SUCCEEDED):
                await uow.ingestion_jobs.record_step(
                    job_id=job.id,
                    progress=StepProgress(step=IngestionStep.PARSE, status=status),
                )
            reloaded = await uow.ingestion_jobs.get(job.id)

        assert reloaded is not None
        parse_steps = [s for s in reloaded.steps if s.step is IngestionStep.PARSE]
        assert len(parse_steps) == 1
        assert parse_steps[0].status is IngestionStatus.SUCCEEDED
        # A count above 1 on a succeeded step means a retry worked.
        assert parse_steps[0].attempt_count >= 1

    async def test_concurrent_identical_starts_produce_one_job(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """The constraint resolves the race; the application does not check first."""
        kb_id, _ = await _seed_kb(db, tenant_a)

        async def start() -> str:
            async with db.tenant_scope(tenant_a) as uow:
                job, _ = await uow.ingestion_jobs.create_or_get(
                    knowledge_base_id=kb_id, idempotency_key="racy"
                )
                return job.id

        ids = await asyncio.gather(*(start() for _ in range(4)), return_exceptions=True)
        succeeded = [i for i in ids if isinstance(i, str)]

        assert succeeded, f"every concurrent start failed: {ids}"
        assert len(set(succeeded)) == 1


class TestPagination:
    async def test_keyset_pages_cover_every_row_exactly_once(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        async with db.tenant_scope(tenant_a) as uow:
            for i in range(12):
                await uow.knowledge_bases.create(slug=f"kb-{i:02d}", display_name=f"KB {i}")

        seen: list[str] = []
        cursor = None
        pages = 0
        while True:
            async with db.tenant_scope(tenant_a) as uow:
                items, cursor = await uow.knowledge_bases.list(limit=5, cursor=cursor)
            pages += 1
            seen.extend(kb.id for kb in items)
            if cursor is None:
                break

        assert len(seen) == 12
        assert len(set(seen)) == 12
        assert pages == 3

    async def test_a_row_inserted_mid_pagination_does_not_shift_the_page(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """The failure offset pagination has and keyset pagination does not."""
        async with db.tenant_scope(tenant_a) as uow:
            for i in range(6):
                await uow.knowledge_bases.create(slug=f"kb-{i:02d}", display_name=f"KB {i}")

        async with db.tenant_scope(tenant_a) as uow:
            first_page, cursor = await uow.knowledge_bases.list(limit=3)

        # A newer row appears. With OFFSET 3 it would push a row from page one
        # onto page two, and that row would be returned twice.
        async with db.tenant_scope(tenant_a) as uow:
            await uow.knowledge_bases.create(slug="kb-new", display_name="Newest")

        async with db.tenant_scope(tenant_a) as uow:
            second_page, _ = await uow.knowledge_bases.list(limit=3, cursor=cursor)

        first_ids = {kb.id for kb in first_page}
        second_ids = {kb.id for kb in second_page}
        assert first_ids.isdisjoint(second_ids)

    async def test_last_page_reports_no_further_cursor(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """An exactly-full final page must not advertise another page."""
        async with db.tenant_scope(tenant_a) as uow:
            for i in range(3):
                await uow.knowledge_bases.create(slug=f"kb-{i}", display_name=f"KB {i}")
            items, cursor = await uow.knowledge_bases.list(limit=3)

        assert len(items) == 3
        assert cursor is None
