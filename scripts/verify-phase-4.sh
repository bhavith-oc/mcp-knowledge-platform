#!/usr/bin/env bash
# Proves the Phase 4 deliverables work.
#
# Requires running infrastructure: `make up` (which now includes the embedding
# server, because the backend reads its dimensionality at startup).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

pass=0
fail=0

# Not every check applies to every checkout. The phase build log is kept out of
# the repository, so its checks are reported as skipped rather than failed.
skip() {
  printf '  \033[33mSKIP\033[0m  %s (%s)\n' "$1" "$2"
}

check() {
  local name="$1"
  shift
  if "$@" > /tmp/kp-verify-4.log 2>&1; then
    printf '  \033[32mPASS\033[0m  %s\n' "$name"
    pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$name"
    sed 's/^/        /' /tmp/kp-verify-4.log | tail -12
    fail=$((fail + 1))
  fi
}

echo
echo "Contracts and codegen"
check "buf lint" bash -c 'cd proto && buf lint'
check "generated code matches the schema" make -s proto-check-drift
check "the application composes with all four adapters" bash -c \
  'cd backend && uv run python -c "
from knowledge_platform.api.app import create_app
from knowledge_platform.infrastructure.config import Settings
create_app(Settings(environment=\"test\", log_format=\"console\", log_level=\"error\"))
"'

echo
echo "Embedding provider"
check "the model server reports what it serves" bash -c \
  'cd backend && uv run python -c "
import asyncio
from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.infrastructure.config import Settings

async def main() -> None:
    s = Settings().embedding
    async with OpenAICompatibleEmbedder(
        base_url=s.base_url, model=s.model, dimensions=s.dimensions,
        max_input_tokens=s.max_input_tokens,
    ) as e:
        m = e.describe()
        assert m.dimensions == s.dimensions, m
        print(await e.ping())

asyncio.run(main())
"'
check "a wrong configured dimensionality fails at startup" bash -c \
  'cd backend && uv run python -c "
import asyncio
from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.domain.errors import DependencyUnavailableError
from knowledge_platform.infrastructure.config import Settings

async def main() -> None:
    s = Settings().embedding
    try:
        async with OpenAICompatibleEmbedder(
            base_url=s.base_url, model=s.model, dimensions=7,
        ):
            raise SystemExit(\"a mismatched dimensionality was accepted\")
    except DependencyUnavailableError:
        pass

asyncio.run(main())
"'
check "a query and a passage embed comparably" bash -c \
  'cd backend && uv run python -c "
import asyncio, math
from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.infrastructure.config import Settings

def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))

async def main() -> None:
    s = Settings().embedding
    async with OpenAICompatibleEmbedder(
        base_url=s.base_url, model=s.model, dimensions=s.dimensions,
        query_prefix=s.query_prefix,
    ) as e:
        batch = await e.embed_documents([
            \"Deploys run every weekday at 14:00 UTC.\",
            \"Expense claims are submitted monthly.\",
        ])
        q = await e.embed_query(\"when do releases go out\")
        near, far = cosine(q, batch.vectors[0]), cosine(q, batch.vectors[1])
        assert near > far, f\"{near} !> {far}\"

asyncio.run(main())
"'

echo
echo "Vector index"
check "the collection exists with the right dimensionality" bash -c \
  'cd backend && uv run python -c "
import asyncio
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.infrastructure.config import Settings

async def main() -> None:
    s = Settings()
    async with QdrantVectorIndex(
        url=s.vector_store.url, collection=s.vector_store.collection
    ) as ix:
        await ix.ensure_collection(dimensions=s.embedding.dimensions, model=s.embedding.model)
        print(await ix.ping())

asyncio.run(main())
"'
check "a mismatched collection is refused, not reused" bash -c \
  'cd backend && uv run python -c "
import asyncio
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.domain.errors import FailedPreconditionError
from knowledge_platform.infrastructure.config import Settings

async def main() -> None:
    s = Settings()
    async with QdrantVectorIndex(
        url=s.vector_store.url, collection=s.vector_store.collection
    ) as ix:
        try:
            await ix.ensure_collection(dimensions=7, model=\"other\")
            raise SystemExit(\"a mismatched collection was reused\")
        except FailedPreconditionError:
            pass

asyncio.run(main())
"'
check "the tenant filter applies inside the index" bash -c \
  'cd backend && uv run python -c "
import asyncio, uuid
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.domain.ports import VectorRecord

async def main() -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    async with QdrantVectorIndex(url=\"http://localhost:6333\", collection=\"__verify_p4\") as ix:
        await ix.ensure_collection(dimensions=4, model=\"probe\")
        rows = [
            VectorRecord(chunk_id=str(uuid.uuid4()), tenant_id=t, knowledge_base_id=\"kb\",
                         document_id=\"doc\", document_version_id=\"v\", ordinal=0,
                         vector=(1.0, 0.0, 0.0, 0.0))
            for t in (a, b)
        ]
        await ix.upsert(rows)
        hits = await ix.search(vector=[1.0, 0.0, 0.0, 0.0], tenant_id=a, limit=10)
        assert len(hits) == 1, hits
        # A document id from the other tenant must not address its points.
        assert await ix.search(
            vector=[1.0, 0.0, 0.0, 0.0], tenant_id=a, limit=10, document_ids=[\"doc\"]
        )
        assert await ix.delete_document(tenant_id=a, document_id=\"doc\") == 1
        assert await ix.count(tenant_id=b) == 1
        await ix.drop_collection()

asyncio.run(main())
"'

echo
echo "Rebuildability"
check "seed a corpus to rebuild" bash -c \
  'cd backend && uv run python -m knowledge_platform bootstrap >/dev/null && uv run python - <<'"'"'PY'"'"'
import asyncio, uuid
from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.adapters.s3 import S3ObjectStore
from knowledge_platform.api.auth import Authenticator
from knowledge_platform.application.context import CallContext
from knowledge_platform.application.ingestion import IngestionService, UploadInput
from knowledge_platform.infrastructure.config import Settings

BODY = b"""# Verification corpus

## Release windows

Deploys run every weekday at 14:00 UTC, and a red main branch blocks them.
"""

async def main() -> None:
    s = Settings()
    db = PostgresDatabase(s.database.app_dsn, min_size=1, max_size=3)
    store = S3ObjectStore(
        bucket=s.object_storage.bucket, endpoint_url=s.object_storage.endpoint_url,
        region=s.object_storage.region,
        access_key_id=s.object_storage.access_key_id.get_secret_value(),
        secret_access_key=s.object_storage.secret_access_key.get_secret_value(),
        use_path_style=s.object_storage.use_path_style)
    embedder = OpenAICompatibleEmbedder(
        base_url=s.embedding.base_url, model=s.embedding.model,
        dimensions=s.embedding.dimensions, query_prefix=s.embedding.query_prefix)
    index = QdrantVectorIndex(url=s.vector_store.url, collection=s.vector_store.collection)

    await db.open(); await store.open(); await embedder.open(); await index.open()
    model = embedder.describe()
    await index.ensure_collection(dimensions=model.dimensions, model=model.name)

    principal = await Authenticator(db, s)._principal_for_subject(s.dev_auth_subject)
    ctx = CallContext(principal=principal, request_id="verify-4")
    async with db.tenant_scope(principal.tenant_id) as uow:
        bases, _ = await uow.knowledge_bases.list(limit=1, cursor=None)

    service = IngestionService(db, store, embedder, index,
                               cursor_secret=b"verify-phase-4-secret-value-000",
                               max_upload_bytes=s.max_upload_bytes)
    await service.start_upload(
        ctx, knowledge_base_id=bases[0].id, idempotency_key=str(uuid.uuid4()),
        upload=UploadInput(filename="verification.md", media_type="text/markdown", content=BODY),
        metadata={})

    await index.close(); await embedder.close(); await store.close(); await db.close()

asyncio.run(main())
PY'
check "the index rebuilds from PostgreSQL alone" bash -c \
  'cd backend && uv run python -m knowledge_platform reindex --drop'
check "the rebuilt index still answers the question" bash -c \
  'cd backend && uv run python - <<'"'"'PY'"'"'
import asyncio
from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.api.auth import Authenticator
from knowledge_platform.application.context import CallContext
from knowledge_platform.application.retrieval import RetrievalService
from knowledge_platform.domain.retrieval import RetrievalFilter, RetrievalMode
from knowledge_platform.infrastructure.config import Settings

async def main() -> None:
    s = Settings()
    db = PostgresDatabase(s.database.app_dsn, min_size=1, max_size=3)
    embedder = OpenAICompatibleEmbedder(
        base_url=s.embedding.base_url, model=s.embedding.model,
        dimensions=s.embedding.dimensions, query_prefix=s.embedding.query_prefix)
    index = QdrantVectorIndex(url=s.vector_store.url, collection=s.vector_store.collection)
    await db.open(); await embedder.open(); await index.open()

    assert await index.count() > 0, "the rebuild wrote no points"

    principal = await Authenticator(db, s)._principal_for_subject(s.dev_auth_subject)
    ctx = CallContext(principal=principal, request_id="verify-4")
    result = await RetrievalService(db, embedder, index).search(
        ctx, query="when do releases go out", restriction=RetrievalFilter(),
        limit=3, mode=RetrievalMode.DENSE, include_trace=False)
    assert result.results, "search returned nothing after a full rebuild"
    print(result.results[0].chunk.location.path, round(result.results[0].score, 3))

    await index.close(); await embedder.close(); await db.close()

asyncio.run(main())
PY'

echo
echo "Code quality"
check "ruff format"    bash -c 'cd backend && uv run ruff format --check .'
check "ruff lint"      bash -c 'cd backend && uv run ruff check .'
check "mypy --strict"  bash -c 'cd backend && uv run mypy src'
check "layering rules" bash -c 'cd backend && uv run lint-imports --config .importlinter'
check "eslint"         bash -c 'cd web && npm run lint --silent'
check "tsc --noEmit"   bash -c 'cd web && npm run typecheck --silent'
check "web production build" bash -c 'cd web && npm run build'

echo
echo "Tests"
check "unit and contract tests"  bash -c 'cd backend && uv run pytest -q -m "not integration"'
check "integration tests"        bash -c 'cd backend && uv run pytest -q -m integration'
check "retrieval unit tests"     bash -c 'cd backend && uv run pytest -q tests/unit/test_retrieval.py'
check "search tests"             bash -c 'cd backend && uv run pytest -q tests/integration/test_search.py'
check "tenant isolation"         bash -c 'cd backend && uv run pytest -q tests/integration/test_rpc_tenant_isolation.py'

echo
echo "Documentation"
check "ADR-015 embedding provenance" test -s docs/adr/ADR-015-embedding-provenance.md
check "ADR-016 filter inside the index" test -s docs/adr/ADR-016-filter-inside-the-index.md
if [ -d project-context ]; then
  check "phase-4 context docs" bash -c \
  '[ "$(ls project-context/phase-04-retrieval/*.md 2>/dev/null | wc -l)" -ge 8 ]'
else
  skip "phase-4 context docs" "build log not in this checkout"
fi
if [ -d project-context ]; then
  check "phase-4 concept primers" bash -c \
  '[ "$(ls project-context/phase-04-retrieval/concepts/*.md 2>/dev/null | wc -l)" -ge 4 ]'
else
  skip "phase-4 concept primers" "build log not in this checkout"
fi

echo
printf 'Result: \033[32m%d passed\033[0m' "$pass"
if [ "$fail" -gt 0 ]; then
  printf ', \033[31m%d failed\033[0m\n\n' "$fail"
  exit 1
fi
printf '\n\n'
