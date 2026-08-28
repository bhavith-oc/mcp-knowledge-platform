# Testing

## What each layer proves

| Layer | Proves | Needs containers | Speed |
| --- | --- | --- | --- |
| Unit | Business and retrieval logic is correct in isolation | No | ms |
| Contract | Wire behaviour matches the Protobuf schema | No | ms |
| Integration | Adapters work against real PostgreSQL, Qdrant, MinIO | Yes | seconds |
| MCP | Tool discovery, structured output, stateless requests, authorization | No | ms |
| End-to-end | A user can complete a real task in a browser | Yes | tens of seconds |
| Security | Isolation and input handling hold under attack | Mixed | varies |

The pyramid is deliberate: 86 unit and contract tests run in under a
second, which is what makes running them on every save practical. Integration
tests skip cleanly when no database is reachable, so a developer without
`make up` running gets a clear signal rather than a wall of connection errors.

## Running

```bash
make test              # unit + contract, no containers
make test-integration  # requires `make up`
make test-all          # everything
make check             # lint + types + tests, i.e. what CI runs
```

Narrower:

```bash
cd backend
uv run pytest tests/unit/test_cors.py -v
uv run pytest -k "tenant" -v
uv run pytest -x --lf          # stop at first failure, rerun last failures
```

Markers are declared in `pyproject.toml`:

- `integration` — needs live PostgreSQL, Qdrant or MinIO
- `contract` — verifies Protobuf/Connect wire behaviour

## Current suite — Phase 4

326 tests, all passing: 178 needing no containers, 148 integration.

```
$ uv run pytest -q -m "not integration"
178 passed in 1.5s
```

Two seconds for 154 tests covering validation, parsing, chunking, authorization
and the error model. That is a consequence of design rather than of effort:
`domain/content.py`, `domain/parsing.py` and `domain/chunking.py` are pure
functions with no I/O and no configuration, so they can be tested exhaustively
without anything running.

The integration suite got slower in Phase 4, and honestly so: every search test
embeds real text with a real model. That is the cost of testing retrieval rather
than testing a mock's agreement with itself.

Full detail per test lives in the local build log, which is not part of
this repository.

### `tests/unit/test_retrieval.py`

21 tests over query normalization, limits, candidate sizing and ranking. The
interesting one is `test_case_is_preserved`: case folding is *harmful* to a dense
retriever, and without a test saying so somebody adds `.lower()` in six months,
every test still passes, and quality drops for a reason nobody can find.

### `tests/integration/test_search.py`

25 tests against real PostgreSQL, MinIO, Qdrant and a real embedding model.

Nothing here is mocked, because a fake embedder cannot answer the question these
tests exist to ask. Every relevance query is written to share **no distinctive
vocabulary** with the passage it should find — "how do I undo a bad release"
retrieves a passage about rollback — and a fake returning fixed vectors would
agree with whatever the code does.

### `tests/unit/test_content.py`

37 tests over the upload trust boundary. Hostile filenames (traversal under both
separators, control characters, fullwidth Unicode), renamed binaries checked by
signature, invalid UTF-8, size ordering, and the content-addressed key
properties from [ADR-014](adr/ADR-014-content-addressed-object-keys.md).

`test_binary_signatures_are_rejected` is parametrized over the same tuple the
code checks, so a signature cannot be added without a test.

### `tests/unit/test_parsing_chunking.py`

31 tests. Normalization including its idempotence, ATX and setext headings,
fenced blocks, and the chunking **invariants** — contiguous ordinals, strictly
increasing offsets, `text[start:end]` reproducing the chunk, determinism, and no
empty or untrimmed chunk.

Determinism is the one that matters most: chunk boundaries are baked into stored
citations, so a chunker with any nondeterminism invalidates every citation on
every re-index.

### `tests/integration/test_ingestion.py`

31 tests against real PostgreSQL and real MinIO. The workflow's eleven steps,
idempotency by key and deduplication by hash as separate mechanisms, versioning
on re-upload, nine rejection cases, and the two absence assertions a unit test
cannot make — that a rejected upload leaves no job row and no object.

`test_content_round_trips_through_object_storage` is the single most valuable
test in the phase. It is the difference between "every write succeeded" and "a
reader can find what was written".

### `tests/unit/test_health.py`

Readiness is a place where a naive implementation leaks or hangs, so each
failure mode is pinned:

- An empty registry is healthy — no dependencies means nothing to be unhealthy about
- A failing **critical** probe makes the service unhealthy
- A failing **optional** probe only degrades it, so a dead reranker does not take search offline
- A probe's message is replaced by its exception **type**, asserting that a DSN in a `ConnectionRefusedError` never reaches the response
- A slow probe is bounded by its own timeout
- Five 100 ms probes finish in under 300 ms, proving they run concurrently rather than sequentially

### `tests/unit/test_identity.py`

Role implication is the kind of logic that silently over-grants:

- `admin` implies every lesser role
- `org_member` does **not** imply `kb_reader`
- A per-knowledge-base grant does not leak to another knowledge base
- `readable_knowledge_bases()` expands through implication
- `Principal` is frozen, so identity cannot be mutated mid-request

### `tests/unit/test_cors.py`

CORS is a security boundary, so it is tested as one:

- An allowed origin receives the grant and `Vary: Origin`
- A disallowed origin receives the response **without** the grant
- `http://localhost:3000.evil.example` is rejected — proving prefix matching is not used
- Preflight is answered without reaching the handler
- Preflight from a disallowed origin carries no grant
- A request with no `Origin` is untouched
- `x-request-id` is exposed so clients can read it
- `*` in the origin list is rejected at startup

### `tests/unit/test_config.py`

- Dev auth is rejected outside `local` and allowed inside it
- `SecretStr` redacts in repr while remaining readable via `get_secret_value()`
- The DSN is assembled from parts
- Environment variables override defaults

### `tests/contract/test_error_model.py`

The domain deliberately does not import generated code, so nothing but this
file stops the two error taxonomies from drifting:

- Every domain code exists in the proto enum, and vice versa
- `UNSPECIFIED` is absent from the domain enum — it is a wire artifact, not a state
- Reason strings are unique
- `log_detail` stays out of the client-facing `message`
- `PermissionDenied` and `NotFound` are distinct codes

### `tests/contract/test_proto_contract.py`

Encodes decisions that are easy to reverse by accident:

- **No request message accepts `tenant_id`** — parametrized over all ten request messages
- Response messages *may* echo `tenant_id`, which is safe
- Every enum reserves 0 for `UNSPECIFIED`
- Pinned field numbers have not moved
- `Ask` is server-streaming and not client-streaming
- `AskResponse` is a closed `oneof` of exactly `started`, `delta`, `completed`
- `StartIngestionRequest.source` is a `oneof`
- `UploadSource.content` is `bytes`, not `string`, because proto3 strings must be valid UTF-8 and file bytes are not
- No message is shared between two RPCs, which would couple their evolution

## Writing tests

Name the behaviour, not the function:

```python
# Good — states what must be true.
def test_disallowed_origin_receives_no_allow_header() -> None: ...

# Bad — restates the call.
def test_cors_middleware() -> None: ...
```

Assert on observable behaviour, not internals. `test_probes_run_concurrently`
measures elapsed time rather than inspecting whether `asyncio.gather` was used,
so the test survives a refactor that keeps the guarantee.

Async tests need no decorator; `asyncio_mode = "auto"` is set in
`pyproject.toml`.

## Integration tests

52 tests against a real PostgreSQL, covering repositories, tenant isolation,
schema shape and the migration runner.

Real services, ephemeral containers, per-test schema isolation:

```python
@pytest.mark.integration
async def test_document_survives_roundtrip(pg_pool: Pool) -> None: ...
```

Rules:

- Never mock the database in an integration test. The point is to catch the
  behaviour a mock would get wrong — constraint violations, transaction
  boundaries, cursor stability under concurrent inserts.
- Each test gets a fresh schema or a transaction rolled back at teardown, so
  order cannot matter.
- Qdrant tests use a per-test collection name.

## Security tests

The 19 tenant-isolation tests exist now. Each names an attack:

- `test_user_of_tenant_a_cannot_search_tenant_b_documents`
- `test_user_of_tenant_a_cannot_fetch_tenant_b_document_by_id`
- `test_vector_search_filters_by_tenant_before_scoring`
- `test_kb_reader_cannot_start_ingestion`
- `test_injected_instruction_in_document_does_not_widen_retrieval`
- `test_path_traversal_in_filename_is_rejected`
- `test_oversized_upload_is_rejected_before_body_is_read`
- `test_declared_media_type_mismatch_is_rejected`

A regression here is a data breach, not a bug. These never get skipped or
marked flaky.

## MCP tests — Phase 11 onward

- Tool discovery returns the expected tool set with valid JSON Schema
- Structured output matches the declared schema
- Two identical requests behave identically with no session state between them
- A request without a valid credential fails
- Invalid arguments produce a tool error, not a transport error
- An MCP tool cannot retrieve anything the same principal could not retrieve
  over ConnectRPC — the two adapters share one application service, and this
  test proves it stayed that way

## End-to-end tests — Phase 6 onward

Playwright, against the Compose stack. Only complete user journeys:

1. Ingest a Markdown file and watch it reach `READY`
2. Ask a question and receive an answer with a working citation link
3. Open the Retrieval Inspector and see per-stage candidates and latency

E2E tests are slow and brittle at high volume. Keep them few and meaningful;
push detail down to unit and integration tests.

## CI gates

| Job | Fails when |
| --- | --- |
| `contracts` | `buf format`, `buf lint` or `buf breaking` fails |
| `generated-code` | Regenerating produces a diff — the schema and clients drifted |
| `backend` | ruff, mypy or pytest fails |
| `web` | ESLint, tsc or `next build` fails |
| `images` | Either Dockerfile or the compose file fails to build |
| `security` | pip-audit, npm audit or Trivy finds a HIGH/CRITICAL issue |

## Verifying a phase

```bash
make verify-phase-0
make verify-phase-1
make verify-phase-2
make verify-phase-3
make verify-phase-4
```

Each checks every claim in its phase report. `verify-phase-4` runs 28, including
the one that matters most: it seeds a corpus, **drops the vector collection
entirely**, rebuilds it from PostgreSQL, and asserts a search still returns the
right passage. `verify-phase-3` runs 24: contracts
lint and generated code matches the schema, the object store round-trips and
tolerates a repeated delete, object keys are content-addressed and neutralize
traversal, chunking is deterministic, every quality gate passes, every suite
passes, and the ADR and phase documentation exist.
