# ADR-002: No GraphQL initially

**Status:** Accepted · **Date:** 2026-08-27

## Context

GraphQL is a common default for new APIs. The question is whether this system
has the problem GraphQL solves.

GraphQL earns its cost when clients need to select arbitrary subsets of a deeply
nested resource graph, and when several different clients need materially
different shapes of the same data. Its cost is real: a resolver layer, an N+1
query problem that needs DataLoader-style batching, query-depth and complexity
limits to prevent denial of service, and an authorization story that must be
enforced per field rather than per endpoint.

## Decision

**Do not introduce GraphQL.** ConnectRPC is the application contract; MCP is the
AI-agent contract.

## Why it does not fit today

- **One client.** A single web app consumes the API. There is no divergence in
  data shape to reconcile.
- **The resource graph is shallow.** Knowledge base → document → chunk. Three
  levels, and every screen wants roughly the same fields. `include_content` on
  `GetDocumentRequest` covers the only real "sometimes I want more" case.
- **Retrieval is a computation, not a graph traversal.** `Search` and `Ask` run
  a pipeline. Expressing "run hybrid retrieval, fuse, rerank, then generate" as
  a field selection describes it worse than an RPC does.
- **Authorization is simpler per-method.** Every RPC is tenant-scoped at the
  application service. Field-level authorization across a graph is a larger
  surface to get right, and getting it wrong leaks documents.
- **A second contract would need a second source of truth.** Protobuf already
  defines the API. Adding SDL means either duplicating types or generating one
  from the other — both add drift risk for no gain.

## When this should be revisited

Any of these makes GraphQL worth reconsidering:

1. **Three or more distinct clients** — for example a web app, a mobile app and
   a partner integration — each needing different fields from the same
   resources, where over-fetching measurably hurts.
2. **Client-selected nested graphs** become a real requirement: "give me these
   knowledge bases, with their five most recent documents, with each document's
   top chunks and their citations", where the shape varies per view.
3. **Aggregation across many resource types** in one round trip, where the RPC
   alternative would be a chatty sequence a mobile client cannot afford.
4. **A measured over-fetching problem** — not a suspected one. Payload sizes and
   round-trip counts from real traces, not intuition.

Condition 1 or 2 alone is probably enough. None of them hold today.

## If it is introduced later

It goes in as a **thin adapter over the same application services**, exactly
like ConnectRPC and MCP. Resolvers call application services; they do not query
the database. Business logic is never duplicated across transports —
see [ADR-007](ADR-007-mcp-as-protocol-adapter.md).

## Consequences

- Clients fetch the fields an RPC returns. If over-fetching becomes measurable,
  the fix is a narrower RPC or a field mask, both cheaper than a new query
  language.
- No resolver layer, no N+1 batching, no query-complexity limiting, no
  per-field authorization to audit.
- Revisiting means writing a superseding ADR with the measurements that justify
  it.
