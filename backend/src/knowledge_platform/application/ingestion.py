"""Document ingestion.

The workflow runs the steps the contract already names, in the order the
schema declares, and records progress for each one. Phase 10 replaces the
runner with DBOS durable execution; the steps themselves do not change, which
is why they are written as small idempotent units now rather than as one long
function.

Two orderings carry all the safety:

- **PERSIST_METADATA before PUBLISH.** A document is invisible to retrieval
  until the final step, so a crash anywhere earlier leaves content that cannot
  be answered from.
- **Content hashed before anything is written.** Deduplication happens before
  work, not after.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from knowledge_platform.application.authorization import require_knowledge_base_access
from knowledge_platform.application.context import CallContext
from knowledge_platform.domain import chunking, content, parsing
from knowledge_platform.domain.errors import (
    FailedPreconditionError,
    InvalidArgumentError,
    NotFoundError,
)
from knowledge_platform.domain.identifiers import is_identifier
from knowledge_platform.domain.identity import Role
from knowledge_platform.domain.models import (
    Chunk,
    Document,
    DocumentStatus,
    IngestionJob,
    IngestionStatus,
    IngestionStep,
    Page,
    SourceKind,
    SourceLocation,
    StepProgress,
)
from knowledge_platform.domain.pagination import (
    Cursor,
    clamp_page_size,
    decode_cursor,
    encode_cursor,
)
from knowledge_platform.domain.ports import (
    Database,
    EmbeddingProvider,
    ObjectStore,
    VectorIndex,
    VectorRecord,
)
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# Bumped when the *pipeline* changes in a way that invalidates existing vectors
# without the model name changing -- a different pooling strategy, a query
# prefix, a normalization change. The model name alone cannot express that, and
# without it a re-embedding migration has no way to tell old vectors from new.
EMBEDDING_VERSION = 1


@dataclass(frozen=True, slots=True)
class UploadInput:
    filename: str
    media_type: str
    content: bytes


@dataclass(frozen=True, slots=True)
class StartIngestionResult:
    job: IngestionJob

    # False when an existing job was returned for the same idempotency key.
    created: bool


class IngestionService:
    """Application service backing `knowledge.v1.IngestionService`."""

    def __init__(
        self,
        database: Database,
        object_store: ObjectStore,
        embedder: EmbeddingProvider,
        index: VectorIndex,
        *,
        cursor_secret: bytes,
        max_upload_bytes: int,
        chunking_config: chunking.ChunkingConfig | None = None,
    ) -> None:
        self._database = database
        self._object_store = object_store
        self._embedder = embedder
        self._index = index
        self._cursor_secret = cursor_secret
        self._max_upload_bytes = max_upload_bytes
        self._chunking = chunking_config or chunking.ChunkingConfig()

    # --- Commands ----------------------------------------------------------

    async def start_upload(
        self,
        ctx: CallContext,
        *,
        knowledge_base_id: str,
        idempotency_key: str,
        upload: UploadInput,
        metadata: dict[str, str],
    ) -> StartIngestionResult:
        """Ingest an uploaded file.

        Runs synchronously. Phase 10 moves the work to a durable workflow, at
        which point this returns as soon as the job is recorded; the job record
        exists now so that change is invisible to clients.
        """
        if not idempotency_key.strip():
            raise InvalidArgumentError(
                "An idempotency key is required.",
                field_violations={
                    "idempotency_key": "supply a unique value per upload so a retry is safe"
                },
            )

        if not is_identifier(knowledge_base_id):
            raise NotFoundError(
                "That knowledge base does not exist, or you do not have access to it.",
                log_detail=f"malformed knowledge base id {knowledge_base_id!r}",
            )

        # Editor, not reader: ingestion writes.
        require_knowledge_base_access(ctx.principal, knowledge_base_id, Role.KB_EDITOR)

        # Validated before a job exists, so a rejected upload leaves no record
        # to explain. This also bounds size before anything is stored.
        validated = content.validate_upload(
            filename=upload.filename,
            declared_media_type=upload.media_type,
            content=upload.content,
            max_bytes=self._max_upload_bytes,
        )

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            if await uow.knowledge_bases.get(knowledge_base_id) is None:
                raise NotFoundError(
                    "That knowledge base does not exist, or you do not have access to it.",
                    log_detail=f"knowledge base {knowledge_base_id} absent",
                )

            job, created = await uow.ingestion_jobs.create_or_get(
                knowledge_base_id=knowledge_base_id, idempotency_key=idempotency_key
            )

        if not created:
            # A retry of a request whose response was lost. Returning the
            # existing job is the whole point of the idempotency key.
            _log.info("ingestion_replayed", job_id=job.id, key=idempotency_key)
            return StartIngestionResult(job=job, created=False)

        job = await self._run(ctx, job, validated, metadata)
        return StartIngestionResult(job=job, created=True)

    async def cancel(self, ctx: CallContext, *, job_id: str) -> IngestionJob:
        job = await self._load(ctx, job_id)

        if job.status.is_terminal:
            # Cancelling finished work is a no-op rather than an error: a
            # client that cancels on a timeout should not also have to handle
            # "it already succeeded".
            return job

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            await uow.ingestion_jobs.set_status(
                job_id=job_id,
                status=IngestionStatus.CANCELLED,
                failure_reason="Cancelled by request.",
            )
        return await self._load(ctx, job_id)

    # --- Queries -----------------------------------------------------------

    async def get(self, ctx: CallContext, *, job_id: str) -> IngestionJob:
        return await self._load(ctx, job_id)

    async def list(
        self,
        ctx: CallContext,
        *,
        knowledge_base_id: str,
        status: IngestionStatus | None,
        page_size: int,
        page_token: str,
    ) -> Page[IngestionJob]:
        cursor = self._decode(page_token, ctx)
        limit = clamp_page_size(page_size)

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            if knowledge_base_id:
                if not is_identifier(knowledge_base_id):
                    raise NotFoundError("That knowledge base does not exist.")
                require_knowledge_base_access(ctx.principal, knowledge_base_id, Role.KB_READER)
            jobs, next_cursor = await uow.ingestion_jobs.list(
                limit=limit,
                knowledge_base_id=knowledge_base_id or None,
                status=status,
                cursor=cursor,
            )

        return Page(items=tuple(jobs), next_cursor=self._encode(next_cursor))

    # --- The workflow ------------------------------------------------------

    async def _run(
        self,
        ctx: CallContext,
        job: IngestionJob,
        upload: content.ValidatedUpload,
        metadata: dict[str, str],
    ) -> IngestionJob:
        """Run the ingestion steps in order.

        Each step records its own progress, so a failure names the step that
        failed rather than leaving an opaque "failed" job. Every step is
        idempotent, so Phase 10 can re-run any of them after a crash.
        """
        recorder = _StepRecorder(self._database, ctx.tenant_id, job.id)

        try:
            await self._set_status(
                ctx, job.id, IngestionStatus.RUNNING, IngestionStep.REGISTER_SOURCE
            )

            source_id = await self._register_source(ctx, job, upload, recorder)

            async with recorder.step(IngestionStep.FETCH) as step:
                # The bytes arrived inline with the request. A git or HTTP
                # source fetches here instead; the step exists either way so
                # the progress view is the same shape.
                step.note("bytes", str(upload.size_bytes))

            async with recorder.step(IngestionStep.HASH) as step:
                step.note("content_hash", upload.content_hash)

            duplicate = await self._deduplicate(ctx, job, upload, recorder)
            if duplicate is not None:
                return duplicate

            # Parsing precedes persistence, which is the order the contract
            # declares. It also means the document row is created with the
            # title the document gives itself, rather than being created with
            # a placeholder that something later has to remember to correct.
            parsed = await self._parse(upload, recorder)
            pieces = await self._chunk(parsed, recorder)

            document, version_id, key = await self._persist(
                ctx,
                job,
                upload,
                parsed,
                pieces,
                recorder,
                source_id=source_id,
                metadata=metadata,
            )

            await self._store_bytes(upload, key, recorder)
            await self._embed_and_index(ctx, document, version_id, recorder)
            await self._publish(ctx, document, version_id, recorder)

            await self._set_status(ctx, job.id, IngestionStatus.SUCCEEDED, IngestionStep.PUBLISH)

        except Exception as exc:
            reason = self._failure_reason(exc)
            _log.warning("ingestion_failed", job_id=job.id, reason=reason, exc_info=exc)
            await self._set_status(ctx, job.id, IngestionStatus.FAILED, None, failure_reason=reason)
            raise

        return await self._load(ctx, job.id)

    async def _register_source(
        self,
        ctx: CallContext,
        job: IngestionJob,
        upload: content.ValidatedUpload,
        recorder: _StepRecorder,
    ) -> str:
        async with (
            recorder.step(IngestionStep.REGISTER_SOURCE) as step,
            self._database.tenant_scope(ctx.tenant_id) as uow,
        ):
            # `ensure`, not `create`. A source is where content comes from,
            # so the same file re-uploaded is the same source. Creating a row
            # per run gives every upload a new source_id, which defeats the
            # UNIQUE (source_id, path) on documents and turns a re-upload into
            # a second document rather than version N+1 of the first.
            source = await uow.sources.ensure(
                knowledge_base_id=job.knowledge_base_id,
                kind=SourceKind.UPLOAD.value,
                uri=f"upload://{upload.filename}",
            )
            step.note("source_id", source.id)
            return source.id

    async def _deduplicate(
        self,
        ctx: CallContext,
        job: IngestionJob,
        upload: content.ValidatedUpload,
        recorder: _StepRecorder,
    ) -> IngestionJob | None:
        """Skip the work if these exact bytes are already indexed here.

        Scoped to the knowledge base, and therefore to the tenant. Searching
        more widely would turn deduplication into an oracle: uploading a file
        and being told it is a duplicate would reveal that another organization
        holds those bytes.
        """
        async with recorder.step(IngestionStep.DEDUPLICATE) as step:
            async with self._database.tenant_scope(ctx.tenant_id) as uow:
                existing = await uow.documents.find_by_content_hash(
                    knowledge_base_id=job.knowledge_base_id,
                    content_hash=upload.content_hash,
                )
            step.note("matches", str(len(existing)))
            if not existing:
                return None

        await self._set_status(
            ctx, job.id, IngestionStatus.SKIPPED_DUPLICATE, IngestionStep.DEDUPLICATE
        )
        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            await uow.ingestion_jobs.attach_document(
                job_id=job.id, document_id=existing[0].document_id
            )

        _log.info("ingestion_duplicate", job_id=job.id, hash=upload.content_hash)
        return await self._load(ctx, job.id)

    async def _persist(
        self,
        ctx: CallContext,
        job: IngestionJob,
        upload: content.ValidatedUpload,
        parsed: parsing.ParsedDocument,
        pieces: Sequence[chunking.TextChunk],
        recorder: _StepRecorder,
        *,
        source_id: str,
        metadata: dict[str, str],
    ) -> tuple[Document, str, str]:
        """Write the document identity, its version, and its chunks.

        One step and one transaction. The object storage key is content-
        addressed, so it is fully determined before anything is written -- there
        is no provisional value to correct afterwards.
        """
        async with recorder.step(IngestionStep.PERSIST_METADATA) as step:
            async with self._database.tenant_scope(ctx.tenant_id) as uow:
                document = await uow.documents.upsert(
                    knowledge_base_id=job.knowledge_base_id,
                    source_id=source_id,
                    path=upload.filename,
                    # Known now, because parsing already ran.
                    title=parsed.title,
                )
                await uow.documents.set_status(
                    document_id=document.id, status=DocumentStatus.INDEXING
                )

                key = content.object_key(
                    tenant_id=ctx.tenant_id,
                    document_id=document.id,
                    content_hash=upload.content_hash,
                    filename=upload.filename,
                )

                version, is_new = await uow.documents.add_version(
                    document_id=document.id,
                    content_hash=upload.content_hash,
                    size_bytes=upload.size_bytes,
                    media_type=upload.media_type,
                    object_key=key,
                )

                chunks = [
                    Chunk(
                        id="",
                        tenant_id=ctx.tenant_id,
                        knowledge_base_id=document.knowledge_base_id,
                        document_id=document.id,
                        document_version_id=version.id,
                        ordinal=piece.ordinal,
                        text=piece.text,
                        token_count=chunking.estimate_tokens(piece.text),
                        location=SourceLocation(
                            path=document.path,
                            heading=piece.heading,
                            start_line=piece.start_line,
                            end_line=piece.end_line,
                            start_offset=piece.start_offset,
                            end_offset=piece.end_offset,
                            source_uri=f"upload://{document.path}",
                        ),
                        metadata=metadata,
                    )
                    for piece in pieces
                ]

                # Replace rather than append, so a retried step cannot double a
                # version's chunks.
                written = await uow.chunks.replace_for_version(
                    document_version_id=version.id, chunks=chunks
                )
                await uow.ingestion_jobs.attach_document(job_id=job.id, document_id=document.id)

            step.note("document_id", document.id)
            step.note("version", str(version.version))
            step.note("new_version", str(is_new).lower())
            step.note("chunks_written", str(written))

        return document, version.id, key

    async def _parse(
        self, upload: content.ValidatedUpload, recorder: _StepRecorder
    ) -> parsing.ParsedDocument:
        async with recorder.step(IngestionStep.PARSE) as step:
            text = content.decode_text(upload.content)
            parsed = parsing.parse(upload.media_type, text, fallback_title=upload.filename)
            step.note("headings", str(len(parsed.headings)))
            step.note("title", parsed.title[:100])

        async with recorder.step(IngestionStep.NORMALIZE) as step:
            step.note("characters", str(len(parsed.text)))
        return parsed

    async def _chunk(
        self, parsed: parsing.ParsedDocument, recorder: _StepRecorder
    ) -> Sequence[chunking.TextChunk]:
        # `Sequence`, not `list`: this class has a method named `list`, which
        # shadows the builtin inside the class body, so `list[...]` in an
        # annotation would resolve to the method.
        async with recorder.step(IngestionStep.CHUNK) as step:
            pieces = chunking.chunk_document(parsed, self._chunking)
            step.note("chunks", str(len(pieces)))
            if pieces:
                longest = max(p.char_count for p in pieces)
                step.note("longest_chunk_chars", str(longest))
        return pieces

    async def _store_bytes(
        self, upload: content.ValidatedUpload, key: str, recorder: _StepRecorder
    ) -> None:
        """Write the original bytes to object storage.

        Idempotent: the same key and the same bytes produce the same object, so
        a retried step overwrites rather than duplicating.
        """
        async with recorder.step(IngestionStep.STORE_CONTENT) as step:
            # Idempotent by construction: the key is derived from the content
            # hash, so re-running writes identical bytes to the identical key.
            await self._object_store.put(
                key,
                upload.content,
                content_type=upload.media_type,
                metadata={"content-sha256": upload.content_hash},
            )
            step.note("object_key", key)

    async def _embed_and_index(
        self,
        ctx: CallContext,
        document: Document,
        version_id: str,
        recorder: _StepRecorder,
    ) -> None:
        """Embed the version's chunks and write them to the vector index.

        Two steps, because they fail differently and an operator needs to know
        which one did: EMBED depends on the model server, UPSERT_VECTORS on the
        index. A single combined step would report "indexing failed" for both.

        The chunks are re-read from the database rather than passed in, so the
        ids are the ones the database assigned. A vector keyed on anything else
        cannot be joined back to canonical data, which is the one thing the
        index must always be able to do.
        """
        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            chunks = await uow.chunks.list_for_version(version_id)

        model = self._embedder.describe()

        async with recorder.step(IngestionStep.EMBED) as step:
            step.note("model", model.name)
            step.note("chunks", str(len(chunks)))
            if chunks:
                batch = await self._embedder.embed_documents([c.text for c in chunks])
                vectors = batch.vectors
                step.note("dimensions", str(model.dimensions))
                step.note("prompt_tokens", str(batch.prompt_tokens))
            else:
                vectors = ()

        async with recorder.step(IngestionStep.UPSERT_VECTORS) as step:
            records = [
                VectorRecord(
                    chunk_id=chunk.id,
                    tenant_id=chunk.tenant_id,
                    knowledge_base_id=chunk.knowledge_base_id,
                    document_id=chunk.document_id,
                    document_version_id=chunk.document_version_id,
                    ordinal=chunk.ordinal,
                    vector=vector,
                    metadata=chunk.metadata,
                    created_at=chunk.created_at,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
            written = await self._index.upsert(records)

            # Provenance is stamped only after the vectors are actually in the
            # index. Recording it first would leave a chunk claiming to be
            # searchable after a failed upsert, and a re-run would skip it.
            async with self._database.tenant_scope(ctx.tenant_id) as uow:
                await uow.chunks.record_embedding(
                    chunk_ids=[c.id for c in chunks],
                    model=model.name,
                    dimensions=model.dimensions,
                    version=EMBEDDING_VERSION,
                )

            # A superseded version's points are removed only now, so a failure
            # anywhere above leaves the previous version searchable rather than
            # leaving the document with nothing.
            removed = await self._prune_superseded(ctx, document, version_id)

            step.note("vectors_written", str(written))
            step.note("superseded_removed", str(removed))

    async def _prune_superseded(self, ctx: CallContext, document: Document, version_id: str) -> int:
        """Drop index points belonging to earlier versions of this document.

        The rows and the stored bytes survive -- a citation into version 1 must
        keep resolving forever. Only searchability moves to the current version,
        because returning two versions of the same passage is a worse answer
        than returning one.
        """
        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            versions = await uow.documents.list_versions(document.id)

        removed = 0
        for version in versions:
            if version.id != version_id:
                removed += await self._index.delete_version(
                    tenant_id=ctx.tenant_id, document_version_id=version.id
                )
        return removed

    async def _publish(
        self,
        ctx: CallContext,
        document: Document,
        version_id: str,
        recorder: _StepRecorder,
    ) -> None:
        """The last step, and the only one that exposes content to retrieval.

        Everything before it leaves the document invisible, which is what makes
        partial ingestion unanswerable rather than merely unlikely.
        """
        async with recorder.step(IngestionStep.VALIDATE_INDEX) as step:
            async with self._database.tenant_scope(ctx.tenant_id) as uow:
                stored = await uow.chunks.list_for_version(version_id)
            step.note("chunks_verified", str(len(stored)))

            # Every stored chunk must carry embedding provenance. A chunk
            # without it is in the database and not in the index, so it can
            # never be retrieved -- and publishing would make the document look
            # answerable when part of it is not.
            unembedded = [c for c in stored if not c.is_embedded]
            step.note("unembedded", str(len(unembedded)))
            if unembedded:
                raise FailedPreconditionError(
                    "That document could not be fully indexed.",
                    log_detail=(
                        f"{len(unembedded)} of {len(stored)} chunks of version "
                        f"{version_id} have no embedding provenance"
                    ),
                )

        async with (
            recorder.step(IngestionStep.PUBLISH),
            self._database.tenant_scope(ctx.tenant_id) as uow,
        ):
            await uow.documents.publish(document_id=document.id, version_id=version_id)

    # --- Helpers -----------------------------------------------------------

    async def _load(self, ctx: CallContext, job_id: str) -> IngestionJob:
        if not is_identifier(job_id):
            raise NotFoundError("That ingestion job does not exist.")

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            job = await uow.ingestion_jobs.get(job_id)

        if job is None:
            raise NotFoundError("That ingestion job does not exist.")

        require_knowledge_base_access(ctx.principal, job.knowledge_base_id, Role.KB_READER)
        return job

    async def _set_status(
        self,
        ctx: CallContext,
        job_id: str,
        status: IngestionStatus,
        step: IngestionStep | None,
        *,
        failure_reason: str = "",
    ) -> None:
        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            await uow.ingestion_jobs.set_status(
                job_id=job_id,
                status=status,
                current_step=step.value if step else None,
                failure_reason=failure_reason,
            )

    @staticmethod
    def _failure_reason(exc: Exception) -> str:
        """Operator-facing failure text.

        A domain error's message was written for a person and is safe. Anything
        else contributes only its type, because an arbitrary exception's text
        can carry an endpoint, a DSN or a fragment of document content.
        """
        from knowledge_platform.domain.errors import DomainError

        if isinstance(exc, DomainError):
            return exc.message
        return f"Ingestion failed: {type(exc).__name__}"

    def _decode(self, token: str, ctx: CallContext) -> Cursor | None:
        if not token:
            return None
        return decode_cursor(token, secret=self._cursor_secret, tenant_id=ctx.tenant_id)

    def _encode(self, cursor: Cursor | None) -> str | None:
        if cursor is None:
            return None
        return encode_cursor(cursor, secret=self._cursor_secret)


class _StepRecorder:
    """Records the start, outcome and attributes of each workflow step.

    A context manager so a step's success or failure is recorded even when it
    raises -- an ingestion that failed without saying where is an ingestion
    nobody can debug.
    """

    def __init__(self, database: Database, tenant_id: str, job_id: str) -> None:
        self._database = database
        self._tenant_id = tenant_id
        self._job_id = job_id

    def step(self, step: IngestionStep) -> _StepContext:
        return _StepContext(self._database, self._tenant_id, self._job_id, step)


class _StepContext:
    def __init__(
        self, database: Database, tenant_id: str, job_id: str, step: IngestionStep
    ) -> None:
        self._database = database
        self._tenant_id = tenant_id
        self._job_id = job_id
        self._step = step
        self._attributes: dict[str, str] = {}
        self._started = datetime.now(UTC)
        self._clock = 0.0

    def note(self, key: str, value: str) -> None:
        """Attach a counter or identifier to this step's record."""
        self._attributes[key] = value

    async def __aenter__(self) -> _StepContext:
        self._clock = time.perf_counter()
        await self._record(IngestionStatus.RUNNING)
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, *_: object) -> None:
        self._attributes["duration_ms"] = str(round((time.perf_counter() - self._clock) * 1000, 1))
        await self._record(
            IngestionStatus.FAILED if exc_type else IngestionStatus.SUCCEEDED,
            finished=True,
        )

    async def _record(self, status: IngestionStatus, *, finished: bool = False) -> None:
        async with self._database.tenant_scope(self._tenant_id) as uow:
            await uow.ingestion_jobs.record_step(
                job_id=self._job_id,
                progress=StepProgress(
                    step=self._step,
                    status=status,
                    started_at=self._started,
                    finished_at=datetime.now(UTC) if finished else None,
                    attributes=dict(self._attributes),
                ),
            )
