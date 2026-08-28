# ADR-003: Qdrant as the retrieval index

**Status:** Accepted · **Date:** 2026-08-27

## Context

The system needs approximate nearest-neighbour search over chunk embeddings,
with hard filters applied by tenant, knowledge base and document — filters that
are a security boundary, not a convenience. Later phases add sparse retrieval,
fusion and reranking.

## Decision

**Qdrant is the dedicated retrieval index**, reached through a `VectorIndex`
port so it can be swapped or benchmarked against alternatives without touching
application code.

## Alternatives considered

### pgvector

*For:* one fewer service; vector search joins document rows in a single query;
transactional consistency between metadata and vectors for free.

*Against:* filtered ANN is where it struggles. PostgreSQL's planner chooses
between the HNSW index and the filter predicate; when the filter is selective,
it often falls back to a sequential scan, and when it uses the index it may
return fewer than `k` rows after filtering. Our filters are **always** present
because tenant scoping is mandatory, so we would live permanently in the hard
case. Native sparse-vector and hybrid support also lag.

### OpenSearch / Elasticsearch

*For:* mature BM25, so dense and sparse live in one system; strong filtering;
familiar operationally.

*Against:* a JVM service with substantially higher memory and operational
overhead. Its dense vector support, while real, is a newer addition to a
lexical engine rather than its core competence. Overkill before hybrid retrieval
is even implemented.

### Milvus

*For:* very strong at large scale; rich index-type support.

*Against:* the heaviest deployment of the four. Optimizing for a scale we have
not measured is precisely the trap this project avoids.

## Why Qdrant

- **Filtering is a first-class part of the query,** not a post-filter. Payload
  filters are applied during graph traversal, so tenant scoping does not degrade
  recall — the single most important property here, because the filter is a
  security control.
- **Named vectors** allow dense and sparse representations on the same point,
  which is what Phase 7 needs for hybrid retrieval.
- **Payload storage** holds the canonical PostgreSQL IDs plus enough metadata to
  filter, so a search does not need a database round trip to know what it found.
- Single Go binary, modest memory, simple to run in Compose.

## The port

```python
class VectorIndex(Protocol):
    async def upsert(self, points: Sequence[VectorPoint]) -> None: ...
    async def search(
        self, query: Vector, *, filters: RetrievalFilters, limit: int
    ) -> Sequence[ScoredPoint]: ...
    async def delete(self, ids: Sequence[str]) -> None: ...
```

The application layer never imports the Qdrant client. A benchmark harness
(Phase 14) runs the same evaluation set through different implementations and
compares Recall@K, MRR and nDCG without any application change.

## Consequences

**Accepted:**

- One more service to run and back up — though see below, it needs no backup.
- Two systems must be kept consistent. Handled by making the ingestion workflow's
  index write idempotent and by ordering `PUBLISH` after `VALIDATE_INDEX`, so a
  document becomes visible only once its vectors are present.

**Gained:**

- Filtered ANN that stays accurate under mandatory tenant filters.
- A clear path to hybrid retrieval.
- Qdrant is **derived state**. Every point references canonical PostgreSQL IDs
  and the whole index is rebuildable, so it needs no backup and can be dropped
  and rebuilt during an incident.
