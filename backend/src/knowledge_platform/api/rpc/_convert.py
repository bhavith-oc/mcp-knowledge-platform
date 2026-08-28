"""Domain entity to Protobuf message conversion.

Kept out of the handlers so a handler reads as "authenticate, delegate,
convert" and nothing else. Every function here is total: it maps a fully
populated entity, so a half-filled message never reaches the wire.
"""

from __future__ import annotations

from datetime import UTC, datetime

from google.protobuf.timestamp_pb2 import Timestamp
from knowledge.v1 import (
    admin_service_pb2,
    common_pb2,
    ingestion_service_pb2,
    knowledge_service_pb2,
)

from knowledge_platform.domain import retrieval
from knowledge_platform.domain.health import DependencyHealth, ServingStatus
from knowledge_platform.domain.models import (
    Chunk,
    Document,
    DocumentStatus,
    IngestionJob,
    IngestionStatus,
    IngestionStep,
    KnowledgeBase,
)

_DOCUMENT_STATUS: dict[DocumentStatus, common_pb2.DocumentStatus] = {
    DocumentStatus.PENDING: common_pb2.DOCUMENT_STATUS_PENDING,
    DocumentStatus.PARSING: common_pb2.DOCUMENT_STATUS_PARSING,
    DocumentStatus.EMBEDDING: common_pb2.DOCUMENT_STATUS_EMBEDDING,
    DocumentStatus.INDEXING: common_pb2.DOCUMENT_STATUS_INDEXING,
    DocumentStatus.READY: common_pb2.DOCUMENT_STATUS_READY,
    DocumentStatus.FAILED: common_pb2.DOCUMENT_STATUS_FAILED,
    DocumentStatus.DELETED: common_pb2.DOCUMENT_STATUS_DELETED,
}

# The reverse direction drops UNSPECIFIED deliberately: it means "the client
# did not set this field", which is a filter of "any status", not a status.
_DOCUMENT_STATUS_FROM_PROTO: dict[common_pb2.DocumentStatus, DocumentStatus] = {
    proto: domain for domain, proto in _DOCUMENT_STATUS.items()
}

_SERVING_STATUS: dict[ServingStatus, admin_service_pb2.ServingStatus] = {
    ServingStatus.HEALTHY: admin_service_pb2.SERVING_STATUS_HEALTHY,
    ServingStatus.DEGRADED: admin_service_pb2.SERVING_STATUS_DEGRADED,
    ServingStatus.UNHEALTHY: admin_service_pb2.SERVING_STATUS_UNHEALTHY,
}


def to_timestamp(value: datetime | None) -> Timestamp | None:
    """None stays None, so an unset time decodes as unset rather than the epoch."""
    if value is None:
        return None
    ts = Timestamp()
    ts.FromDatetime(value)
    return ts


def document_status_from_proto(
    value: common_pb2.DocumentStatus,
) -> DocumentStatus | None:
    """None means "no status filter", which is what UNSPECIFIED encodes."""
    return _DOCUMENT_STATUS_FROM_PROTO.get(value)


def knowledge_base_to_proto(kb: KnowledgeBase) -> common_pb2.KnowledgeBase:
    return common_pb2.KnowledgeBase(
        id=kb.id,
        # Echoing the resolved tenant is safe and useful. Accepting one would
        # not be, which is why no request message has the field.
        tenant_id=kb.tenant_id,
        slug=kb.slug,
        display_name=kb.display_name,
        description=kb.description,
        created_at=to_timestamp(kb.created_at),
        updated_at=to_timestamp(kb.updated_at),
    )


def document_to_proto(document: Document) -> common_pb2.Document:
    return common_pb2.Document(
        id=document.id,
        tenant_id=document.tenant_id,
        knowledge_base_id=document.knowledge_base_id,
        source_id=document.source_id,
        title=document.title,
        path=document.path,
        status=_DOCUMENT_STATUS[document.status],
        failure_reason=document.failure_reason,
        created_at=to_timestamp(document.created_at),
        updated_at=to_timestamp(document.updated_at),
    )


def serving_status_to_proto(status: ServingStatus) -> admin_service_pb2.ServingStatus:
    return _SERVING_STATUS[status]


def dependency_to_proto(health: DependencyHealth) -> admin_service_pb2.DependencyHealth:
    return admin_service_pb2.DependencyHealth(
        name=health.name,
        status=_SERVING_STATUS[health.status],
        latency_ms=health.latency_ms,
        # Already the exception type only, never its message: a driver error
        # routinely embeds a DSN, and this response reaches an operator's
        # browser.
        detail=health.detail,
    )


def page_response(next_token: str | None) -> common_pb2.PageResponse:
    return common_pb2.PageResponse(
        next_page_token=next_token or "",
        # -1 is "unknown". Counting every matching row is expensive, and
        # returning 0 would be a lie the client renders as "no results".
        total_size=-1,
    )


_INGESTION_STATUS: dict[IngestionStatus, ingestion_service_pb2.IngestionStatus] = {
    IngestionStatus.QUEUED: ingestion_service_pb2.INGESTION_STATUS_QUEUED,
    IngestionStatus.RUNNING: ingestion_service_pb2.INGESTION_STATUS_RUNNING,
    IngestionStatus.SUCCEEDED: ingestion_service_pb2.INGESTION_STATUS_SUCCEEDED,
    IngestionStatus.FAILED: ingestion_service_pb2.INGESTION_STATUS_FAILED,
    IngestionStatus.SKIPPED_DUPLICATE: ingestion_service_pb2.INGESTION_STATUS_SKIPPED_DUPLICATE,
    IngestionStatus.CANCELLED: ingestion_service_pb2.INGESTION_STATUS_CANCELLED,
}

_INGESTION_STATUS_FROM_PROTO: dict[ingestion_service_pb2.IngestionStatus, IngestionStatus] = {
    proto: domain for domain, proto in _INGESTION_STATUS.items()
}

_INGESTION_STEP: dict[IngestionStep, ingestion_service_pb2.IngestionStep] = {
    IngestionStep.REGISTER_SOURCE: ingestion_service_pb2.INGESTION_STEP_REGISTER_SOURCE,
    IngestionStep.FETCH: ingestion_service_pb2.INGESTION_STEP_FETCH,
    IngestionStep.HASH: ingestion_service_pb2.INGESTION_STEP_HASH,
    IngestionStep.DEDUPLICATE: ingestion_service_pb2.INGESTION_STEP_DEDUPLICATE,
    IngestionStep.PARSE: ingestion_service_pb2.INGESTION_STEP_PARSE,
    IngestionStep.NORMALIZE: ingestion_service_pb2.INGESTION_STEP_NORMALIZE,
    IngestionStep.CHUNK: ingestion_service_pb2.INGESTION_STEP_CHUNK,
    IngestionStep.EMBED: ingestion_service_pb2.INGESTION_STEP_EMBED,
    IngestionStep.SPARSE_INDEX: ingestion_service_pb2.INGESTION_STEP_SPARSE_INDEX,
    IngestionStep.PERSIST_METADATA: ingestion_service_pb2.INGESTION_STEP_PERSIST_METADATA,
    IngestionStep.UPSERT_VECTORS: ingestion_service_pb2.INGESTION_STEP_UPSERT_VECTORS,
    IngestionStep.VALIDATE_INDEX: ingestion_service_pb2.INGESTION_STEP_VALIDATE_INDEX,
    IngestionStep.PUBLISH: ingestion_service_pb2.INGESTION_STEP_PUBLISH,
    IngestionStep.STORE_CONTENT: ingestion_service_pb2.INGESTION_STEP_STORE_CONTENT,
}


def ingestion_status_from_proto(
    value: ingestion_service_pb2.IngestionStatus,
) -> IngestionStatus | None:
    """None means "no status filter", which is what UNSPECIFIED encodes."""
    return _INGESTION_STATUS_FROM_PROTO.get(value)


def ingestion_job_to_proto(job: IngestionJob) -> ingestion_service_pb2.IngestionJob:
    return ingestion_service_pb2.IngestionJob(
        id=job.id,
        tenant_id=job.tenant_id,
        knowledge_base_id=job.knowledge_base_id,
        source_id=job.source_id or "",
        source_kind=common_pb2.SOURCE_KIND_UPLOAD,
        status=_INGESTION_STATUS[job.status],
        current_step=_INGESTION_STEP[job.current_step],
        steps=[
            ingestion_service_pb2.StepProgress(
                step=_INGESTION_STEP[progress.step],
                status=_INGESTION_STATUS[progress.status],
                started_at=to_timestamp(progress.started_at),
                finished_at=to_timestamp(progress.finished_at),
                attempt_count=progress.attempt_count,
                failure_reason=progress.failure_reason,
                attributes=progress.attributes,
            )
            for progress in job.steps
        ],
        document_ids=list(job.document_ids),
        idempotency_key=job.idempotency_key,
        failure_reason=job.failure_reason,
        created_at=to_timestamp(job.created_at),
        updated_at=to_timestamp(job.updated_at),
    )


_RETRIEVAL_MODE_FROM_PROTO: dict[knowledge_service_pb2.RetrievalMode, retrieval.RetrievalMode] = {
    knowledge_service_pb2.RETRIEVAL_MODE_DENSE: retrieval.RetrievalMode.DENSE,
    knowledge_service_pb2.RETRIEVAL_MODE_SPARSE: retrieval.RetrievalMode.SPARSE,
    knowledge_service_pb2.RETRIEVAL_MODE_HYBRID: retrieval.RetrievalMode.HYBRID,
}

_RETRIEVAL_MODE: dict[retrieval.RetrievalMode, knowledge_service_pb2.RetrievalMode] = {
    domain: proto for proto, domain in _RETRIEVAL_MODE_FROM_PROTO.items()
}

_RETRIEVAL_STAGE: dict[retrieval.RetrievalStage, knowledge_service_pb2.RetrievalStage] = {
    retrieval.RetrievalStage.NORMALIZE: knowledge_service_pb2.RETRIEVAL_STAGE_NORMALIZE,
    retrieval.RetrievalStage.EMBED: knowledge_service_pb2.RETRIEVAL_STAGE_EMBED,
    retrieval.RetrievalStage.DENSE_SEARCH: knowledge_service_pb2.RETRIEVAL_STAGE_DENSE_SEARCH,
    retrieval.RetrievalStage.SPARSE_SEARCH: knowledge_service_pb2.RETRIEVAL_STAGE_SPARSE_SEARCH,
    retrieval.RetrievalStage.FUSION: knowledge_service_pb2.RETRIEVAL_STAGE_FUSION,
    retrieval.RetrievalStage.RERANK: knowledge_service_pb2.RETRIEVAL_STAGE_RERANK,
    retrieval.RetrievalStage.POLICY_FILTER: knowledge_service_pb2.RETRIEVAL_STAGE_POLICY_FILTER,
    retrieval.RetrievalStage.CONTEXT_BUILD: knowledge_service_pb2.RETRIEVAL_STAGE_CONTEXT_BUILD,
    retrieval.RetrievalStage.GENERATE: knowledge_service_pb2.RETRIEVAL_STAGE_GENERATE,
}


def retrieval_mode_from_proto(
    value: knowledge_service_pb2.RetrievalMode,
) -> retrieval.RetrievalMode:
    """UNSPECIFIED means dense, the only mode implemented.

    A default rather than a rejection: a client that does not care which
    strategy runs should not have to name one, and the server picking its
    baseline is the least surprising answer.
    """
    return _RETRIEVAL_MODE_FROM_PROTO.get(value, retrieval.RetrievalMode.DENSE)


def retrieval_filter_from_proto(
    value: knowledge_service_pb2.RetrievalFilter,
) -> retrieval.RetrievalFilter:
    return retrieval.RetrievalFilter(
        knowledge_base_ids=tuple(value.knowledge_base_ids),
        document_ids=tuple(value.document_ids),
        metadata=dict(value.metadata),
        # An unset Timestamp decodes as the epoch, which as a filter would mean
        # "everything" -- harmless, but it would also appear in a trace as a
        # constraint that was never requested.
        created_after=value.created_after.ToDatetime(tzinfo=UTC)
        if value.HasField("created_after")
        else None,
    )


def chunk_to_proto(chunk: Chunk) -> common_pb2.Chunk:
    return common_pb2.Chunk(
        id=chunk.id,
        document_id=chunk.document_id,
        knowledge_base_id=chunk.knowledge_base_id,
        ordinal=chunk.ordinal,
        text=chunk.text,
        location=common_pb2.SourceLocation(
            path=chunk.location.path,
            page=chunk.location.page,
            heading=chunk.location.heading,
            start_line=chunk.location.start_line,
            end_line=chunk.location.end_line,
            start_offset=chunk.location.start_offset,
            end_offset=chunk.location.end_offset,
            commit_sha=chunk.location.commit_sha,
            source_uri=chunk.location.source_uri,
        ),
        metadata=chunk.metadata,
    )


def scored_chunk_to_proto(scored: retrieval.ScoredChunk) -> knowledge_service_pb2.ScoredChunk:
    return knowledge_service_pb2.ScoredChunk(
        chunk=chunk_to_proto(scored.chunk),
        score=scored.score,
        rank=scored.rank,
        stage=_RETRIEVAL_STAGE[scored.stage],
    )


def retrieval_trace_to_proto(
    trace: retrieval.RetrievalTrace,
) -> knowledge_service_pb2.RetrievalTrace:
    return knowledge_service_pb2.RetrievalTrace(
        retrieval_id=trace.retrieval_id,
        original_query=trace.original_query,
        normalized_query=trace.normalized_query,
        mode=_RETRIEVAL_MODE[trace.mode],
        stages=[
            knowledge_service_pb2.StageTrace(
                stage=_RETRIEVAL_STAGE[stage.stage],
                # The contract carries whole milliseconds; the trace measures
                # fractions. Rounding here rather than in the domain keeps the
                # precision available to logs and to the Phase 6 inspector.
                duration_ms=round(stage.duration_ms),
                input_count=stage.input_count,
                output_count=stage.output_count,
                candidates=[scored_chunk_to_proto(c) for c in stage.candidates],
                attributes=stage.attributes,
            )
            for stage in trace.stages
        ],
        total_duration_ms=round(trace.total_duration_ms),
        embedding_model=trace.embedding_model,
        reranker_model=trace.reranker_model,
    )
