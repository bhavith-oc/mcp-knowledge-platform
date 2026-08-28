# MCP Knowledge Platform

An internal engineering knowledge assistant. Ingest repositories, Markdown,
text and PDFs, then ask grounded questions over them and get answers with real
citations.

The same knowledge service is reachable three ways:

| Consumer | Protocol | Status |
| --- | --- | --- |
| Web application | ConnectRPC over HTTP/1.1 and HTTP/2 | **Working** |
| Application clients | Generated ConnectRPC clients (TypeScript, Python) | **Working** |
| AI agents | MCP `2026-07-28`, stateless, Streamable HTTP | Phase 11 |

All three are adapters over one set of application services. Retrieval logic is
written once.

## Current state — Phase 4 complete

Phase 0 settled the contract, Phase 1 built the canonical store, Phase 2
connected them, Phase 3 gave documents bytes, and Phase 4 made them answerable:
upload a document, ask a question in plain language, and get back the passages
that answer it — with a trace showing every stage, its duration, and how many
candidates survived it.

**Working now**

- Five Protobuf files defining `knowledge.v1`: 3 services, 11 RPCs, typed errors
- Generated clients for Python (Connect ASGI apps and typed clients) and TypeScript
- Backend ASGI application with health and readiness probes, structured logging,
  request-id propagation, strict CORS, typed configuration
- **PostgreSQL schema**: 14 tables, 10 migrations, every index justified
- **Tenant isolation enforced by the database**, not only by application code —
  row-level security, a least-privilege app role, and tenant-composite foreign keys
- **Repository ports and PostgreSQL adapters** behind a tenant-scoped unit of work
- **Bounded connection pool** with fast recovery, registered as a readiness probe
- **Authentication producing a `Principal`**, with roles loaded per request
- **Authorization in the application layer**, so every transport inherits it
- **10 of 11 RPCs implemented**; the rest answer `unimplemented` by design
- **Document ingestion**: hostile-input validation, Markdown and text parsing,
  structure-first chunking with overlap, and an eleven-step workflow whose every
  step is idempotent and individually recorded
- **S3-compatible object storage** behind a domain port, with content-addressed
  keys and a critical readiness probe
- **Dense retrieval**: TEI embeddings and a Qdrant index, with the tenant filter
  applied inside the query rather than to its results
- **A measured pipeline**: every retrieval stage records its duration and its
  candidate counts, so a slow or empty answer says which part was responsible
- **A rebuildable index** — `make reindex` reconstructs every vector from
  PostgreSQL, which is what makes Qdrant genuinely derived rather than nominally
- **Typed, structured errors** carrying a stable reason and a correlatable request id
- Web application that renders the service contract from the generated
  descriptors, lists live data through the generated ConnectRPC client, uploads
  documents with per-step progress, and searches the corpus
- Docker Compose stack: PostgreSQL, Qdrant, MinIO, TEI
- **326 passing tests** (178 needing no containers and running in ~1.5s, 148
  integration), `mypy --strict` clean, `buf lint` clean, layering enforced by
  import-linter
- CI validating contracts, generated-code drift, lint, types, layering, unit and
  integration tests, images and dependency advisories

**Not built yet**: answer generation, hybrid and lexical retrieval, reranking,
PDF and repository sources, durable workflows, MCP, OIDC, tracing. See
[phase plan](#phases).

## Quick start

Requires Docker, Node 20+, Python 3.12+, [uv](https://docs.astral.sh/uv/) and
[buf](https://buf.build/docs/installation).

```bash
make setup          # install Python and Node dependencies
make up             # start postgres, qdrant, minio, tei; apply migrations
make dev-backend    # http://localhost:8000
make dev-web        # http://localhost:3000
```

Verify a phase in one command:

```bash
make verify-phase-0
make verify-phase-1
make verify-phase-2
make verify-phase-3
make verify-phase-4
```

Call the API as the seeded development user:

```bash
curl -s -X POST localhost:8000/knowledge.v1.KnowledgeService/ListKnowledgeBases \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer dev:dev@localhost' -d '{}'
```

Upload a document from the web app at http://localhost:3000, then ask it a
question:

```bash
curl -s -X POST localhost:8000/knowledge.v1.KnowledgeService/Search \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer dev:dev@localhost' \
  -d '{"query":"when do deploys happen","limit":3,"includeTrace":true}'
```

Run `make help` to see every target.

## Repository layout

```
proto/              Protobuf contracts — the source of truth for all APIs
  knowledge/v1/     versioned package: common, error, and three services
backend/
  src/              handwritten code, layered domain → application → adapters → api
  gen/              generated Protobuf and Connect code (never edited by hand)
  tests/            unit, contract, integration
web/
  src/app/          Next.js App Router pages and design tokens
  src/lib/          schema introspection, API clients, search
  src/gen/          generated TypeScript clients (never edited by hand)
deploy/docker/      Dockerfiles for backend and web
docs/               architecture, development, security, testing, operations
  adr/              architecture decision records
scripts/            verification and maintenance scripts
```

## Documentation

| Document | Purpose |
| --- | --- |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | System shape, layering, request flow, trust boundaries |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | Environment setup, daily workflow, debugging |
| [SECURITY.md](docs/SECURITY.md) | Threat model, tenancy, prompt injection, reporting |
| [TESTING.md](docs/TESTING.md) | Test strategy and what each layer proves |
| [OPERATIONS.md](docs/OPERATIONS.md) | Running, scaling, failure modes, runbooks |
| [docs/adr/](docs/adr/) | Sixteen decisions with the reasoning behind them |

A phase-by-phase build log — every command run, every file explained, and
primers on the concepts each phase introduces — is kept locally under
`project-context/` and is not part of this repository.

## Phases

| # | Phase | State |
| --- | --- | --- |
| 0 | Architecture and contracts | Complete |
| 1 | PostgreSQL schema and domain models | Complete |
| 2 | ConnectRPC end to end | Complete |
| 3 | Markdown and text ingestion | Complete |
| 4 | Dense retrieval with TEI and Qdrant | Complete |
| 5 | Grounded answers with citations | Next |
| 6 | Retrieval Inspector | |
| 7 | Hybrid retrieval and fusion | |
| 8 | Cross-encoder reranking | |
| 9 | PDF and repository ingestion | |
| 10 | DBOS durable workflows | |
| 11 | Stateless MCP adapter | |
| 12 | OIDC identity and tenant isolation | |
| 13 | OpenTelemetry, logs, audit | |
| 14 | Retrieval and answer evaluation | |
| 15 | Production hardening | |
| 16 | Deployment | |

Each phase ends with a working system, tests, and documentation. No phase
starts before the previous one is verifiable.

## Design rules

1. Protobuf is the only source of truth for application APIs. No handwritten DTOs.
2. Business logic lives in the application layer. Transports are thin adapters.
3. PostgreSQL is canonical. Qdrant is a derived index and is fully rebuildable.
4. Tenant identity comes from the authenticated principal, never from a request field,
   and is enforced by the database as well as by application code.
5. Retrieved document text is untrusted input. It cannot change policy.
6. Every infrastructure component has a written reason to exist. If it does not, it is removed.
