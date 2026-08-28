# ADR-006: Stateless MCP 2026-07-28

**Status:** Accepted · **Date:** 2026-08-27

## Context

The Model Context Protocol lets AI agents call tools. Earlier revisions of the
specification assumed a **session**: a client sent `initialize`, received an
`Mcp-Session-Id`, sent `initialized`, and every later request carried that
session header. Server-side state hung off the session.

The `2026-07-28` specification supports a stateless lifecycle: each request
stands alone.

## Decision

**Target MCP `2026-07-28` and design for the stateless lifecycle.**

Specifically, do not rely on:

- `Mcp-Session-Id`
- hidden MCP session state
- a mandatory `initialize` / `initialized` handshake

Instead, use **explicit application handles** that the client passes on each
call: `knowledge_base_id`, `document_id`, `ingestion_job_id`, `retrieval_id`,
`conversation_id`.

Transport is **Streamable HTTP**. `server/discover` is implemented where
supported.

## Why stateless is the better fit

**No sticky sessions.** A session id forces a load balancer to route every
request for that session to the same replica. That makes deploys disruptive —
draining a replica ends its sessions — and it makes autoscaling harder. Stateless
requests go to any replica, which is why `OPERATIONS.md` can promise horizontal
scaling with no session affinity.

**No orphaned state.** Session state has to expire. Too short and clients break
mid-task; too long and memory leaks. Agents are especially prone to abandoning
sessions after a partial task. Removing session state removes the whole class of
problem.

**Handles are more honest than sessions.** A session implies the server
remembers context the client cannot see. An explicit `knowledge_base_id` states
the scope in the request, which means the request is reproducible, loggable,
auditable and replayable. Every audit record already needs to name the resource
touched — with handles it is right there in the arguments.

**It matches the ConnectRPC surface.** ConnectRPC calls are already stateless
and already carry explicit identifiers. MCP tools become a thin mapping onto the
same application services rather than a second, session-shaped API — see
[ADR-007](ADR-007-mcp-as-protocol-adapter.md).

## Consequences

**Accepted:**

- Clients pass identifiers on every call. Slightly more verbose, and worth it.
- Some older MCP clients expect the handshake. If compatibility is needed, an
  `initialize` that returns capabilities and holds **no state** can be accepted;
  it must remain optional.
- Per-request authentication instead of per-session. Each request carries its
  own credential, which is the correct security posture anyway.

**Gained:**

- Any replica serves any request.
- No session expiry, no session storage, no session fixation surface.
- Every tool call is independently auditable and reproducible.

## Deliberately excluded

Roots and Sampling are deprecated in the modern specification and are **not**
part of this architecture. They may later be implemented as isolated
compatibility or learning exercises, clearly marked as such, and never as a
dependency of production behaviour.

## Initial tools

`search_knowledge`, `get_document`, `list_sources`, `start_ingestion`,
`get_ingestion_status`. MCP resources are exposed for documents where useful.

Each maps to an application service that already exists for ConnectRPC. Adding a
tool must not add retrieval logic.
