# Development

## Prerequisites

| Tool | Version | Why |
| --- | --- | --- |
| Docker + Compose | 24+ / v2 | PostgreSQL, Qdrant, MinIO, TEI |
| Python | 3.12+ | Backend |
| [uv](https://docs.astral.sh/uv/) | 0.5+ | Dependency resolution and virtualenvs |
| Node | 20+ | Web app |
| [buf](https://buf.build/docs/installation) | 1.47+ | Protobuf lint, breaking checks, codegen |

Install uv and buf without touching system Python or Go modules:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
GOBIN=$HOME/.local/bin go install github.com/bufbuild/buf/cmd/buf@v1.47.2
```

> **Node 18 is end-of-life.** The project pins Next.js 15 so it still runs on
> Node 18, but Node 20+ is required for Next 16 and for the container images.
> Upgrade when convenient; the Dockerfiles already use Node 22.

## First run

```bash
git clone <repo> && cd mcp-knowledge-platform
make setup     # uv sync + npm ci
make up        # infrastructure, migrations, and a seeded dev tenant
make check     # lint, types, tests — should pass on a clean checkout
```

`make up` runs `make bootstrap`, which creates an organization, a user and an
empty knowledge base. Call the API as that user:

```bash
curl -s -X POST localhost:8000/knowledge.v1.KnowledgeService/ListKnowledgeBases \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer dev:dev@localhost' -d '{}'
```

The credential is `Bearer dev:<subject>` — deliberately not JWT-shaped, so a
development token cannot be mistaken for a real one. Phase 12 replaces it with
OIDC.

Then two terminals:

```bash
make dev-backend   # http://localhost:8000
make dev-web       # http://localhost:3000
```

Confirm the backend is alive:

```bash
curl -s localhost:8000/healthz | jq
curl -s localhost:8000/readyz  | jq
```

The web app polls `/readyz` every five seconds and stamps the result. If it
reads **No backend**, the backend is down or CORS is rejecting the origin.

## Daily workflow

### Changing the contract

The schema is the source of truth, so a contract change is a four-step loop:

```bash
$EDITOR proto/knowledge/v1/knowledge_service.proto
make proto-format      # canonical formatting
make proto-lint        # style rules
make proto-generate    # regenerate Python and TypeScript
make check             # everything still compiles
git add proto backend/gen web/src/gen
```

Generated code is committed. CI regenerates and diffs; if you skip
`make proto-generate`, the `generated-code` job fails with the exact diff.

**Never edit a file under `backend/gen/` or `web/src/gen/`.** The next
regeneration overwrites it.

#### Rules for evolving a message

| Change | Safe? | Why |
| --- | --- | --- |
| Add a field with a new number | Yes | Old peers ignore unknown fields |
| Rename a field, same number | Yes on the wire | Only names in generated code change |
| Change a field's number | **No** | Old peers decode the new number as unknown and the old number as garbage |
| Change a field's type | **No** | Wire type mismatch corrupts decoding |
| Delete a field | Only with `reserved` | Otherwise the number can be reused later |
| Add an enum value | Yes | Old peers see an unrecognized number |
| Remove an enum value | **No** | Old data still contains it |

`make proto-breaking` and the CI breaking-change job enforce these.

### Changing the backend

```bash
cd backend
uv run pytest -q                      # whole suite
uv run pytest tests/unit/test_cors.py -v
uv run pytest -k "tenant" -v
uv run ruff format . && uv run ruff check --fix .
uv run mypy src
```

`mypy` runs in strict mode over `src` only. Generated code under `gen/` is
excluded because protobuf's runtime is dynamic; `.pyi` stubs still give callers
type information.

### Changing the web app

```bash
cd web
npm run dev        # hot reload
npm run typecheck  # tsc --noEmit
npm run lint
npm run build      # what CI runs
```

`tsconfig.json` enables `noUncheckedIndexedAccess`, so indexing a record yields
`T | undefined`. That is why CSS-module lookups in dynamic maps use `?? ""`.

## Adding a dependency

```bash
cd backend && uv add httpx           # runtime
cd backend && uv add --dev pytest-cov  # dev only
cd web && npm install --save-exact @connectrpc/connect
```

Commit the lockfile. CI installs with `uv sync --frozen` and `npm ci`, both of
which fail rather than silently resolving something different.

## Debugging

### The web app shows "No backend"

```bash
curl -s localhost:8000/readyz                                   # is it up?
curl -sD- -H 'Origin: http://localhost:3000' localhost:8000/readyz | grep -i access-control
```

If the `access-control-allow-origin` header is missing, your origin is not in
`KP_CORS_ALLOWED_ORIGINS`. The list is exact — `http://127.0.0.1:3000` and
`http://localhost:3000` are different origins to a browser.

### Correlating a failure

Every response carries `x-request-id`, and every log line for that request
carries the same value:

```bash
curl -sD- -H 'x-request-id: debug-me' localhost:8000/readyz | grep -i x-request-id
make logs | grep debug-me
```

Readable logs while developing:

```bash
KP_LOG_FORMAT=console KP_LOG_LEVEL=debug make dev-backend
```

### An upload is rejected and the reason is unclear

Every `invalid_argument` from the ingestion path carries a field violation
naming the field and the constraint:

```bash
curl -s localhost:8000/knowledge.v1.IngestionService/StartIngestion \
  -H 'content-type: application/json' \
  -H 'authorization: Bearer dev:dev@localhost' \
  --data-binary @body.json | python3 -m json.tool
```

Post from a **file**: a base64-encoded document inline exceeds the shell's
argument limit and `curl` fails with "Argument list too long" before a byte
reaches the server.

### An ingestion succeeded but the content will not read back

```bash
docker compose exec -T postgres psql -U knowledge -d knowledge -c \
  "select object_key from document_versions order by created_at desc limit 3"

docker compose exec minio mc alias set local http://localhost:9000 minioadmin minioadmin
docker compose exec minio mc ls --recursive local/knowledge-documents | tail -3
```

The two must name the same key. If they disagree, something has reintroduced a
key derived from a value assigned after the write — see
[ADR-014](adr/ADR-014-content-addressed-object-keys.md).

More symptom-to-cause entries live in the local build log.

### Inspecting a parse or a chunking result

```bash
cd backend && uv run python -c "
from knowledge_platform.domain.chunking import chunk_document
from knowledge_platform.domain.parsing import parse
doc = parse('text/markdown', open('../README.md').read())
print(doc.title, len(doc.headings), 'headings')
chunks = chunk_document(doc)
sizes = [c.char_count for c in chunks]
print(len(chunks), 'chunks   min/max', min(sizes), max(sizes))
"
```

Both modules are pure functions, so this needs nothing running.

Chunk shape is the most common cause of poor retrieval and is invisible from the
results alone — one chunk covering several headings matches every question
weakly and none strongly.

### A search returns nothing

Read the trace. It says where the answer was lost:

```bash
curl -s localhost:8000/knowledge.v1.KnowledgeService/Search \
  -H 'content-type: application/json' -H 'authorization: Bearer dev:dev@localhost' \
  -d '{"query":"anything","limit":5,"includeTrace":true}' | python3 -c '
import json,sys
for s in json.load(sys.stdin)["trace"]["stages"]:
    print(f"{s[\"stage\"]:<34} in {s.get(\"inputCount\",0):>3}  out {s.get(\"outputCount\",0):>3}")'
```

A count dropping to zero at `DENSE_SEARCH` means the index has no matching
points — wrong collection, or nothing ingested. Dropping to zero at
`POLICY_FILTER` means points exist but resolve to no readable chunk, which is a
stale index or an authorization boundary.

More retrieval symptom-to-cause entries live in the local build log.

### The backend will not start

From Phase 4 the embedding server is a hard startup dependency: the Qdrant
collection is created from the dimensionality the model server reports, and
guessing it from configuration is what
[ADR-015](adr/ADR-015-embedding-provenance.md) exists to prevent.

```bash
curl -s localhost:8080/info | python3 -m json.tool
docker compose logs tei --tail 30
```

On a first run the model weights are downloading, which takes minutes. `make up`
waits for it; starting the backend by hand does not.

### A container will not start

```bash
docker compose ps                    # note the health column
docker compose logs postgres --tail 50
docker compose down -v && make up    # last resort: wipes all local data
```

### Generated code looks wrong

```bash
rm -rf backend/gen web/src/gen
make proto-generate
git status --porcelain backend/gen web/src/gen   # empty means it was current
```

### Inspecting the schema without a browser

```bash
cd proto && buf build -o descriptor.binpb
cd backend && uv run python -c "
from knowledge.v1 import knowledge_service_pb2 as pb
d = pb.SearchRequest.DESCRIPTOR
for f in d.fields: print(f.number, f.name, f.type)
"
```

## Configuration

All settings are environment variables prefixed `KP_`, read once at startup and
validated eagerly, so a misconfiguration fails at boot rather than on the first
request that needs the bad value. See `.env.example` for every key.

Some combinations are individually valid but jointly unsafe;
`Settings.validate_runtime()` rejects them:

- `KP_DEV_AUTH_ENABLED=true` outside `KP_ENVIRONMENT=local`
- `*` in `KP_CORS_ALLOWED_ORIGINS`

Secrets use pydantic `SecretStr`, whose repr is redacted, so a settings object
in a log line or a trace attribute cannot leak a password.

## Conventions

- **Comments explain why, not what.** If a comment restates the code, delete it.
- **No business logic in handlers.** A handler decodes, calls an application
  service, and encodes.
- **Tests name the behaviour**, not the function:
  `test_disallowed_origin_receives_no_allow_header`.
- **Domain errors over booleans.** A failure carries a code, a stable reason and
  a client-safe message.
- **Client-safe messages are separate from operator detail.** `DomainError` has
  `message` (returned) and `log_detail` (logged).
