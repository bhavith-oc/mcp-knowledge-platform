"""Tenant isolation. The highest-value tests in the project.

A regression here is a data breach, not a bug. These never get skipped and
never get marked flaky.

They connect as the least-privilege `knowledge_app` role, which matters: the
owner role is a superuser, and superusers bypass row-level security entirely.
An isolation test run as the owner would pass while proving nothing -- which is
exactly what happened the first time this schema was checked by hand.
"""

from __future__ import annotations

import hashlib

import psycopg
import pytest

from knowledge_platform.adapters.postgres import PostgresDatabase


async def _seed_tenant(db: PostgresDatabase, tenant: str, slug: str) -> dict[str, str]:
    """Give a tenant a knowledge base, a source, a document and a version."""
    async with db.tenant_scope(tenant) as uow:
        kb = await uow.knowledge_bases.create(slug=slug, display_name=slug.title())
        source = await uow.sources.ensure(knowledge_base_id=kb.id, kind="upload")
        doc = await uow.documents.upsert(
            knowledge_base_id=kb.id, source_id=source.id, path="secret.md", title="Secret"
        )
        version, _ = await uow.documents.add_version(
            document_id=doc.id,
            content_hash=hashlib.sha256(slug.encode()).hexdigest(),
            size_bytes=10,
            media_type="text/markdown",
            object_key=f"{tenant}/secret.md",
        )
        await uow.documents.publish(document_id=doc.id, version_id=version.id)
    return {"kb": kb.id, "source": source.id, "document": doc.id, "version": version.id}


class TestCrossTenantReads:
    async def test_listing_never_returns_another_tenants_knowledge_bases(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        await _seed_tenant(db, tenant_a, "acme-docs")
        await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            visible, _ = await uow.knowledge_bases.list(limit=100)

        assert [kb.slug for kb in visible] == ["acme-docs"]

    async def test_fetching_another_tenants_knowledge_base_by_id_returns_nothing(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """Knowing the identifier must not be enough."""
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            assert await uow.knowledge_bases.get(b["kb"]) is None

    async def test_fetching_another_tenants_document_by_id_returns_nothing(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            assert await uow.documents.get(b["document"]) is None

    async def test_fetching_another_tenants_version_returns_nothing(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            assert await uow.documents.get_version(b["version"]) is None

    async def test_document_listing_is_scoped_even_with_an_explicit_kb_filter(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """Passing another tenant's knowledge base id must yield nothing."""
        await _seed_tenant(db, tenant_a, "acme-docs")
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            documents, _ = await uow.documents.list(limit=100, knowledge_base_id=b["kb"])

        assert documents == []

    async def test_content_hash_lookup_does_not_cross_tenants(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """Deduplication must not become an oracle for another tenant's content.

        Otherwise uploading a file and observing 'duplicate' would reveal that
        another organization holds those exact bytes.
        """
        shared_hash = hashlib.sha256(b"identical bytes").hexdigest()

        async with db.tenant_scope(tenant_b) as uow:
            kb = await uow.knowledge_bases.create(slug="globex-docs", display_name="Globex")
            source = await uow.sources.ensure(knowledge_base_id=kb.id, kind="upload")
            doc = await uow.documents.upsert(
                knowledge_base_id=kb.id, source_id=source.id, path="shared.md"
            )
            await uow.documents.add_version(
                document_id=doc.id,
                content_hash=shared_hash,
                size_bytes=15,
                media_type="text/markdown",
                object_key="b/shared.md",
            )

        async with db.tenant_scope(tenant_a) as uow:
            kb_a = await uow.knowledge_bases.create(slug="acme-docs", display_name="Acme")
            found = await uow.documents.find_by_content_hash(
                knowledge_base_id=kb_a.id, content_hash=shared_hash
            )

        assert found == []

    async def test_chunks_are_invisible_across_tenants(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            assert await uow.chunks.list_for_version(b["version"]) == []

    async def test_ingestion_jobs_are_invisible_across_tenants(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_b) as uow:
            job, _ = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=b["kb"], idempotency_key="b-job"
            )

        async with db.tenant_scope(tenant_a) as uow:
            assert await uow.ingestion_jobs.get(job.id) is None
            jobs, _ = await uow.ingestion_jobs.list(limit=100)

        assert jobs == []


class TestCrossTenantWrites:
    async def test_cannot_publish_another_tenants_version(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        from knowledge_platform.domain.errors import NotFoundError

        a = await _seed_tenant(db, tenant_a, "acme-docs")
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            with pytest.raises(NotFoundError):
                await uow.documents.publish(document_id=a["document"], version_id=b["version"])

    async def test_cannot_attach_another_tenants_document_to_a_job(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        a = await _seed_tenant(db, tenant_a, "acme-docs")
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            job, _ = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=a["kb"], idempotency_key="a-job"
            )
            # Rejected by the composite foreign key added in migration 0007.
            # With a single-column key the reference would resolve, because
            # referential integrity checks ignore row-level security -- which
            # is exactly the hole this test found.
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                await uow.ingestion_jobs.attach_document(job_id=job.id, document_id=b["document"])


class TestDatabaseLevelEnforcement:
    """Row-level security holds even when the application's filter is bypassed.

    These issue raw SQL with no tenant predicate at all. If the application
    layer were the only defence, every one of them would leak.
    """

    async def test_raw_query_without_a_tenant_predicate_sees_only_the_scoped_tenant(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        await _seed_tenant(db, tenant_a, "acme-docs")
        await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            rows = await (
                await uow.knowledge_bases._conn.execute("SELECT slug FROM knowledge_bases")
            ).fetchall()

        assert [r["slug"] for r in rows] == ["acme-docs"]

    async def test_an_unscoped_connection_sees_nothing_at_all(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """The policies fail closed: no scope means no rows, never all rows."""
        await _seed_tenant(db, tenant_a, "acme-docs")
        await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.unscoped() as conn:
            for table in ("knowledge_bases", "documents", "document_versions", "chunks"):
                row = await (
                    await conn.execute(f"SELECT count(*) AS n FROM {table}")  # noqa: S608
                ).fetchone()
                assert row is not None
                assert row["n"] == 0, f"{table} leaked to an unscoped connection"

    async def test_a_raw_cross_tenant_insert_is_rejected(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """WITH CHECK stops a scoped transaction writing for another tenant."""
        async with db.tenant_scope(tenant_a) as uow:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await uow.knowledge_bases._conn.execute(
                    """
                    INSERT INTO knowledge_bases (tenant_id, slug, display_name)
                    VALUES (%s, 'sneaky', 'Should Not Work')
                    """,
                    (tenant_b,),
                )

    async def test_a_raw_cross_tenant_update_affects_no_rows(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            result = await uow.knowledge_bases._conn.execute(
                "UPDATE knowledge_bases SET display_name = 'Owned' WHERE id = %s",
                (b["kb"],),
            )
            assert result.rowcount == 0

        async with db.tenant_scope(tenant_b) as uow:
            kb = await uow.knowledge_bases.get(b["kb"])

        assert kb is not None
        assert kb.display_name == "Globex-Docs"

    async def test_a_raw_cross_tenant_delete_affects_no_rows(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        b = await _seed_tenant(db, tenant_b, "globex-docs")

        async with db.tenant_scope(tenant_a) as uow:
            result = await uow.knowledge_bases._conn.execute(
                "DELETE FROM knowledge_bases WHERE id = %s", (b["kb"],)
            )
            assert result.rowcount == 0

        async with db.tenant_scope(tenant_b) as uow:
            assert await uow.knowledge_bases.get(b["kb"]) is not None

    async def test_the_application_role_cannot_issue_ddl(
        self, db: PostgresDatabase, tenant_a: str
    ) -> None:
        """Least privilege: a compromised application cannot drop a policy."""
        async with db.tenant_scope(tenant_a) as uow:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await uow.knowledge_bases._conn.execute(
                    "ALTER TABLE knowledge_bases DISABLE ROW LEVEL SECURITY"
                )

    async def test_the_application_role_is_not_a_superuser(self, owner_dsn: str) -> None:
        """A superuser would bypass every policy above, silently."""
        with psycopg.connect(owner_dsn) as conn:
            row = conn.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'knowledge_app'"
            ).fetchone()

        assert row is not None
        assert row[0] is False, "knowledge_app must not be a superuser"
        assert row[1] is False, "knowledge_app must not have BYPASSRLS"


class TestScopeLeakage:
    async def test_the_tenant_scope_does_not_survive_into_the_next_transaction(
        self, db: PostgresDatabase, tenant_a: str, tenant_b: str
    ) -> None:
        """SET LOCAL is reverted at commit, so a pooled connection is clean.

        Using SET instead of SET LOCAL would leak the scope to whichever
        request borrowed the connection next -- a cross-tenant read that only
        appears under concurrency, which is the worst kind to find in
        production.
        """
        await _seed_tenant(db, tenant_a, "acme-docs")

        async with db.tenant_scope(tenant_a) as uow:
            items, _ = await uow.knowledge_bases.list(limit=10)
            assert len(items) == 1

        # Borrow from the pool again with no scope. If the previous scope
        # persisted, this would see Acme's rows.
        async with db.unscoped() as conn:
            row = await (await conn.execute("SELECT count(*) AS n FROM knowledge_bases")).fetchone()

        assert row is not None
        assert row["n"] == 0

    async def test_a_non_uuid_tenant_is_rejected_before_reaching_sql(
        self, db: PostgresDatabase
    ) -> None:
        """SET LOCAL cannot take a bound parameter, so the value is validated."""
        for hostile in ["'; DROP TABLE tenants; --", "not-a-uuid", ""]:
            with pytest.raises(ValueError, match="must be a UUID"):
                async with db.tenant_scope(hostile):
                    pass
