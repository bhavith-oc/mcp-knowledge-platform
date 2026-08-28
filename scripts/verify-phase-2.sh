#!/usr/bin/env bash
# Proves the Phase 2 deliverables work.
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
  if "$@" > /tmp/kp-verify-2.log 2>&1; then
    printf '  \033[32mPASS\033[0m  %s\n' "$name"
    pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$name"
    sed 's/^/        /' /tmp/kp-verify-2.log | tail -12
    fail=$((fail + 1))
  fi
}

echo
echo "Contracts and codegen"
check "buf lint" bash -c 'cd proto && buf lint'
check "generated code matches the schema" make -s proto-check-drift
check "generated stubs match the installed runtime" bash -c \
  'cd backend && uv run python -c "
from knowledge_platform.api.app import create_app
from knowledge_platform.infrastructure.config import Settings
create_app(Settings(environment=\"test\", log_format=\"console\", log_level=\"error\"))
"'

echo
echo "Bootstrap"
check "bootstrap seeds a tenant, user and knowledge base" bash -c \
  'cd backend && uv run python -m knowledge_platform bootstrap'
check "bootstrap is idempotent" bash -c \
  'cd backend && uv run python -m knowledge_platform bootstrap'
check "principal resolution function exists and is restricted" bash -c \
  '[ "$(docker compose exec -T postgres psql -U knowledge -d knowledge -tAc "select prosecdef from pg_proc where proname='"'"'app_user_tenants'"'"'")" = "t" ]'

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
check "RPC contract tests"       bash -c 'cd backend && uv run pytest -q tests/integration/test_rpc_contract.py'
check "RPC tenant isolation"     bash -c 'cd backend && uv run pytest -q tests/integration/test_rpc_tenant_isolation.py'
check "authorization tests"      bash -c 'cd backend && uv run pytest -q tests/unit/test_authorization.py'

echo
echo "Documentation"
check "ADR-013 error details" test -s docs/adr/ADR-013-structured-error-details.md
if [ -d project-context ]; then
  check "phase-2 context docs" bash -c \
  '[ "$(ls project-context/phase-02-rpc/*.md 2>/dev/null | wc -l)" -ge 8 ]'
else
  skip "phase-2 context docs" "build log not in this checkout"
fi
if [ -d project-context ]; then
  check "phase-2 concept primers" bash -c \
  '[ "$(ls project-context/phase-02-rpc/concepts/*.md 2>/dev/null | wc -l)" -ge 4 ]'
else
  skip "phase-2 concept primers" "build log not in this checkout"
fi

echo
printf 'Result: \033[32m%d passed\033[0m' "$pass"
if [ "$fail" -gt 0 ]; then
  printf ', \033[31m%d failed\033[0m\n\n' "$fail"
  exit 1
fi
printf '\n\n'
