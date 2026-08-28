"""Row-to-entity mapping.

Kept separate from the queries so a change to an entity does not require
reading SQL, and vice versa. Every function here is total: it either returns a
fully-populated entity or raises, so a partially-mapped object never escapes.
"""

from __future__ import annotations

from typing import Any, cast

from knowledge_platform.domain.models import (
    AuditEvent,
    AuditResult,
    Chunk,
    Document,
    DocumentStatus,
    DocumentVersion,
    EmbeddingProvenance,
    IngestionJob,
    IngestionStatus,
    IngestionStep,
    KnowledgeBase,
    Source,
    SourceKind,
    SourceLocation,
    StepProgress,
    Tenant,
    User,
)

Row = dict[str, Any]


def to_tenant(row: Row) -> Tenant:
    return Tenant(
        id=str(row["id"]),
        slug=str(row["slug"]),
        display_name=row["display_name"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_user(row: Row) -> User:
    return User(
        id=str(row["id"]),
        issuer=row["issuer"],
        subject=row["subject"],
        email=str(row["email"]) if row["email"] is not None else None,
        display_name=row["display_name"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_knowledge_base(row: Row) -> KnowledgeBase:
    return KnowledgeBase(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        slug=str(row["slug"]),
        display_name=row["display_name"],
        description=row["description"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_source(row: Row) -> Source:
    return Source(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        knowledge_base_id=str(row["knowledge_base_id"]),
        kind=SourceKind(row["kind"]),
        uri=row["uri"],
        config=cast(dict[str, object], row["config"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_document(row: Row) -> Document:
    current = row["current_version_id"]
    return Document(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        knowledge_base_id=str(row["knowledge_base_id"]),
        source_id=str(row["source_id"]),
        path=row["path"],
        title=row["title"],
        status=DocumentStatus(row["status"]),
        failure_reason=row["failure_reason"],
        current_version_id=str(current) if current is not None else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_document_version(row: Row) -> DocumentVersion:
    return DocumentVersion(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        document_id=str(row["document_id"]),
        version=row["version"],
        content_hash=row["content_hash"],
        size_bytes=row["size_bytes"],
        media_type=row["media_type"],
        object_key=row["object_key"],
        created_at=row["created_at"],
    )


def to_chunk(row: Row) -> Chunk:
    # The CHECK constraint on the table guarantees these four columns are
    # either all set or all null, so testing one is enough.
    embedding = (
        EmbeddingProvenance(
            model=row["embedding_model"],
            dimensions=row["embedding_dimensions"],
            version=row["embedding_version"],
            embedded_at=row["embedded_at"],
        )
        if row["embedding_model"] is not None
        else None
    )

    return Chunk(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        knowledge_base_id=str(row["knowledge_base_id"]),
        document_id=str(row["document_id"]),
        document_version_id=str(row["document_version_id"]),
        ordinal=row["ordinal"],
        text=row["text"],
        token_count=row["token_count"],
        location=SourceLocation(
            path=row["path"],
            page=row["page"],
            heading=row["heading"],
            start_line=row["start_line"],
            end_line=row["end_line"],
            start_offset=row["start_offset"],
            end_offset=row["end_offset"],
            commit_sha=row["commit_sha"],
            source_uri=row["source_uri"],
        ),
        metadata=cast(dict[str, str], row["metadata"]),
        embedding=embedding,
        created_at=row["created_at"],
    )


def to_step_progress(row: Row) -> StepProgress:
    return StepProgress(
        step=IngestionStep(row["step"]),
        status=IngestionStatus(row["status"]),
        attempt_count=row["attempt_count"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        failure_reason=row["failure_reason"],
        attributes=cast(dict[str, str], row["attributes"]),
    )


def to_ingestion_job(
    row: Row,
    *,
    steps: tuple[StepProgress, ...] = (),
    document_ids: tuple[str, ...] = (),
) -> IngestionJob:
    source = row["source_id"]
    return IngestionJob(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        knowledge_base_id=str(row["knowledge_base_id"]),
        source_id=str(source) if source is not None else None,
        idempotency_key=row["idempotency_key"],
        status=IngestionStatus(row["status"]),
        current_step=IngestionStep(row["current_step"]),
        failure_reason=row["failure_reason"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        steps=steps,
        document_ids=document_ids,
    )


def to_audit_event(row: Row) -> AuditEvent:
    tenant = row["tenant_id"]
    actor = row["actor_user_id"]
    return AuditEvent(
        id=row["id"],
        tenant_id=str(tenant) if tenant is not None else None,
        actor_user_id=str(actor) if actor is not None else None,
        actor_subject=row["actor_subject"],
        action=row["action"],
        resource_type=row["resource_type"],
        resource_id=row["resource_id"],
        request_id=row["request_id"],
        result=AuditResult(row["result"]),
        detail=cast(dict[str, object], row["detail"]),
        created_at=row["created_at"],
    )
