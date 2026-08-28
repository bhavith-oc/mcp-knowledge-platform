"""Rebuild the vector index from canonical data.

This is the operation that makes "Qdrant is derived, not authoritative"
(ADR-004) a fact rather than an aspiration. Losing the index costs the time
this takes and nothing else, which is what allows it to be dropped and rebuilt
after a model change, a corruption, or a version upgrade.

Streams in batches rather than loading a knowledge base into memory: rebuilding
a large corpus is a routine operation, not an emergency, and it must not need a
machine sized for the whole thing.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from knowledge_platform.application.ingestion import EMBEDDING_VERSION
from knowledge_platform.domain.ports import (
    Database,
    EmbeddingProvider,
    VectorIndex,
    VectorRecord,
)
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ReindexReport:
    tenant_id: str
    knowledge_base_id: str
    chunks: int
    vectors: int
    batches: int
    duration_seconds: float


async def reindex_knowledge_base(
    database: Database,
    embedder: EmbeddingProvider,
    index: VectorIndex,
    *,
    tenant_id: str,
    knowledge_base_id: str,
    batch_size: int = 128,
) -> ReindexReport:
    """Re-embed and re-upsert every chunk of one knowledge base.

    Deliberately **not** destructive. Points are keyed on chunk id, so an
    upsert overwrites the existing point in place; there is no window during
    which the knowledge base is unsearchable. A chunk that has since been
    deleted from PostgreSQL leaves a stale point, which the caller removes by
    dropping the collection first when that is what it wants.
    """
    started = time.perf_counter()
    model = embedder.describe()
    await index.ensure_collection(dimensions=model.dimensions, model=model.name)

    chunks = vectors = batches = 0

    async with database.tenant_scope(tenant_id) as uow:
        async for batch in uow.chunks.iter_for_reindex(
            knowledge_base_id=knowledge_base_id, batch_size=batch_size
        ):
            if not batch:
                continue

            embedded = await embedder.embed_documents([c.text for c in batch])
            written = await index.upsert(
                [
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
                    for chunk, vector in zip(batch, embedded.vectors, strict=True)
                ]
            )
            await uow.chunks.record_embedding(
                chunk_ids=[c.id for c in batch],
                model=model.name,
                dimensions=model.dimensions,
                version=EMBEDDING_VERSION,
            )

            chunks += len(batch)
            vectors += written
            batches += 1
            _log.info("reindex_batch", batch=batches, chunks=chunks)

    report = ReindexReport(
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        chunks=chunks,
        vectors=vectors,
        batches=batches,
        duration_seconds=round(time.perf_counter() - started, 2),
    )
    _log.info("reindex_complete", **{k: getattr(report, k) for k in ("chunks", "vectors")})
    return report
