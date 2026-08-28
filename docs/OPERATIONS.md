# Operations

## Services

| Service | Port | Holds state | Losing it costs |
| --- | --- | --- | --- |
| `web` | 3000 | No | Nothing; restart |
| `backend` | 8000 | No | In-flight requests |
| `postgres` | 5432 | **Canonical** | Everything — back it up |
| `qdrant` | 6333 / 6334 | Derived | A reindex |
| `minio` | 9000 / 9001 | **Raw bytes** | Original documents — back it up |
| `tei` | 8080 | Model cache | A re-download. **Required at backend startup** |

Only `postgres` and `minio` hold data that cannot be regenerated.

## Starting and stopping

```bash
make up          # infrastructure, then migrations
                 # `up` includes the embedding server, whose first start
                 # downloads model weights and takes a few minutes
make down        # stop, keep volumes
make clean       # stop and DELETE all local data
make logs        # follow everything
```

Migrations run as a separate step — a one-shot `migrate` service in Compose,
and an explicit job before a deployed rollout — so several replicas can never
race to migrate the same database.

```bash
make migrate         # apply pending migrations, provision the app role
make migrate-status  # what is applied, what is pending
make psql            # psql as the owner role
make psql-app        # psql as the least-privilege app role
```

`make clean` is destructive. It exists because a corrupted local volume is
faster to discard than to repair, but it must never be muscle memory near a
deployed environment.

## Health endpoints

Two probes answering two different questions. Merging them is a classic
outage amplifier.

### `/healthz` — liveness

"Is this process functioning?" Dependency-free by design. A failing liveness
probe means **restart me**.

```bash
curl -s localhost:8000/healthz | jq
```
```json
{ "status": "ok", "version": "0.1.0", "uptime_seconds": 412.3 }
```

If liveness checked PostgreSQL, a brief database outage would restart every
replica at once, and the restart storm would outlast the outage.

### `/readyz` — readiness

"Should traffic route here right now?" This one does check dependencies. A
failing readiness probe means **stop routing to me, but leave me running**.

```bash
curl -s localhost:8000/readyz | jq
```
```json
{
  "status": "healthy",
  "version": "0.1.0",
  "git_sha": "unknown",
  "dependencies": [
    { "name": "postgres", "status": "healthy", "latency_ms": 3, "detail": "connected" }
  ]
}
```

Status values:

| Status | HTTP | Meaning |
| --- | --- | --- |
| `healthy` | 200 | Every dependency responded |
| `degraded` | 200 | A **non-critical** dependency failed; reduced capability, still serving |
| `unhealthy` | 503 | A **critical** dependency failed |

Probes run concurrently with individual timeouts, so total readiness latency is
bounded by the slowest single probe rather than their sum. Probe failures report
the exception **type** only — a connection error's message routinely contains a
DSN, and this endpoint is often exposed to a load balancer.

## Logging

Structured JSON on stdout. The container runtime collects it; the application
does not write files or rotate anything.

```json
{"method":"GET","path":"/readyz","status":200,"duration_ms":0.29,
 "event":"http_request","request_id":"c6c1534a-...","level":"info",
 "timestamp":"2026-08-27T12:28:09.395410Z"}
```

`request_id` and `tenant_id` are held in context variables and merged into every
event automatically, so a log call deep in the stack stays correlatable without
threading identifiers through signatures.

Readable output while developing:

```bash
KP_LOG_FORMAT=console KP_LOG_LEVEL=debug make dev-backend
```

Tracing a single request end to end:

```bash
curl -sD- -H 'x-request-id: incident-4417' localhost:8000/readyz
docker compose logs backend | grep incident-4417
```

An inbound `x-request-id` is trusted for correlation only. It is never used for
authorization or as a database key, and its length is capped so a caller cannot
inflate every log line.

## Runbooks

### Readiness reports `unhealthy`

```bash
curl -s localhost:8000/readyz | jq '.dependencies[] | select(.status != "healthy")'
docker compose ps
docker compose logs <service> --tail 100
```

The failing dependency's `latency_ms` distinguishes "refused instantly" from
"timed out", which usually distinguishes "not running" from "overloaded".

### Readiness reports `degraded`

A non-critical dependency is down. Search still works with reduced quality —
typically reranking is unavailable. Not a page; fix during business hours.

### The web app shows "No backend"

```bash
curl -s localhost:8000/readyz
curl -sD- -H 'Origin: http://localhost:3000' localhost:8000/readyz | grep -i access-control
```

A missing `access-control-allow-origin` means the origin is not in
`KP_CORS_ALLOWED_ORIGINS`. Origins are matched exactly:
`http://localhost:3000` and `http://127.0.0.1:3000` are different origins.

### PostgreSQL will not accept connections

```bash
docker compose ps postgres
docker compose logs postgres --tail 100
docker compose exec postgres pg_isready -U knowledge
```

Most often the container is still initializing. The healthcheck has a 10 s
start period; dependants wait via `condition: service_healthy`.

### Qdrant is out of sync with PostgreSQL

Qdrant is a **derived** index. It is always safe to discard and rebuild:

```bash
make reindex          # in place; no window where the corpus is unsearchable
make reindex-clean    # drop first, removing points for chunks that no longer exist
```

The in-place rebuild is safe to run on a live system: points are keyed on the
canonical chunk id, so each is overwritten rather than deleted and re-added.
`--drop` leaves the corpus unsearchable until the rebuild finishes, and is what
removes stale points.

For a corrupted volume:

```bash
docker compose stop qdrant
docker volume rm knowledge-platform_qdrant-data
docker compose up -d qdrant
make reindex
```

Never do this to `postgres-data` or `minio-data`.

### The embedding server is unavailable

```bash
curl -s localhost:8000/readyz | jq '.dependencies[] | select(.name == "embeddings")'
docker compose logs tei --tail 30
```

Registered as **non-critical**, deliberately: without it a search fails but
every read still works, so the replica degrades rather than leaving the load
balancer pool. `vector_index` is critical, because without it search returns
nothing at all — which is worse than an error.

At **startup** it is required regardless: the collection is created from the
dimensionality the server reports, and a collection built at the wrong width is
unsearchable and silent about it.

### Startup fails with a dimensionality or model mismatch

```
configured dimensions 768 but the server produces 384
```
```
collection 'knowledge_chunks' has 384 dimensions, model 'bge-base' produces 768
```

Both are fail-closed by design. Vectors from different models are not
comparable: cosine similarity between them is a number in the right range that
means nothing, ranks confidently, and raises nothing.

```bash
make reindex-clean                                 # re-embed with the new model
export KP_QDRANT_COLLECTION=knowledge_chunks_v2    # or start a new collection
```

Never widen the check. See [ADR-015](adr/ADR-015-embedding-provenance.md).

### Searches are slow

```bash
curl -s localhost:6333/collections/knowledge_chunks | python3 -c '
import json,sys; print(list(json.load(sys.stdin)["result"]["payload_schema"]))'
```

Expect `tenant_id`, `knowledge_base_id`, `document_id`, `document_version_id`,
`embedding_model`, `created_at`. A missing `tenant_id` index turns **every**
search into a full scan, because that predicate is on every query.

Otherwise read the trace: `EMBED` slow is the model server, `DENSE_SEARCH` slow
is the index, `POLICY_FILTER` slow is the database round trip.

### An ingestion job is stuck in `RUNNING`

The process died mid-workflow. There is no resumption until Phase 10.

```sql
SELECT step, status, started_at, finished_at, attributes
  FROM ingestion_job_steps
 WHERE job_id = '…'
 ORDER BY started_at;
```

A step with `status = 'running'` and a null `finished_at` is where it stopped.

**The state is safe.** Publication is the last step, so the document is
unpublished and invisible to retrieval — incomplete, not corrupt.

**Recovery:** re-upload with a **new** idempotency key. Every step is
idempotent — the object key is content-addressed, chunks are replaced rather
than appended, and `add_version` returns the existing version — so the re-run
converges on the same state.

### Object storage is unreachable

```bash
curl -s localhost:8000/readyz | jq '.dependencies[] | select(.name == "object_storage")'
docker compose ps minio
docker compose logs minio-init --tail 20
docker compose exec minio mc ls local/
```

`ping()` uses `head_bucket`, so it fails if the **bucket** is missing even when
MinIO is healthy. `minio-init` is the container that creates it; a non-zero exit
there means it does not exist.

`object_storage` is registered as a **critical** dependency, so a replica that
cannot reach the bucket reports `unhealthy` and never enters the load balancer
pool.

### Objects with no document pointing at them

A crash after the object write but before publication leaves bytes in the store
that nothing references. They are harmless — content-addressed, so a re-run
reuses them rather than duplicating — but they accumulate.

Finding them:

```bash
docker compose exec minio mc ls --recursive local/knowledge-documents \
  | awk '{print $NF}' | sort > /tmp/objects.txt

docker compose exec -T postgres psql -U knowledge -d knowledge -tAc \
  "select object_key from document_versions" | sort > /tmp/keys.txt

comm -23 /tmp/objects.txt /tmp/keys.txt
```

There is no reaper yet; Phase 8 adds one alongside deletion. **Do not delete by
hand without checking** that no other version references the same content hash.

### Keys that do not start with a tenant id

```bash
docker compose exec minio mc ls --recursive local/knowledge-documents \
  | awk '{print $NF}' | cut -d/ -f1 | sort -u
```

Every distinct first segment must be a tenant UUID. Object storage has no
row-level security, so the tenant prefix is the isolation boundary — anything
else means a key was built by something other than `object_key`.

### A container restarts repeatedly

```bash
docker compose ps
docker inspect --format '{{json .State.Health}}' <container> | jq
```

If the health check is failing, confirm it probes **liveness**. A readiness
check wired to `HEALTHCHECK` turns a dependency outage into a restart loop.

## Backup and restore

`postgres` and `minio` are the only stores that need backups.

```bash
# Backup
docker compose exec -T postgres pg_dump -U knowledge -Fc knowledge > backup.dump
docker compose exec -T minio mc mirror local/knowledge-documents /backup/documents

# Restore
docker compose exec -T postgres pg_restore -U knowledge -d knowledge --clean < backup.dump
# then rebuild Qdrant from canonical data
```

Qdrant needs no backup at all — its recovery procedure is `make reindex`.

PostgreSQL and MinIO must be restored **together**. A `document_versions` row names an object
key; restoring the database to a point after an object was written, from a
bucket backup taken before it, produces rows whose content cannot be read.
Object keys are content-addressed and objects are immutable, so restoring the
bucket to a *later* point is safe — it can only contain more.

A restore drill is only meaningful if it also verifies that Qdrant can be
rebuilt from the restored data. Formal procedures land in Phase 15.

## Scaling

The system is a modular monolith and scales horizontally without redesign,
because the backend holds no per-request state.

**What scales by adding replicas**

- `backend` — stateless. Run several behind a load balancer.
- `web` — stateless.
- MCP requests — the `2026-07-28` lifecycle is stateless, so **no sticky
  sessions are required**. Any replica can serve any MCP request. Application
  handles (`knowledge_base_id`, `document_id`, `ingestion_job_id`) carry the
  context a session would otherwise hold.

**What needs more thought**

| Component | Limit | First move |
| --- | --- | --- |
| PostgreSQL | Connections; a backend process per connection | Bound pool size; add PgBouncer before adding replicas |
| Qdrant | Memory for the HNSW graph | Quantization, then sharding |
| TEI | GPU or CPU throughput | Batch, then replicate — it is stateless |
| Ingestion | Long-running work | DBOS workflows survive restarts and resume (Phase 10) |

Pool sizing is the trap: `pool_max_size × replicas` must stay under
PostgreSQL's `max_connections`, or new replicas make the outage worse.

**Order of operations when load rises**

1. Measure. Traces (Phase 13) attribute latency to embedding, Qdrant, reranker
   or LLM.
2. Add `backend` replicas — cheapest and safest.
3. Cap the connection pool and introduce PgBouncer.
4. Replicate TEI, which is stateless.
5. Only then consider splitting a service out, and write down the measurement
   that justified it.

## Deployment notes

- Both images run as unprivileged users and are built multi-stage, so no
  compilers or package managers exist in the runtime image.
- `uvicorn` runs in exec form as PID 1, so `SIGTERM` reaches it directly and
  in-flight requests drain for 20 seconds instead of being cut.
- `NEXT_PUBLIC_API_BASE_URL` is baked into the client bundle at **build** time,
  so it must be the address a **browser** can reach — not a compose service
  name.
- Kubernetes is deliberately absent. Compose runs the whole stack; adding
  orchestration before there is a scaling requirement would add failure modes
  without removing any.
