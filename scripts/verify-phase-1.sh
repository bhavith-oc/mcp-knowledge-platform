#!/usr/bin/env bash
# Proves the Phase 1 deliverables work.
#
# Requires a running PostgreSQL: `make up`.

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
  if "$@" > /tmp/kp-verify-1.log 2>&1; then
    printf '  \033[32mPASS\033[0m  %s\n' "$name"
    pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$name"
    sed 's/^/        /' /tmp/kp-verify-1.log | tail -12
    fail=$((fail + 1))
  fi
}

echo
echo "Migrations"
check "postgres is reachable" \
  docker compose exec -T postgres pg_isready -U knowledge -d knowledge
check "migrations apply" \
  bash -c 'cd backend && uv run python -m knowledge_platform migrate'
check "applying twice is a no-op" \
  bash -c 'cd backend && uv run python -m knowledge_platform migrate | grep -q "already up to date"'
check "migrate-status reports no pending work" \
  bash -c 'cd backend && uv run python -m knowledge_platform migrate-status'
check "every migration is recorded with a checksum" bash -c \
  '[ "$(docker compose exec -T postgres psql -U knowledge -d knowledge -tAc "select count(*) from schema_migrations where checksum ~ '"'"'^[0-9a-f]{64}$'"'"'")" -ge 7 ]'

echo
echo "Schema"
check "all 14 tables exist" bash -c \
  '[ "$(docker compose exec -T postgres psql -U knowledge -d knowledge -tAc "select count(*) from pg_class where relnamespace='"'"'public'"'"'::regnamespace and relkind='"'"'r'"'"'")" -eq 14 ]'
check "every tenant-scoped table forces row-level security" bash -c \
  '[ "$(docker compose exec -T postgres psql -U knowledge -d knowledge -tAc "select count(*) from pg_class where relnamespace='"'"'public'"'"'::regnamespace and relkind='"'"'r'"'"' and relname not in ('"'"'tenants'"'"','"'"'users'"'"','"'"'schema_migrations'"'"') and not (relrowsecurity and relforcerowsecurity)")" -eq 0 ]'
check "no tenant-scoped foreign key omits the tenant column" bash -c \
  '[ "$(docker compose exec -T postgres psql -U knowledge -d knowledge -tAc "select count(*) from pg_constraint c join pg_class ch on ch.oid=c.conrelid join pg_class pa on pa.oid=c.confrelid where c.contype='"'"'f'"'"' and ch.relnamespace='"'"'public'"'"'::regnamespace and pa.relname not in ('"'"'tenants'"'"','"'"'users'"'"') and pg_get_constraintdef(c.oid) not like '"'"'%tenant_id%'"'"'")" -eq 0 ]'

echo
echo "Least privilege"
check "app role exists and is not a superuser" bash -c \
  '[ "$(docker compose exec -T postgres psql -U knowledge -d knowledge -tAc "select rolsuper or rolbypassrls from pg_roles where rolname='"'"'knowledge_app'"'"'")" = "f" ]'
check "app role is denied DDL" bash -c \
  '! docker compose exec -T -e PGPASSWORD=knowledge_app postgres psql -U knowledge_app -h 127.0.0.1 -d knowledge -c "CREATE TABLE nope (id int)" 2>/dev/null'
check "unscoped app connection sees no rows" bash -c \
  '[ "$(docker compose exec -T -e PGPASSWORD=knowledge_app postgres psql -U knowledge_app -h 127.0.0.1 -d knowledge -tAc "select count(*) from knowledge_bases")" = "0" ]'

echo
echo "Code quality"
check "ruff format"     bash -c 'cd backend && uv run ruff format --check .'
check "ruff lint"       bash -c 'cd backend && uv run ruff check .'
check "mypy --strict"   bash -c 'cd backend && uv run mypy src'
check "layering rules"  bash -c 'cd backend && uv run lint-imports --config .importlinter'

echo
echo "Tests"
check "unit and contract tests" bash -c 'cd backend && uv run pytest -q -m "not integration"'
check "integration tests"       bash -c 'cd backend && uv run pytest -q -m integration'
check "tenant isolation tests"  bash -c 'cd backend && uv run pytest -q tests/integration/test_tenant_isolation.py'

echo
echo "Documentation"
check "ADR-011 migrations" test -s docs/adr/ADR-011-sql-migrations.md
check "ADR-012 row-level security" test -s docs/adr/ADR-012-row-level-security.md
if [ -d project-context ]; then
  check "phase-1 context docs" bash -c \
  '[ "$(ls project-context/phase-01-persistence/*.md 2>/dev/null | wc -l)" -ge 9 ]'
else
  skip "phase-1 context docs" "build log not in this checkout"
fi
if [ -d project-context ]; then
  check "phase-1 concept primers" bash -c \
  '[ "$(ls project-context/phase-01-persistence/concepts/*.md 2>/dev/null | wc -l)" -ge 6 ]'
else
  skip "phase-1 concept primers" "build log not in this checkout"
fi

echo
printf 'Result: \033[32m%d passed\033[0m' "$pass"
if [ "$fail" -gt 0 ]; then
  printf ', \033[31m%d failed\033[0m\n\n' "$fail"
  exit 1
fi
printf '\n\n'
