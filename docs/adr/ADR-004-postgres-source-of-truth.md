# ADR-004: PostgreSQL as the source of truth

**Status:** Accepted · **Date:** 2026-08-27

## Context

The platform has four stores: PostgreSQL, Qdrant, object storage, and the
embedding model server. Without a stated hierarchy, "where does this fact live"
gets answered differently in different code paths, and eventually two stores
disagree with no rule for which one wins.

## Decision

**PostgreSQL is the canonical transactional source of truth.** Qdrant is a
derived, rebuildable projection. Object storage holds immutable raw bytes.

PostgreSQL holds: users, organizations, memberships, knowledge bases, source
definitions, documents, document versions, chunk metadata, permissions,
ingestion jobs, retrieval records, conversations, citations, audit events,
evaluation datasets, and model configuration.

## Why not the vector database

A vector store is optimized for one operation: approximate nearest-neighbour
search. It is not optimized for, and in several cases cannot express:

- **Multi-row transactions.** "Create a document version and mark the previous
  one superseded" must be atomic. A partial write leaves two current versions.
- **Foreign keys.** A chunk pointing at a deleted document is a bug the database
  should refuse, not one that surfaces as a broken citation months later.
- **Unique constraints.** Deduplication by content hash needs the database to
  reject the second insert, not the application to check first and race.
- **Joins.** "Documents in bases this principal may read, most recent first"
  is a join, not a similarity search.
- **Point-in-time recovery.** Losing an ANN index costs a reindex. Losing the
  document catalogue costs the product.

Treating the index as the record also makes an embedding-model change
catastrophic instead of routine: re-embedding rewrites every vector, and if
those vectors were the only copy of the chunk metadata, the migration is a data
migration rather than a rebuild.

## Consequences

**The index is rebuildable, and this is load-bearing.**

Every Qdrant point references canonical PostgreSQL identifiers. The entire index
can be reconstructed from PostgreSQL plus object storage. This means:

- Qdrant needs no backup.
- A corrupted index is fixed by dropping and rebuilding the collection, which is
  a documented runbook rather than an incident.
- Re-embedding with a new model is a rebuild against existing canonical data.

**Consistency is eventual, and made safe by ordering.**

Writing PostgreSQL and Qdrant cannot be one transaction. The ingestion workflow
resolves it by ordering:

```
PERSIST_METADATA  → write canonical rows, status = INDEXING
UPSERT_VECTORS    → write Qdrant points (idempotent by chunk id)
VALIDATE_INDEX    → confirm the expected points exist
PUBLISH           → status = READY
```

A document is only visible to retrieval at `READY`. A crash anywhere before
`PUBLISH` leaves it invisible, so **partially indexed content is never
answerable**. Retries are safe because every step is idempotent: vectors are
upserted by deterministic chunk id, so a repeated write overwrites rather than
duplicating.

**Indexes are designed deliberately.**

Every index added in Phase 1 gets a written reason. The expected core set:

| Index | Serves |
| --- | --- |
| `documents (tenant_id, knowledge_base_id, created_at DESC)` | The listing query, tenant-first so the security filter is the leading column |
| `documents (tenant_id, content_hash)` unique | Deduplication — the database rejects the duplicate rather than the application racing to check |
| `chunks (document_id, ordinal)` | Expanding a chunk into surrounding context in the Retrieval Inspector |
| `ingestion_jobs (tenant_id, idempotency_key)` unique | Makes `StartIngestion` safe to retry |
| `audit_events (tenant_id, created_at DESC)` | "What happened in this tenant" |

Tenant leads every composite index because every query filters on it. An index
that does not lead with `tenant_id` will not be used by the queries that matter.

**Accepted costs:**

- PostgreSQL is a single point of failure. Mitigated by replication and
  point-in-time recovery in deployment, not by spreading truth across stores.
- Connection count is a real limit — PostgreSQL forks a backend per connection.
  Pool sizes are bounded, and `pool_max_size × replicas` must stay below
  `max_connections`.
