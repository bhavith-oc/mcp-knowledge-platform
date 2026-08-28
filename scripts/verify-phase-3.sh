#!/usr/bin/env bash
# Proves the Phase 3 deliverables work.
#
# Requires running infrastructure: `make up`.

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
  if "$@" > /tmp/kp-verify-3.log 2>&1; then
    printf '  \033[32mPASS\033[0m  %s\n' "$name"
    pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$name"
    sed 's/^/        /' /tmp/kp-verify-3.log | tail -12
    fail=$((fail + 1))
  fi
}

echo
echo "Contracts and codegen"
check "buf lint" bash -c 'cd proto && buf lint'
check "generated code matches the schema" make -s proto-check-drift
check "the application composes with both adapters" bash -c \
  'cd backend && uv run python -c "
from knowledge_platform.api.app import create_app
from knowledge_platform.infrastructure.config import Settings
create_app(Settings(environment=\"test\", log_format=\"console\", log_level=\"error\"))
"'

echo
echo "Object storage"
check "the bucket exists and is reachable" bash -c \
  'cd backend && uv run python -c "
import asyncio
from knowledge_platform.adapters.s3 import S3ObjectStore
from knowledge_platform.infrastructure.config import Settings

async def main() -> None:
    s = Settings().object_storage
    async with S3ObjectStore(
        bucket=s.bucket,
        endpoint_url=s.endpoint_url,
        region=s.region,
        access_key_id=s.access_key_id.get_secret_value(),
        secret_access_key=s.secret_access_key.get_secret_value(),
        use_path_style=s.use_path_style,
    ) as store:
        print(await store.ping())

asyncio.run(main())
"'
check "an object round-trips and delete is idempotent" bash -c \
  'cd backend && uv run python -c "
import asyncio
from knowledge_platform.adapters.s3 import S3ObjectStore
from knowledge_platform.infrastructure.config import Settings

KEY = \"__verify__/phase-3/probe.txt\"

async def main() -> None:
    s = Settings().object_storage
    async with S3ObjectStore(
        bucket=s.bucket,
        endpoint_url=s.endpoint_url,
        region=s.region,
        access_key_id=s.access_key_id.get_secret_value(),
        secret_access_key=s.secret_access_key.get_secret_value(),
        use_path_style=s.use_path_style,
    ) as store:
        await store.put(KEY, b\"probe\", content_type=\"text/plain\")
        assert await store.get(KEY) == b\"probe\"
        assert await store.exists(KEY)
        await store.delete(KEY)
        await store.delete(KEY)
        assert not await store.exists(KEY)

asyncio.run(main())
"'

echo
echo "Ingestion invariants"
check "object keys are content-addressed" bash -c \
  'cd backend && uv run python -c "
from knowledge_platform.domain.content import content_hash, object_key
h = content_hash(b\"hello\")
a = object_key(tenant_id=\"t\", document_id=\"d\", content_hash=h, filename=\"a.md\")
b = object_key(tenant_id=\"t\", document_id=\"d\", content_hash=h, filename=\"a.md\")
assert a == b, \"identical content must produce an identical key\"
assert a.startswith(\"t/\"), \"the tenant must lead the key\"
assert h in a, \"the key must carry the content hash\"
"'
check "path traversal never reaches a key" bash -c \
  'cd backend && uv run python -c "
from knowledge_platform.domain.content import object_key, sanitize_filename
name = sanitize_filename(\"../../etc/passwd\")
assert name == \"passwd\", name
key = object_key(tenant_id=\"t\", document_id=\"d\", content_hash=\"h\", filename=name)
assert key.count(\"/\") == 3, key
"'
check "chunking is deterministic" bash -c \
  'cd backend && uv run python -c "
from pathlib import Path
from knowledge_platform.domain.chunking import chunk_document
from knowledge_platform.domain.parsing import parse

text = Path(\"../README.md\").read_text()
first = chunk_document(parse(\"text/markdown\", text))
second = chunk_document(parse(\"text/markdown\", text))
assert [c.text for c in first] == [c.text for c in second]
assert all(c.text == c.text.strip() and c.text for c in first)
assert [c.ordinal for c in first] == list(range(len(first)))
"'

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
check "unit and contract tests"   bash -c 'cd backend && uv run pytest -q -m "not integration"'
check "integration tests"         bash -c 'cd backend && uv run pytest -q -m integration'
check "content validation tests"  bash -c 'cd backend && uv run pytest -q tests/unit/test_content.py'
check "parsing and chunking tests" bash -c 'cd backend && uv run pytest -q tests/unit/test_parsing_chunking.py'
check "ingestion tests"           bash -c 'cd backend && uv run pytest -q tests/integration/test_ingestion.py'
check "tenant isolation tests"    bash -c 'cd backend && uv run pytest -q tests/integration/test_rpc_tenant_isolation.py'

echo
echo "Documentation"
check "ADR-014 content-addressed keys" test -s docs/adr/ADR-014-content-addressed-object-keys.md
if [ -d project-context ]; then
  check "phase-3 context docs" bash -c \
  '[ "$(ls project-context/phase-03-ingestion/*.md 2>/dev/null | wc -l)" -ge 8 ]'
else
  skip "phase-3 context docs" "build log not in this checkout"
fi
if [ -d project-context ]; then
  check "phase-3 concept primers" bash -c \
  '[ "$(ls project-context/phase-03-ingestion/concepts/*.md 2>/dev/null | wc -l)" -ge 4 ]'
else
  skip "phase-3 concept primers" "build log not in this checkout"
fi

echo
printf 'Result: \033[32m%d passed\033[0m' "$pass"
if [ "$fail" -gt 0 ]; then
  printf ', \033[31m%d failed\033[0m\n\n' "$fail"
  exit 1
fi
printf '\n\n'
