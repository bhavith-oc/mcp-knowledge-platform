# Architecture Decision Records

Each ADR records one decision, the context that forced it, the alternatives that
were genuinely considered, and the consequences accepted.

An ADR is written when a choice would otherwise be re-litigated every few
months, or when the reasoning would be invisible from the code alone.

| ADR | Decision | Status |
| --- | --- | --- |
| [001](ADR-001-protobuf-connectrpc.md) | Protobuf and ConnectRPC as the application contract | Accepted |
| [002](ADR-002-no-graphql-initially.md) | No GraphQL initially | Accepted |
| [003](ADR-003-qdrant-vs-pgvector-vs-opensearch.md) | Qdrant as the retrieval index | Accepted |
| [004](ADR-004-postgres-source-of-truth.md) | PostgreSQL as the source of truth | Accepted |
| [005](ADR-005-dbos-vs-celery-redis.md) | DBOS for durable workflows, not Celery/Redis | Accepted |
| [006](ADR-006-stateless-mcp.md) | Stateless MCP 2026-07-28 | Accepted |
| [007](ADR-007-mcp-as-protocol-adapter.md) | MCP as a protocol adapter, not a second implementation | Accepted |
| [008](ADR-008-openai-compatible-model-interfaces.md) | OpenAI-compatible model interfaces | Accepted |
| [009](ADR-009-tenant-aware-retrieval.md) | Tenant scope derived from the principal | Accepted |
| [010](ADR-010-retrieval-evaluation-strategy.md) | Measured retrieval evaluation | Accepted |
| [011](ADR-011-sql-migrations.md) | Plain SQL migrations with a small runner | Accepted |
| [012](ADR-012-row-level-security.md) | Row-level security as a second isolation layer | Accepted |
| [013](ADR-013-structured-error-details.md) | Structured error details as Protobuf messages | Accepted |
| [014](ADR-014-content-addressed-object-keys.md) | Content-addressed object storage keys | Accepted |
| [015](ADR-015-embedding-provenance.md) | Embedding provenance is persisted, not assumed | Accepted |
| [016](ADR-016-filter-inside-the-index.md) | Tenant and scope filters applied inside the index | Accepted |

Statuses: **Proposed**, **Accepted**, **Superseded by ADR-NNN**, **Deprecated**.
An accepted ADR is never edited to change its decision — a new ADR supersedes it,
so the history of reasoning survives.
