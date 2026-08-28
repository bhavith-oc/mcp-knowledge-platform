"""Ports: the interfaces the application layer depends on.

Every external system is reached through one of these. The application layer
imports only from `domain`, so it never learns whether documents live in
PostgreSQL or whether vectors live in Qdrant — which is what allows an adapter
to be swapped or benchmarked without touching a use case.

`Protocol` rather than an abstract base class: an implementation does not have
to inherit anything, so a test fake is an ordinary class and adapters stay
free of a dependency on this module at runtime.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import TracebackType
from typing import Protocol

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
    Tenant,
    User,
)
from knowledge_platform.domain.pagination import Cursor


class UnitOfWork(Protocol):
    """A transaction scoped to exactly one tenant.

    Two things happen when one is opened: a database transaction begins, and
    the tenant is bound to the session so row-level security applies. Every
    repository reached through it is therefore filtered by the database itself,
    not only by the query the application wrote.

    Repositories are exposed as attributes rather than constructed separately,
    so it is impossible to use one outside a transaction.
    """

    @property
    def tenant_id(self) -> str: ...

    @property
    def knowledge_bases(self) -> KnowledgeBaseRepository: ...

    @property
    def sources(self) -> SourceRepository: ...

    @property
    def documents(self) -> DocumentRepository: ...

    @property
    def chunks(self) -> ChunkRepository: ...

    @property
    def ingestion_jobs(self) -> IngestionJobRepository: ...

    @property
    def audit(self) -> AuditRepository: ...


class TenantScope(Protocol):
    """The async context manager `Database.tenant_scope` returns.

    Spelled out structurally rather than as `AbstractAsyncContextManager`,
    because `@asynccontextmanager` produces a `_AsyncGeneratorContextManager`,
    which type checkers do not accept as a subtype of the abstract class even
    when the type arguments match exactly. Declaring the two methods the
    caller actually uses keeps the port implementable by anything with the
    right shape -- including a test fake that is not a generator at all.
    """

    async def __aenter__(self) -> UnitOfWork: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool | None: ...


class Database(Protocol):
    """Entry point to persistence. Held by the composition root."""

    def tenant_scope(self, tenant_id: str) -> TenantScope:
        """Open a tenant-scoped transaction.

        Commits on clean exit, rolls back on exception. The tenant identifier
        must come from an authenticated principal; there is no code path that
        accepts one from a request body.
        """
        ...

    async def ping(self) -> str:
        """Readiness probe. Returns a short detail string or raises."""
        ...


class ObjectStore(Protocol):
    """S3-compatible storage for raw document bytes.

    Documents are large and binary. Storing them in PostgreSQL would bloat the
    table, the backups and the write-ahead log, and every byte would have to
    pass through the application to reach a client. The database holds the key;
    this holds the bytes.

    Only standard S3 semantics are used, so MinIO locally and AWS S3 in
    production are interchangeable.
    """

    async def put(
        self, key: str, content: bytes, *, content_type: str, metadata: dict[str, str] | None = None
    ) -> None:
        """Write an object. Overwrites if the key exists.

        Safe to retry: the same key and the same bytes produce the same result,
        which is what lets the ingestion step run again after a crash.
        """
        ...

    async def get(self, key: str) -> bytes:
        """Read an object. Raises `NotFoundError` if the key is absent."""
        ...

    async def delete(self, key: str) -> None:
        """Remove an object. Succeeds whether or not the key existed."""
        ...

    async def exists(self, key: str) -> bool: ...

    async def ping(self) -> str:
        """Readiness probe. Returns a short detail string or raises."""
        ...


@dataclass(frozen=True, slots=True)
class EmbeddingModel:
    """What the embedding server is actually serving.

    Read from the server rather than from configuration, so a mismatch between
    what is deployed and what is configured is detected at startup instead of
    producing vectors of the wrong dimensionality at ingestion time.
    """

    name: str
    dimensions: int

    # Hard input bound. Text above it is truncated or rejected by the server,
    # depending on how it is configured -- either way the caller needs the
    # number to reason about it.
    max_input_tokens: int


@dataclass(frozen=True, slots=True)
class EmbeddingBatch:
    vectors: tuple[tuple[float, ...], ...]

    # Tokens the server actually consumed. The only signal available about how
    # much of a long input was really embedded.
    prompt_tokens: int


class EmbeddingProvider(Protocol):
    """Turns text into vectors.

    Two methods rather than one, because the operations differ. Documents are
    embedded in bulk at ingestion time and latency barely matters; a query is
    embedded once, on a request thread, and latency is the whole budget.
    Several model families also require an instruction prefix on the query and
    not on the document, which only a split interface can express.
    """

    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch:
        """Embed passages for indexing. Batched by the implementation."""
        ...

    async def embed_query(self, text: str) -> tuple[float, ...]:
        """Embed one query for search."""
        ...

    def describe(self) -> EmbeddingModel:
        """The model in use. Available after `open()`."""
        ...

    async def ping(self) -> str: ...


@dataclass(frozen=True, slots=True)
class VectorRecord:
    """One chunk, projected into the vector index.

    The payload duplicates identifiers that PostgreSQL already holds. That is
    deliberate: filtering has to happen inside the index, before scoring, or a
    tenant filter becomes a post-filter that can return an empty page while
    matches exist further down the list.
    """

    chunk_id: str
    tenant_id: str
    knowledge_base_id: str
    document_id: str
    document_version_id: str
    ordinal: int
    vector: tuple[float, ...]
    metadata: dict[str, str] = field(default_factory=dict)
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class VectorMatch:
    chunk_id: str
    score: float


class VectorIndex(Protocol):
    """A derived, rebuildable projection of the chunk table.

    Never the system of record. Every method is keyed on identifiers that
    PostgreSQL owns, so the entire index can be discarded and rebuilt from
    canonical data -- see ADR-004.
    """

    async def ensure_collection(self, *, dimensions: int, model: str) -> None:
        """Create the collection and its payload indexes if absent.

        Idempotent. Refuses to reuse a collection whose dimensionality or model
        differs: vectors from different models are not comparable, and mixing
        them produces scores that look valid and mean nothing.
        """
        ...

    async def upsert(self, records: Sequence[VectorRecord]) -> int:
        """Write or overwrite points. Returns the number written.

        Keyed on chunk id, so re-running an embed step overwrites rather than
        duplicating.
        """
        ...

    async def search(
        self,
        *,
        vector: Sequence[float],
        tenant_id: str,
        limit: int,
        knowledge_base_ids: Sequence[str] = (),
        document_ids: Sequence[str] = (),
        metadata: dict[str, str] | None = None,
        created_after: datetime | None = None,
    ) -> Sequence[VectorMatch]:
        """Nearest neighbours, filtered inside the index.

        `tenant_id` is required and has no default. There is no way to call
        this without a tenant, which is the point: the index has no equivalent
        of row-level security, so the filter is the boundary.
        """
        ...

    async def delete_document(self, *, tenant_id: str, document_id: str) -> int:
        """Remove every point for one document. Returns the number removed."""
        ...

    async def delete_version(self, *, tenant_id: str, document_version_id: str) -> int:
        """Remove every point for one version, so a superseded version stops
        being retrievable while its rows and bytes survive for citations."""
        ...

    async def count(self, *, tenant_id: str | None = None) -> int:
        """Points in the collection, optionally for one tenant."""
        ...

    async def drop_collection(self) -> None:
        """Delete the whole collection.

        Safe only because the index is derived: everything needed to rebuild it
        lives in PostgreSQL and object storage. Still the one destructive
        operation here, so it is never called on an application path -- only by
        an operator asking for it.
        """
        ...

    async def ping(self) -> str: ...


class TenantRepository(Protocol):
    """Tenants are not row-level secured, so this is reached outside a scope.

    Used during principal construction, before a tenant is known.
    """

    async def get_by_id(self, tenant_id: str) -> Tenant | None: ...
    async def get_by_slug(self, slug: str) -> Tenant | None: ...

    async def list_all(self) -> list[Tenant]:
        """Every tenant. Operator commands only -- never reachable over RPC."""
        ...

    async def create(self, *, slug: str, display_name: str) -> Tenant: ...


class UserRepository(Protocol):
    """Users are global: one person may belong to several tenants."""

    async def get_by_subject(self, *, issuer: str, subject: str) -> User | None: ...
    async def upsert_from_identity(
        self, *, issuer: str, subject: str, email: str | None, display_name: str
    ) -> User:
        """Create or refresh a user from a verified token.

        Called on every login, so it must be idempotent: the same identity
        seen twice yields one row.
        """
        ...

    async def load_authorization(self, *, user_id: str, tenant_id: str) -> AuthorizationGrants:
        """Every role this user holds in this tenant.

        Loaded from the database rather than read from a token, because grants
        change more often than a token's lifetime and a grant carried in a
        token cannot be revoked before it expires.
        """
        ...


class AuthorizationGrants(Protocol):
    """Roles resolved for one user in one tenant."""

    @property
    def org_roles(self) -> frozenset[str]: ...

    @property
    def kb_roles(self) -> dict[str, frozenset[str]]: ...


class KnowledgeBaseRepository(Protocol):
    async def get(self, knowledge_base_id: str) -> KnowledgeBase | None: ...
    async def get_by_slug(self, slug: str) -> KnowledgeBase | None: ...

    async def list(
        self, *, limit: int, cursor: Cursor | None = None
    ) -> tuple[Sequence[KnowledgeBase], Cursor | None]:
        """One page, plus the cursor for the next.

        Returns a cursor rather than an encoded token: encoding needs a signing
        secret, which is a transport concern and does not belong in a
        repository.
        """
        ...

    async def create(
        self, *, slug: str, display_name: str, description: str = ""
    ) -> KnowledgeBase: ...


class SourceRepository(Protocol):
    async def get(self, source_id: str) -> Source | None: ...

    async def ensure(
        self,
        *,
        knowledge_base_id: str,
        kind: str,
        uri: str = "",
        config: dict[str, object] | None = None,
    ) -> Source:
        """Return the source for a location, creating it if absent.

        Idempotent by (knowledge_base_id, kind, uri). A source names *where*
        content comes from, so re-ingesting the same location must reuse it --
        otherwise each run produces a new source, and the document identity
        that depends on it fragments.
        """
        ...


class DocumentRepository(Protocol):
    async def get(self, document_id: str) -> Document | None: ...

    async def list(
        self,
        *,
        limit: int,
        knowledge_base_id: str | None = None,
        status: DocumentStatus | None = None,
        cursor: Cursor | None = None,
    ) -> tuple[Sequence[Document], Cursor | None]: ...

    async def upsert(
        self,
        *,
        knowledge_base_id: str,
        source_id: str,
        path: str,
        title: str = "",
    ) -> Document:
        """Create the document identity for a path, or return the existing one.

        Idempotent by `(source_id, path)`, enforced by a unique constraint. The
        database rejects the duplicate rather than the application checking
        first and inserting second, which would race with a concurrent
        identical ingestion.
        """
        ...

    async def add_version(
        self,
        *,
        document_id: str,
        content_hash: str,
        size_bytes: int,
        media_type: str,
        object_key: str,
    ) -> tuple[DocumentVersion, bool]:
        """Add a version, or return the existing one for identical bytes.

        The boolean is True when a new version was created. False means the
        same content hash was already stored, which is the normal outcome of
        re-uploading an unchanged file.
        """
        ...

    async def get_version(self, version_id: str) -> DocumentVersion | None: ...

    async def list_versions(self, document_id: str) -> Sequence[DocumentVersion]:
        """Every version of a document, oldest first."""
        ...

    async def find_by_content_hash(
        self, *, knowledge_base_id: str, content_hash: str
    ) -> Sequence[DocumentVersion]:
        """Cross-document deduplication within a knowledge base."""
        ...

    async def set_status(
        self, *, document_id: str, status: DocumentStatus, failure_reason: str = ""
    ) -> None: ...

    async def publish(self, *, document_id: str, version_id: str) -> None:
        """Make a version live and mark the document READY.

        The last step of ingestion, and the only one that makes content
        visible to retrieval. Everything before it leaves the document
        invisible, which is what stops partial ingestion from being answerable.
        """
        ...


class ChunkRepository(Protocol):
    async def get(self, chunk_id: str) -> Chunk | None: ...

    async def get_many(self, chunk_ids: Sequence[str]) -> Sequence[Chunk]:
        """Load several chunks in one round trip. Order is not preserved.

        Retrieval resolves a whole page of candidates at once; looping `get`
        would make round trips proportional to the candidate count on a
        latency-bound path.
        """
        ...

    async def replace_for_version(
        self, *, document_version_id: str, chunks: Sequence[Chunk]
    ) -> int:
        """Replace every chunk of a version. Returns the number written.

        Replace rather than append, so a re-run of the chunk step is
        idempotent: retrying cannot double the chunks of a version.
        """
        ...

    async def list_for_version(self, document_version_id: str) -> Sequence[Chunk]: ...

    async def neighbours(
        self, *, chunk_id: str, before: int = 1, after: int = 1
    ) -> Sequence[Chunk]:
        """Chunks surrounding one chunk, for the Retrieval Inspector."""
        ...

    def iter_for_reindex(
        self, *, knowledge_base_id: str, batch_size: int = 500
    ) -> AsyncIterator[Sequence[Chunk]]:
        """Stream chunks in batches, for rebuilding the vector index.

        Declared without `async`, because an async generator function returns
        its iterator directly rather than a coroutine that yields one. Writing
        `async def` here would demand `await repo.iter_for_reindex(...)`, which
        no implementation can satisfy.

        Batched and streamed because a large knowledge base does not fit in
        memory, and rebuilding the index is a routine operation rather than an
        emergency.
        """
        ...

    async def record_embedding(
        self,
        *,
        chunk_ids: Sequence[str],
        model: str,
        dimensions: int,
        version: int,
    ) -> None: ...


class IngestionJobRepository(Protocol):
    async def get(self, job_id: str) -> IngestionJob | None: ...

    async def list(
        self,
        *,
        limit: int,
        knowledge_base_id: str | None = None,
        status: IngestionStatus | None = None,
        cursor: Cursor | None = None,
    ) -> tuple[Sequence[IngestionJob], Cursor | None]: ...

    async def create_or_get(
        self, *, knowledge_base_id: str, idempotency_key: str, source_id: str | None = None
    ) -> tuple[IngestionJob, bool]:
        """Start a job, or return the existing one for this idempotency key.

        The boolean is True when a job was created. This is what makes
        StartIngestion safe to retry after a timeout: the client cannot know
        whether the first attempt arrived, and with a key it does not need to.
        """
        ...

    async def record_step(self, *, job_id: str, progress: StepProgress) -> None:
        """Upsert one step's progress.

        Upsert rather than insert, so a retried step updates its own row
        instead of appending a second one.
        """
        ...

    async def set_status(
        self,
        *,
        job_id: str,
        status: IngestionStatus,
        current_step: str | None = None,
        failure_reason: str = "",
    ) -> None: ...

    async def attach_document(self, *, job_id: str, document_id: str) -> None: ...


class AuditRepository(Protocol):
    async def record(self, event: AuditEvent) -> None:
        """Append one audit event.

        Append-only: there is deliberately no update or delete on this port.
        """
        ...

    async def list(
        self, *, limit: int, cursor: Cursor | None = None
    ) -> tuple[Sequence[AuditEvent], Cursor | None]: ...
