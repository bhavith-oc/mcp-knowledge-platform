# ADR-007: MCP as a protocol adapter, not a second implementation

**Status:** Accepted · **Date:** 2026-08-27

## Context

The platform exposes the same capability over ConnectRPC and MCP. The tempting
shortcut is to implement MCP tools directly — an agent asks a question, so the
tool embeds, searches Qdrant and builds a prompt itself.

That shortcut creates two retrieval pipelines. They start identical and diverge:
a fusion weight is tuned on the RPC path, an authorization check is added to one
and forgotten in the other. The forgotten check is the one that matters, because
MCP is the path an autonomous agent uses.

## Decision

**MCP is an adapter over the same application services ConnectRPC uses.** No RAG
logic exists inside an MCP tool.

```
ConnectRPC handler ─┐
                    ├─→ application service ─→ domain ports ─→ adapters
MCP tool ───────────┘
```

An MCP tool handler:

1. Validates and decodes its arguments
2. Resolves the `Principal` from the request credential
3. Calls one application service
4. Maps the result to MCP structured output
5. Maps a `DomainError` to an MCP tool error

If a tool handler contains a retrieval decision, a filter, or a database call,
that is a bug.

## Mapping

| MCP tool | Application service | ConnectRPC method |
| --- | --- | --- |
| `search_knowledge` | `SearchDocuments` | `KnowledgeService.Search` |
| `get_document` | `GetDocument` | `KnowledgeService.GetDocument` |
| `list_sources` | `ListKnowledgeBases` | `KnowledgeService.ListKnowledgeBases` |
| `start_ingestion` | `StartIngestion` | `IngestionService.StartIngestion` |
| `get_ingestion_status` | `GetIngestion` | `IngestionService.GetIngestion` |

The columns line up exactly, and that is the point.

## Why this matters most for authorization

Authorization is enforced **in the application service**, not in the transport.
So:

- An MCP tool cannot retrieve anything the same principal could not retrieve
  over ConnectRPC. It is not a matter of remembering to add the check — the
  check is upstream of both.
- Adding a transport later (REST, GraphQL) inherits the same enforcement.
- A single test asserts the property: the same principal issuing the same query
  through both adapters receives the same results. If someone adds a shortcut,
  that test fails.

The same argument applies to the policy filter that runs before context reaches
the LLM. There is one filter, in one place.

## Error mapping

Domain errors translate per transport, from one taxonomy:

| Domain | ConnectRPC | MCP |
| --- | --- | --- |
| `NotFoundError` | `not_found` | tool error, `isError: true` |
| `PermissionDeniedError` | `permission_denied` | tool error |
| `InvalidArgumentError` | `invalid_argument` | tool error with field violations |
| `UnauthenticatedError` | `unauthenticated` | HTTP 401 |
| `DependencyUnavailableError` | `unavailable` | tool error with retry hint |
| unexpected | `internal` + request id | generic error + request id |

An MCP **tool error** (`isError: true` in the result) is distinct from a
**protocol error**. Invalid arguments are a tool error the model can read and
correct; a malformed JSON-RPC envelope is a protocol error.

## Consequences

**Accepted:**

- A translation layer per transport. Small, mechanical, and worth it.
- Application services must expose capability at the right granularity — neither
  so fine that a tool needs five calls, nor so coarse that MCP-specific
  parameters leak into a shared signature.

**Gained:**

- Retrieval logic exists once.
- Authorization and the prompt-injection trust boundary are enforced once.
- A retrieval improvement reaches every consumer simultaneously.
- The same architectural rule already documented for REST in
  `ARCHITECTURE.md` applies uniformly: never duplicate business logic between
  ConnectRPC, REST and MCP.
