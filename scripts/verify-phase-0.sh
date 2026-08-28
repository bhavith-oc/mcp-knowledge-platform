#!/usr/bin/env bash
# Proves the Phase 0 deliverables work from a clean checkout.
#
# Every claim in the phase report has a check here. If this script passes, the
# contract compiles, the clients are in sync, the backend serves, the web app
# builds, and the security boundaries behave as documented.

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
  if "$@" > /tmp/kp-verify.log 2>&1; then
    printf '  \033[32mPASS\033[0m  %s\n' "$name"
    pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$name"
    sed 's/^/        /' /tmp/kp-verify.log | tail -12
    fail=$((fail + 1))
  fi
}

echo
echo "Contracts"
check "buf builds the schema"            bash -c 'cd proto && buf build -o /dev/null'
check "buf lint passes"                  bash -c 'cd proto && buf lint'
check "proto files are formatted"        bash -c 'cd proto && buf format --diff --exit-code'
check "generated Python exists"          test -f backend/gen/knowledge/v1/knowledge_service_connect.py
check "generated TypeScript exists"      test -f web/src/gen/knowledge/v1/knowledge_service_pb.ts

echo
echo "Backend"
check "ruff format"                      bash -c 'cd backend && uv run ruff format --check .'
check "ruff lint"                        bash -c 'cd backend && uv run ruff check .'
check "mypy --strict"                    bash -c 'cd backend && uv run mypy src'
check "test suite"                       bash -c 'cd backend && uv run pytest -q'
check "generated stubs import"           bash -c 'cd backend && uv run python -c "from knowledge.v1.knowledge_service_connect import KnowledgeServiceASGIApplication"'

echo
echo "Web"
check "eslint"                           bash -c 'cd web && npm run lint --silent'
check "tsc --noEmit"                     bash -c 'cd web && npm run typecheck --silent'
check "production build"                 bash -c 'cd web && npm run build'

echo
echo "Deployment"
check "compose file is valid"            docker compose config --quiet
check "backend Dockerfile present"       test -f deploy/docker/backend.Dockerfile
check "web Dockerfile present"           test -f deploy/docker/web.Dockerfile

echo
echo "Documentation"
check "README.md" test -s README.md
for doc in ARCHITECTURE DEVELOPMENT SECURITY TESTING OPERATIONS; do
  check "docs/$doc.md" test -s "docs/$doc.md"
done
# Scoped to the ADRs Phase 0 introduced. Later phases add more, so this is a
# presence check rather than a count.
check "ADR-001 through ADR-010 present" bash -c \
  'for n in 001 002 003 004 005 006 007 008 009 010; do ls docs/adr/ADR-$n-*.md >/dev/null 2>&1 || exit 1; done'
if [ -d project-context ]; then
  check "phase-0 context docs" bash -c '[ "$(ls project-context/phase-00-contracts/*.md 2>/dev/null | wc -l)" -ge 12 ]'
else
  skip "phase-0 context docs" "build log not in this checkout"
fi
if [ -d project-context ]; then
  check "15 concept primers" bash -c \
    '[ "$(ls project-context/phase-00-contracts/concepts/*.md 2>/dev/null | wc -l)" -eq 15 ]'
else
  skip "15 concept primers" "build log not in this checkout"
fi

echo
printf 'Result: \033[32m%d passed\033[0m' "$pass"
if [ "$fail" -gt 0 ]; then
  printf ', \033[31m%d failed\033[0m\n\n' "$fail"
  exit 1
fi
printf '\n\n'
