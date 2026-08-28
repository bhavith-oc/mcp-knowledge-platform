"""Repository implementations.

Every query in this module runs inside a tenant-scoped transaction, so
row-level security has already narrowed the visible rows before the WHERE
clause is evaluated. The explicit `tenant_id` predicates are still written,
for two reasons: they let the planner use the tenant-leading composite indexes,
and they keep the queries correct if a policy is ever dropped.

Defence in depth means both, not either.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from knowledge_platform.adapters.postgres import _rows
from knowledge_platform.domain.errors import AlreadyExistsError, NotFoundError
from knowledge_platform.domain.models import (
    AuditEvent,
    Chunk,
    Document,
    DocumentStatus,
    DocumentVersion,
    IngestionJob,
    IngestionStatus,
    KnowledgeBase,
    Source,
    StepProgress,
)
from knowledge_platform.domain.pagination import Cursor

Conn = AsyncConnection[DictRow]


class _Repository:
    """Shared state: the transaction's connection and its tenant."""

    __slots__ = ("_conn", "_tenant_id")

    def __init__(self, conn: Conn, tenant_id: str) -> None:
        self._conn = conn
        self._tenant_id = tenant_id


def _keyset(cursor: Cursor | None) -> tuple[str, list[Any]]:
    """Build the keyset predicate for a `(created_at DESC, id DESC)` ordering.

    Row-value comparison rather than `created_at < x OR (created_at = x AND
    id < y)`: it is one expression the planner matches directly against the
    composite index, and it cannot be got subtly wrong.
    """
    if cursor is None:
        return "", []
    return " AND (created_at, id) < (%s, %s)", [cursor.created_at, cursor.id]


def _next_cursor(rows: list[dict[str, Any]], limit: int) -> Cursor | None:
    """Cursor for the following page, or None at the end.

    One extra row is always fetched: its presence is what distinguishes "the
    last page happened to be full" from "there is more". Without it a client
    makes one pointless extra request to discover the end.
    """
    if len(rows) <= limit:
        return None
    last = rows[limit - 1]
    return Cursor(
        created_at=last["created_at"],
        id=str(last["id"]),
        tenant_id=str(last["tenant_id"]),
    )


class PostgresKnowledgeBaseRepository(_Repository):
    async def get(self, knowledge_base_id: str) -> KnowledgeBase | None:
        row = await (
            await self._conn.execute(
                """
                SELECT * FROM knowledge_bases
                WHERE tenant_id = %s AND id = %s
                """,
                (self._tenant_id, knowledge_base_id),
            )
        ).fetchone()
        return _rows.to_knowledge_base(row) if row else None

    async def get_by_slug(self, slug: str) -> KnowledgeBase | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM knowledge_bases WHERE tenant_id = %s AND slug = %s",
                (self._tenant_id, slug),
            )
        ).fetchone()
        return _rows.to_knowledge_base(row) if row else None

    async def list(
        self, *, limit: int, cursor: Cursor | None = None
    ) -> tuple[Sequence[KnowledgeBase], Cursor | None]:
        predicate, params = _keyset(cursor)
        rows = await (
            await self._conn.execute(
                f"""
                SELECT * FROM knowledge_bases
                WHERE tenant_id = %s{predicate}
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,  # noqa: S608 - `predicate` is a fixed string, params are bound
                [self._tenant_id, *params, limit + 1],
            )
        ).fetchall()

        return [_rows.to_knowledge_base(r) for r in rows[:limit]], _next_cursor(rows, limit)

    async def create(self, *, slug: str, display_name: str, description: str = "") -> KnowledgeBase:
        row = await (
            await self._conn.execute(
                """
                INSERT INTO knowledge_bases (tenant_id, slug, display_name, description)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (tenant_id, slug) DO NOTHING
                RETURNING *
                """,
                (self._tenant_id, slug, display_name, description),
            )
        ).fetchone()

        # DO NOTHING returns no row on conflict. Letting the constraint decide
        # avoids the check-then-insert race, where two concurrent requests both
        # see "absent" and both try to insert.
        if row is None:
            raise AlreadyExistsError(
                f"A knowledge base with the slug {slug!r} already exists.",
                field_violations={"slug": "must be unique within the organization"},
            )
        return _rows.to_knowledge_base(row)


class PostgresSourceRepository(_Repository):
    async def get(self, source_id: str) -> Source | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM sources WHERE tenant_id = %s AND id = %s",
                (self._tenant_id, source_id),
            )
        ).fetchone()
        return _rows.to_source(row) if row else None

    async def ensure(
        self,
        *,
        knowledge_base_id: str,
        kind: str,
        uri: str = "",
        config: dict[str, object] | None = None,
    ) -> Source:
        """Get the source for a location, creating it only if it is absent.

        Idempotent, because a source is an identity rather than a record of one
        ingestion run. Creating a fresh row per run gives every upload a new
        source_id, which defeats `documents_source_path_key` and turns a
        re-upload into a second document instead of version N+1.

        DO UPDATE rather than DO NOTHING so the statement always returns a row.
        The config assignment is a genuine update: a re-ingestion may carry a
        new git revision or a changed include list.
        """
        row = await (
            await self._conn.execute(
                """
                INSERT INTO sources (tenant_id, knowledge_base_id, kind, uri, config)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (knowledge_base_id, kind, uri) DO UPDATE
                    SET config = EXCLUDED.config,
                        updated_at = now()
                RETURNING *
                """,
                (self._tenant_id, knowledge_base_id, kind, uri, Jsonb(config or {})),
            )
        ).fetchone()
        assert row is not None
        return _rows.to_source(row)


class PostgresDocumentRepository(_Repository):
    async def get(self, document_id: str) -> Document | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM documents WHERE tenant_id = %s AND id = %s",
                (self._tenant_id, document_id),
            )
        ).fetchone()
        return _rows.to_document(row) if row else None

    async def list(
        self,
        *,
        limit: int,
        knowledge_base_id: str | None = None,
        status: DocumentStatus | None = None,
        cursor: Cursor | None = None,
    ) -> tuple[Sequence[Document], Cursor | None]:
        filters = ""
        params: list[Any] = [self._tenant_id]

        if knowledge_base_id is not None:
            filters += " AND knowledge_base_id = %s"
            params.append(knowledge_base_id)
        if status is not None:
            filters += " AND status = %s"
            params.append(status.value)

        predicate, keyset_params = _keyset(cursor)
        params.extend(keyset_params)

        rows = await (
            await self._conn.execute(
                f"""
                SELECT * FROM documents
                WHERE tenant_id = %s{filters}{predicate}
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,  # noqa: S608 - fragments are fixed strings, values are bound
                [*params, limit + 1],
            )
        ).fetchall()

        return [_rows.to_document(r) for r in rows[:limit]], _next_cursor(rows, limit)

    async def upsert(
        self, *, knowledge_base_id: str, source_id: str, path: str, title: str = ""
    ) -> Document:
        # DO UPDATE rather than DO NOTHING so the statement always returns a
        # row, which makes the caller's code the same whether or not the
        # document already existed.
        row = await (
            await self._conn.execute(
                """
                INSERT INTO documents (tenant_id, knowledge_base_id, source_id, path, title)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (source_id, path) DO UPDATE
                    SET title = COALESCE(NULLIF(EXCLUDED.title, ''), documents.title),
                        updated_at = now()
                RETURNING *
                """,
                (self._tenant_id, knowledge_base_id, source_id, path, title),
            )
        ).fetchone()
        assert row is not None
        return _rows.to_document(row)

    async def add_version(
        self,
        *,
        document_id: str,
        content_hash: str,
        size_bytes: int,
        media_type: str,
        object_key: str,
    ) -> tuple[DocumentVersion, bool]:
        # The version number is computed inside the statement rather than read
        # and incremented by the application, so two concurrent ingestions of
        # the same document cannot both claim version N.
        row = await (
            await self._conn.execute(
                """
                INSERT INTO document_versions (
                    tenant_id, document_id, version, content_hash,
                    size_bytes, media_type, object_key
                )
                SELECT %s, %s,
                       COALESCE(MAX(version), 0) + 1,
                       %s, %s, %s, %s
                  FROM document_versions
                 WHERE document_id = %s
                ON CONFLICT (document_id, content_hash) DO NOTHING
                RETURNING *
                """,
                (
                    self._tenant_id,
                    document_id,
                    content_hash,
                    size_bytes,
                    media_type,
                    object_key,
                    document_id,
                ),
            )
        ).fetchone()

        if row is not None:
            return _rows.to_document_version(row), True

        # Identical bytes were already stored. Returning the existing version
        # makes a re-upload a no-op rather than an error, which is what the
        # SKIPPED_DUPLICATE outcome reports.
        existing = await (
            await self._conn.execute(
                """
                SELECT * FROM document_versions
                WHERE tenant_id = %s AND document_id = %s AND content_hash = %s
                """,
                (self._tenant_id, document_id, content_hash),
            )
        ).fetchone()
        if existing is None:
            raise NotFoundError(
                "The document version could not be created or found.",
                log_detail=f"document={document_id} hash={content_hash}",
            )
        return _rows.to_document_version(existing), False

    async def get_version(self, version_id: str) -> DocumentVersion | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM document_versions WHERE tenant_id = %s AND id = %s",
                (self._tenant_id, version_id),
            )
        ).fetchone()
        return _rows.to_document_version(row) if row else None

    async def list_versions(self, document_id: str) -> Sequence[DocumentVersion]:
        """Every version of a document, oldest first.

        Used when a new version is published to retire the previous versions'
        index points. The rows themselves are never deleted: a citation into an
        older version has to keep resolving.
        """
        rows = await (
            await self._conn.execute(
                """
                SELECT * FROM document_versions
                WHERE tenant_id = %s AND document_id = %s
                ORDER BY version
                """,
                (self._tenant_id, document_id),
            )
        ).fetchall()
        return [_rows.to_document_version(r) for r in rows]

    async def find_by_content_hash(
        self, *, knowledge_base_id: str, content_hash: str
    ) -> Sequence[DocumentVersion]:
        rows = await (
            await self._conn.execute(
                """
                SELECT v.* FROM document_versions v
                JOIN documents d ON d.id = v.document_id
                WHERE v.tenant_id = %s
                  AND v.content_hash = %s
                  AND d.knowledge_base_id = %s
                ORDER BY v.created_at
                """,
                (self._tenant_id, content_hash, knowledge_base_id),
            )
        ).fetchall()
        return [_rows.to_document_version(r) for r in rows]

    async def set_status(
        self, *, document_id: str, status: DocumentStatus, failure_reason: str = ""
    ) -> None:
        await self._conn.execute(
            """
            UPDATE documents
               SET status = %s, failure_reason = %s, updated_at = now()
             WHERE tenant_id = %s AND id = %s
            """,
            (status.value, failure_reason, self._tenant_id, document_id),
        )

    async def publish(self, *, document_id: str, version_id: str) -> None:
        """Make a version live. The only step that exposes content to retrieval.

        Setting the pointer and the status in one statement means there is no
        instant where a document is READY with no current version, or has a
        current version while still INDEXING.
        """
        result = await self._conn.execute(
            """
            UPDATE documents
               SET current_version_id = %s,
                   status = 'ready',
                   failure_reason = '',
                   updated_at = now()
             WHERE tenant_id = %s
               AND id = %s
               AND EXISTS (
                   SELECT 1 FROM document_versions
                    WHERE id = %s AND document_id = %s AND tenant_id = %s
               )
            """,
            (
                version_id,
                self._tenant_id,
                document_id,
                version_id,
                document_id,
                self._tenant_id,
            ),
        )
        # The EXISTS clause refuses to publish a version belonging to a
        # different document, which would otherwise silently point a document
        # at someone else's content.
        if result.rowcount == 0:
            raise NotFoundError(
                "The document or version could not be found.",
                log_detail=f"publish document={document_id} version={version_id}",
            )


# Written out in full rather than composed, so the column list and the
# parameter placeholders below are visibly the same length.
_INSERT_CHUNK = """
INSERT INTO chunks (
    tenant_id, knowledge_base_id, document_id, document_version_id, ordinal,
    text, token_count, path, page, heading, start_line, end_line,
    start_offset, end_offset, commit_sha, source_uri, metadata
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


class PostgresChunkRepository(_Repository):
    async def get(self, chunk_id: str) -> Chunk | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM chunks WHERE tenant_id = %s AND id = %s",
                (self._tenant_id, chunk_id),
            )
        ).fetchone()
        return _rows.to_chunk(row) if row else None

    async def get_many(self, chunk_ids: Sequence[str]) -> Sequence[Chunk]:
        """Load several chunks by id, in one round trip.

        Retrieval resolves a page of candidates at once. Looping `get` would
        make the number of database round trips proportional to the candidate
        count, on a request thread, for a query that is already latency-bound.

        Order is not preserved -- the caller re-orders by the index's ranking,
        which is the only ordering that means anything here.
        """
        if not chunk_ids:
            return []
        rows = await (
            await self._conn.execute(
                "SELECT * FROM chunks WHERE tenant_id = %s AND id = ANY(%s)",
                (self._tenant_id, list(chunk_ids)),
            )
        ).fetchall()
        return [_rows.to_chunk(r) for r in rows]

    async def replace_for_version(
        self, *, document_version_id: str, chunks: Sequence[Chunk]
    ) -> int:
        """Delete then insert, in one transaction.

        Replacing rather than appending is what makes the chunk step
        idempotent: a retry produces the same rows instead of doubling them.
        Both statements are in the caller's transaction, so a failure leaves
        the previous chunks intact.
        """
        await self._conn.execute(
            "DELETE FROM chunks WHERE tenant_id = %s AND document_version_id = %s",
            (self._tenant_id, document_version_id),
        )
        if not chunks:
            return 0

        async with self._conn.cursor() as cur:
            # executemany sends one prepared statement with many parameter
            # sets, rather than a round trip per chunk. A document can produce
            # hundreds.
            await cur.executemany(
                _INSERT_CHUNK,
                [
                    (
                        self._tenant_id,
                        c.knowledge_base_id,
                        c.document_id,
                        document_version_id,
                        c.ordinal,
                        c.text,
                        c.token_count,
                        c.location.path,
                        c.location.page,
                        c.location.heading,
                        c.location.start_line,
                        c.location.end_line,
                        c.location.start_offset,
                        c.location.end_offset,
                        c.location.commit_sha,
                        c.location.source_uri,
                        Jsonb(c.metadata),
                    )
                    for c in chunks
                ],
            )
        return len(chunks)

    async def list_for_version(self, document_version_id: str) -> Sequence[Chunk]:
        rows = await (
            await self._conn.execute(
                """
                SELECT * FROM chunks
                WHERE tenant_id = %s AND document_version_id = %s
                ORDER BY ordinal
                """,
                (self._tenant_id, document_version_id),
            )
        ).fetchall()
        return [_rows.to_chunk(r) for r in rows]

    async def neighbours(
        self, *, chunk_id: str, before: int = 1, after: int = 1
    ) -> Sequence[Chunk]:
        """Chunks surrounding one chunk, for expanding context in the Inspector."""
        rows = await (
            await self._conn.execute(
                """
                WITH target AS (
                    SELECT document_version_id, ordinal
                      FROM chunks
                     WHERE tenant_id = %s AND id = %s
                )
                SELECT c.* FROM chunks c, target t
                 WHERE c.tenant_id = %s
                   AND c.document_version_id = t.document_version_id
                   AND c.ordinal BETWEEN t.ordinal - %s AND t.ordinal + %s
                 ORDER BY c.ordinal
                """,
                (self._tenant_id, chunk_id, self._tenant_id, before, after),
            )
        ).fetchall()
        return [_rows.to_chunk(r) for r in rows]

    async def iter_for_reindex(
        self, *, knowledge_base_id: str, batch_size: int = 500
    ) -> AsyncIterator[Sequence[Chunk]]:
        """Stream chunks in id order, for rebuilding the vector index.

        Paged by id rather than OFFSET so the cost per batch stays constant,
        and so a concurrent insert cannot cause a batch to be skipped.
        """
        last_id: str | None = None
        while True:
            predicate = " AND id > %s" if last_id else ""
            params: list[Any] = [self._tenant_id, knowledge_base_id]
            if last_id:
                params.append(last_id)

            rows = await (
                await self._conn.execute(
                    f"""
                    SELECT * FROM chunks
                    WHERE tenant_id = %s AND knowledge_base_id = %s{predicate}
                    ORDER BY id
                    LIMIT %s
                    """,  # noqa: S608 - `predicate` is a fixed string
                    [*params, batch_size],
                )
            ).fetchall()

            if not rows:
                return
            yield [_rows.to_chunk(r) for r in rows]
            last_id = str(rows[-1]["id"])

    async def record_embedding(
        self, *, chunk_ids: Sequence[str], model: str, dimensions: int, version: int
    ) -> None:
        """Stamp provenance onto chunks whose vectors were just written.

        All four columns are set together because the table's CHECK constraint
        requires it: a chunk cannot claim a model without also recording the
        dimensions a query must match.
        """
        if not chunk_ids:
            return
        await self._conn.execute(
            """
            UPDATE chunks
               SET embedding_model = %s,
                   embedding_dimensions = %s,
                   embedding_version = %s,
                   embedded_at = now()
             WHERE tenant_id = %s AND id = ANY(%s)
            """,
            (model, dimensions, version, self._tenant_id, list(chunk_ids)),
        )


class PostgresIngestionJobRepository(_Repository):
    async def get(self, job_id: str) -> IngestionJob | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM ingestion_jobs WHERE tenant_id = %s AND id = %s",
                (self._tenant_id, job_id),
            )
        ).fetchone()
        if row is None:
            return None
        return _rows.to_ingestion_job(
            row,
            steps=await self._steps(job_id),
            document_ids=await self._documents(job_id),
        )

    async def _steps(self, job_id: str) -> tuple[StepProgress, ...]:
        rows = await (
            await self._conn.execute(
                """
                SELECT * FROM ingestion_job_steps
                WHERE tenant_id = %s AND ingestion_job_id = %s
                ORDER BY started_at NULLS LAST, step
                """,
                (self._tenant_id, job_id),
            )
        ).fetchall()
        return tuple(_rows.to_step_progress(r) for r in rows)

    async def _documents(self, job_id: str) -> tuple[str, ...]:
        rows = await (
            await self._conn.execute(
                """
                SELECT document_id FROM ingestion_job_documents
                WHERE tenant_id = %s AND ingestion_job_id = %s
                """,
                (self._tenant_id, job_id),
            )
        ).fetchall()
        return tuple(str(r["document_id"]) for r in rows)

    async def list(
        self,
        *,
        limit: int,
        knowledge_base_id: str | None = None,
        status: IngestionStatus | None = None,
        cursor: Cursor | None = None,
    ) -> tuple[Sequence[IngestionJob], Cursor | None]:
        filters = ""
        params: list[Any] = [self._tenant_id]

        if knowledge_base_id is not None:
            filters += " AND knowledge_base_id = %s"
            params.append(knowledge_base_id)
        if status is not None:
            filters += " AND status = %s"
            params.append(status.value)

        predicate, keyset_params = _keyset(cursor)
        params.extend(keyset_params)

        rows = await (
            await self._conn.execute(
                f"""
                SELECT * FROM ingestion_jobs
                WHERE tenant_id = %s{filters}{predicate}
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,  # noqa: S608 - fragments are fixed strings
                [*params, limit + 1],
            )
        ).fetchall()

        # Steps are deliberately not loaded here. A list view renders status
        # and current step, both of which are on the job row; loading steps for
        # every job would be an N+1 for data the page does not show.
        return [_rows.to_ingestion_job(r) for r in rows[:limit]], _next_cursor(rows, limit)

    async def create_or_get(
        self, *, knowledge_base_id: str, idempotency_key: str, source_id: str | None = None
    ) -> tuple[IngestionJob, bool]:
        row = await (
            await self._conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    tenant_id, knowledge_base_id, source_id, idempotency_key
                )
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                RETURNING *
                """,
                (self._tenant_id, knowledge_base_id, source_id, idempotency_key),
            )
        ).fetchone()

        if row is not None:
            return _rows.to_ingestion_job(row), True

        # The key was already used. Returning that job is what makes a retried
        # StartIngestion safe: the caller gets the original work, not a second
        # copy of it.
        existing = await (
            await self._conn.execute(
                """
                SELECT * FROM ingestion_jobs
                WHERE tenant_id = %s AND idempotency_key = %s
                """,
                (self._tenant_id, idempotency_key),
            )
        ).fetchone()
        if existing is None:
            raise NotFoundError(
                "The ingestion job could not be created or found.",
                log_detail=f"idempotency_key={idempotency_key}",
            )
        job_id = str(existing["id"])
        return (
            _rows.to_ingestion_job(
                existing,
                steps=await self._steps(job_id),
                document_ids=await self._documents(job_id),
            ),
            False,
        )

    async def record_step(self, *, job_id: str, progress: StepProgress) -> None:
        await self._conn.execute(
            """
            INSERT INTO ingestion_job_steps (
                tenant_id, ingestion_job_id, step, status,
                attempt_count, started_at, finished_at, failure_reason, attributes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (ingestion_job_id, step) DO UPDATE
                SET status = EXCLUDED.status,
                    attempt_count = ingestion_job_steps.attempt_count + 1,
                    started_at = COALESCE(ingestion_job_steps.started_at, EXCLUDED.started_at),
                    finished_at = EXCLUDED.finished_at,
                    failure_reason = EXCLUDED.failure_reason,
                    attributes = EXCLUDED.attributes
            """,
            (
                self._tenant_id,
                job_id,
                progress.step.value,
                progress.status.value,
                progress.attempt_count,
                progress.started_at,
                progress.finished_at,
                progress.failure_reason,
                Jsonb(progress.attributes),
            ),
        )

    async def set_status(
        self,
        *,
        job_id: str,
        status: IngestionStatus,
        current_step: str | None = None,
        failure_reason: str = "",
    ) -> None:
        await self._conn.execute(
            """
            UPDATE ingestion_jobs
               SET status = %s,
                   current_step = COALESCE(%s, current_step),
                   failure_reason = %s,
                   updated_at = now()
             WHERE tenant_id = %s AND id = %s
            """,
            (status.value, current_step, failure_reason, self._tenant_id, job_id),
        )

    async def attach_document(self, *, job_id: str, document_id: str) -> None:
        await self._conn.execute(
            """
            INSERT INTO ingestion_job_documents (tenant_id, ingestion_job_id, document_id)
            VALUES (%s, %s, %s)
            ON CONFLICT DO NOTHING
            """,
            (self._tenant_id, job_id, document_id),
        )


class PostgresAuditRepository(_Repository):
    async def record(self, event: AuditEvent) -> None:
        """Append one event.

        The tenant is taken from the transaction's scope, not from the event,
        so a caller cannot write an audit record attributing an action to a
        different organization.
        """
        await self._conn.execute(
            """
            INSERT INTO audit_events (
                tenant_id, actor_user_id, actor_subject, action,
                resource_type, resource_id, request_id, result, detail
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                self._tenant_id,
                event.actor_user_id,
                event.actor_subject,
                event.action,
                event.resource_type,
                event.resource_id,
                event.request_id,
                event.result.value,
                Jsonb(json.loads(json.dumps(event.detail, default=str))),
            ),
        )

    async def list(
        self, *, limit: int, cursor: Cursor | None = None
    ) -> tuple[Sequence[AuditEvent], Cursor | None]:
        # audit_events has a bigint key, not a uuid, so it uses its own keyset
        # predicate rather than the shared helper.
        predicate = ""
        params: list[Any] = [self._tenant_id]
        if cursor is not None:
            predicate = " AND (created_at, id) < (%s, %s)"
            params.extend([cursor.created_at, int(cursor.id)])

        rows = await (
            await self._conn.execute(
                f"""
                SELECT * FROM audit_events
                WHERE tenant_id = %s{predicate}
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,  # noqa: S608 - `predicate` is a fixed string
                [*params, limit + 1],
            )
        ).fetchall()

        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            next_cursor = Cursor(
                created_at=last["created_at"],
                id=str(last["id"]),
                tenant_id=self._tenant_id,
            )
        return [_rows.to_audit_event(r) for r in rows[:limit]], next_cursor
