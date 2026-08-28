"""Domain entities and value objects.

Frozen dataclasses, not ORM rows. The distinction matters: an ORM row is
attached to a session and can lazily emit queries when a field is touched,
which makes it impossible to reason about how many round trips a use case
performs. These are inert data.

Every tenant-scoped entity carries `tenant_id`. It is populated from the
authenticated principal, never from client input.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Self


class SourceKind(StrEnum):
    UPLOAD = "upload"
    GIT_REPOSITORY = "git_repository"
    HTTP = "http"


class DocumentStatus(StrEnum):
    """Lifecycle of a document.

    Only READY is visible to retrieval. Every earlier state must stay invisible
    so partially indexed content can never be answered from.
    """

    PENDING = "pending"
    PARSING = "parsing"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"
    DELETED = "deleted"

    @property
    def is_retrievable(self) -> bool:
        return self is DocumentStatus.READY


class IngestionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

    # The content hash was already indexed, so no work was performed. The
    # normal outcome of a duplicate upload, and distinct from both success and
    # failure.
    SKIPPED_DUPLICATE = "skipped_duplicate"

    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self not in (IngestionStatus.QUEUED, IngestionStatus.RUNNING)


class IngestionStep(StrEnum):
    REGISTER_SOURCE = "register_source"
    FETCH = "fetch"
    HASH = "hash"
    DEDUPLICATE = "deduplicate"
    PARSE = "parse"
    NORMALIZE = "normalize"
    CHUNK = "chunk"
    EMBED = "embed"
    SPARSE_INDEX = "sparse_index"
    PERSIST_METADATA = "persist_metadata"
    UPSERT_VECTORS = "upsert_vectors"
    VALIDATE_INDEX = "validate_index"
    PUBLISH = "publish"
    STORE_CONTENT = "store_content"


class AuditResult(StrEnum):
    ALLOWED = "allowed"
    DENIED = "denied"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Tenant:
    id: str
    slug: str
    display_name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class User:
    id: str

    # `subject` is only unique within an issuer, so the pair is the identity.
    issuer: str
    subject: str

    email: str | None
    display_name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class KnowledgeBase:
    id: str
    tenant_id: str
    slug: str
    display_name: str
    description: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    tenant_id: str
    knowledge_base_id: str
    kind: SourceKind
    uri: str
    config: dict[str, object]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SourceLocation:
    """Where a chunk came from inside its source.

    Citations render directly from this, so every field must be derived from
    real parsed content. Zero means "not applicable": a Markdown file has no
    page, a PDF has no line numbers.
    """

    path: str = ""
    page: int = 0
    heading: str = ""
    start_line: int = 0
    end_line: int = 0
    start_offset: int = 0
    end_offset: int = 0
    commit_sha: str = ""
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class DocumentVersion:
    """An immutable snapshot of a document's bytes.

    Re-uploading different content produces version N+1 rather than mutating
    version N, so a citation into version N stays valid forever.
    """

    id: str
    tenant_id: str
    document_id: str
    version: int

    # SHA-256 of the raw bytes, lowercase hex.
    content_hash: str

    size_bytes: int
    media_type: str

    # Key in object storage. The bytes live there; only the pointer lives here.
    object_key: str

    created_at: datetime


@dataclass(frozen=True, slots=True)
class Document:
    id: str
    tenant_id: str
    knowledge_base_id: str
    source_id: str
    path: str
    title: str
    status: DocumentStatus
    failure_reason: str

    # None until the first version is published. This is what keeps a
    # partially-ingested document invisible to retrieval.
    current_version_id: str | None

    created_at: datetime
    updated_at: datetime

    @property
    def is_retrievable(self) -> bool:
        return self.status.is_retrievable and self.current_version_id is not None


@dataclass(frozen=True, slots=True)
class EmbeddingProvenance:
    """Which model produced a chunk's vector.

    Vectors from different models are not comparable: cosine similarity between
    them is a meaningless number that looks like a valid score. A query embedded
    with model X must only search vectors from model X, which is why this is
    persisted rather than assumed from configuration.
    """

    model: str
    dimensions: int
    version: int
    embedded_at: datetime


@dataclass(frozen=True, slots=True)
class Chunk:
    id: str
    tenant_id: str
    knowledge_base_id: str
    document_id: str
    document_version_id: str

    # Position within the version, 0-based.
    ordinal: int

    text: str
    token_count: int
    location: SourceLocation
    metadata: dict[str, str] = field(default_factory=dict)

    # None until the embed step runs.
    embedding: EmbeddingProvenance | None = None

    created_at: datetime | None = None

    @property
    def is_embedded(self) -> bool:
        return self.embedding is not None


@dataclass(frozen=True, slots=True)
class StepProgress:
    step: IngestionStep
    status: IngestionStatus

    # Includes retries. Above 1 on a succeeded step means a retry worked, which
    # is the expected outcome of a transient failure rather than an anomaly.
    attempt_count: int = 0

    started_at: datetime | None = None
    finished_at: datetime | None = None
    failure_reason: str = ""
    attributes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IngestionJob:
    id: str
    tenant_id: str
    knowledge_base_id: str
    source_id: str | None

    # Makes StartIngestion safe to retry: a repeated call with the same key
    # returns this job rather than starting a second workflow.
    idempotency_key: str

    status: IngestionStatus
    current_step: IngestionStep
    failure_reason: str
    created_at: datetime
    updated_at: datetime

    steps: tuple[StepProgress, ...] = ()
    document_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """A security-relevant operation.

    Distinct from a log line: logs are for debugging and may be sampled or
    dropped; audit records are for accountability and must not be. Nothing in
    the application updates or deletes them.
    """

    action: str
    result: AuditResult

    id: int | None = None
    tenant_id: str | None = None
    actor_user_id: str | None = None
    actor_subject: str = ""
    resource_type: str = ""
    resource_id: str = ""
    request_id: str = ""

    # Must never contain document text or secrets.
    detail: dict[str, object] = field(default_factory=dict)

    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Page[T]:
    """One page of a keyset-paginated result.

    `next_cursor` is None when the caller has reached the end. `total_size` is
    -1 when the server declined to count, which a client must render as unknown
    rather than as zero.
    """

    items: tuple[T, ...]
    next_cursor: str | None = None
    total_size: int = -1

    @classmethod
    def empty(cls) -> Self:
        return cls(items=())
