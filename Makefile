# Every command a developer or CI job needs, in one place. If a step is not
# here, it is not reproducible.

SHELL := /bin/bash
.DEFAULT_GOAL := help

BACKEND := backend
WEB     := web
PROTO   := proto

.PHONY: help
help: ## Show available targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

# --- Setup -----------------------------------------------------------------

.PHONY: setup
setup: setup-backend setup-web ## Install all dependencies

.PHONY: setup-backend
setup-backend: ## Install Python dependencies into backend/.venv
	cd $(BACKEND) && uv sync

.PHONY: setup-web
setup-web: ## Install Node dependencies
	cd $(WEB) && npm ci

# --- Contracts -------------------------------------------------------------

.PHONY: proto
proto: proto-lint proto-generate ## Lint and regenerate all clients

.PHONY: proto-format
proto-format: ## Rewrite .proto files in canonical format
	cd $(PROTO) && buf format -w

.PHONY: proto-lint
proto-lint: ## Check .proto style and formatting
	cd $(PROTO) && buf format --diff --exit-code
	cd $(PROTO) && buf lint

.PHONY: proto-generate
proto-generate: ## Regenerate Python and TypeScript clients
	cd $(PROTO) && buf generate

.PHONY: proto-breaking
proto-breaking: ## Fail if the schema breaks compatibility with git main
	cd $(PROTO) && buf breaking --against '../.git#branch=main,subdir=proto'

.PHONY: proto-check-drift
proto-check-drift: ## Fail if generated code differs from the schema
	@# Compares a pristine regeneration against what is on disk, rather than
	@# asking git. A git-based check reports every file as changed in a
	@# repository with no commits yet, and reports nothing in a dirty tree that
	@# happens to have the generated files staged.
	@tmp=$$(mktemp -d); \
	cp -r $(BACKEND)/gen "$$tmp/backend-gen" 2>/dev/null || true; \
	cp -r $(WEB)/src/gen "$$tmp/web-gen" 2>/dev/null || true; \
	rm -rf $(BACKEND)/gen $(WEB)/src/gen; \
	(cd $(PROTO) && buf generate); \
	status=0; \
	diff -r -x "__pycache__" "$$tmp/backend-gen" $(BACKEND)/gen >/dev/null 2>&1 || status=1; \
	diff -r -x "__pycache__" "$$tmp/web-gen" $(WEB)/src/gen >/dev/null 2>&1 || status=1; \
	if [ $$status -ne 0 ]; then \
		echo "Generated code is out of date. Run 'make proto-generate' and commit."; \
		diff -rq -x "__pycache__" "$$tmp/backend-gen" $(BACKEND)/gen 2>&1 | head -20; \
		diff -rq -x "__pycache__" "$$tmp/web-gen" $(WEB)/src/gen 2>&1 | head -20; \
	else \
		echo "Generated code matches the schema."; \
	fi; \
	rm -rf "$$tmp"; \
	exit $$status

# --- Quality ---------------------------------------------------------------

.PHONY: format
format: ## Auto-format everything
	cd $(PROTO) && buf format -w
	cd $(BACKEND) && uv run ruff format .
	cd $(BACKEND) && uv run ruff check --fix .

.PHONY: lint
lint: proto-lint lint-backend lint-web layers ## Lint everything

.PHONY: lint-backend
lint-backend: ## Ruff format check and lint
	cd $(BACKEND) && uv run ruff format --check .
	cd $(BACKEND) && uv run ruff check .

.PHONY: lint-web
lint-web: ## ESLint the web app
	cd $(WEB) && npm run lint

.PHONY: layers
layers: ## Enforce the layering rules (domain imports nothing)
	cd $(BACKEND) && uv run lint-imports --config .importlinter

.PHONY: typecheck
typecheck: typecheck-backend typecheck-web ## Type check everything

.PHONY: typecheck-backend
typecheck-backend: ## mypy --strict over handwritten backend code
	cd $(BACKEND) && uv run mypy src

.PHONY: typecheck-web
typecheck-web: ## tsc --noEmit over the web app
	cd $(WEB) && npm run typecheck

# --- Tests -----------------------------------------------------------------

.PHONY: test
test: test-unit ## Run the fast test suite

.PHONY: test-unit
test-unit: ## Unit and contract tests, no containers required
	cd $(BACKEND) && uv run pytest -q -m "not integration"

.PHONY: test-integration
test-integration: ## Tests requiring live Postgres, Qdrant and MinIO
	cd $(BACKEND) && uv run pytest -q -m integration

.PHONY: test-all
test-all: ## Every test
	cd $(BACKEND) && uv run pytest -q

# --- Database --------------------------------------------------------------

.PHONY: migrate
migrate: ## Apply pending migrations and provision the app role
	cd $(BACKEND) && uv run python -m knowledge_platform migrate

.PHONY: migrate-status
migrate-status: ## Show applied and pending migrations
	cd $(BACKEND) && uv run python -m knowledge_platform migrate-status

.PHONY: bootstrap
bootstrap: ## Seed a development tenant, user and knowledge base
	cd $(BACKEND) && uv run python -m knowledge_platform bootstrap

.PHONY: reindex
reindex: ## Rebuild the vector index from PostgreSQL, the canonical store
	cd backend && uv run python -m knowledge_platform reindex

.PHONY: reindex-clean
reindex-clean: ## Drop the collection first, then rebuild (removes stale points)
	cd backend && uv run python -m knowledge_platform reindex --drop

.PHONY: psql
psql: ## Open a psql shell as the owner role
	docker compose exec postgres psql -U knowledge -d knowledge

.PHONY: psql-app
psql-app: ## Open a psql shell as the least-privilege app role
	docker compose exec -e PGPASSWORD=knowledge_app postgres \
		psql -U knowledge_app -h 127.0.0.1 -d knowledge

# --- Local development -----------------------------------------------------

.PHONY: up
up: ## Start infrastructure and apply migrations
	docker compose up -d postgres qdrant minio minio-init tei
	@$(MAKE) --no-print-directory wait-for-postgres
	@$(MAKE) --no-print-directory wait-for-tei
	@$(MAKE) --no-print-directory migrate
	@$(MAKE) --no-print-directory bootstrap

.PHONY: wait-for-postgres
wait-for-postgres:
	@for i in $$(seq 1 60); do \
		docker compose exec -T postgres pg_isready -U knowledge -d knowledge >/dev/null 2>&1 && exit 0; \
		sleep 1; \
	done; \
	echo "postgres did not become ready"; exit 1

# The embedding server is part of `up` from Phase 4: the backend reads its
# vector dimensionality at startup and refuses to boot without it, because a
# collection created with the wrong dimensionality is unsearchable and silent
# about it. The first start downloads model weights, so the wait is generous.
.PHONY: wait-for-tei
wait-for-tei:
	@for i in $$(seq 1 180); do \
		curl -sf localhost:8080/health >/dev/null 2>&1 && exit 0; \
		sleep 2; \
	done; \
	echo "the embedding server did not become ready"; exit 1

.PHONY: down
down: ## Stop all services, keeping data volumes
	docker compose down

.PHONY: clean
clean: ## Stop services and delete all local data
	docker compose down -v

.PHONY: logs
logs: ## Follow logs for all running services
	docker compose logs -f

.PHONY: dev-backend
dev-backend: ## Run the backend with reload against local infrastructure
	cd $(BACKEND) && uv run python -m knowledge_platform

.PHONY: dev-web
dev-web: ## Run the web app with hot reload
	cd $(WEB) && npm run dev

.PHONY: build
build: ## Build production container images
	docker compose build backend web

# --- Verification ----------------------------------------------------------

.PHONY: check
check: lint typecheck test ## Everything CI runs, minus integration tests

.PHONY: verify-phase-0
verify-phase-0: ## Prove the Phase 0 deliverables actually work
	@bash scripts/verify-phase-0.sh

.PHONY: verify-phase-1
verify-phase-1: ## Prove the Phase 1 deliverables actually work
	@bash scripts/verify-phase-1.sh

.PHONY: verify-phase-2
verify-phase-2: ## Prove the Phase 2 deliverables actually work
	@bash scripts/verify-phase-2.sh

.PHONY: verify-phase-3
verify-phase-3: ## Prove the Phase 3 deliverables actually work
	@bash scripts/verify-phase-3.sh

.PHONY: verify-phase-4
verify-phase-4: ## Prove the Phase 4 deliverables actually work
	@bash scripts/verify-phase-4.sh
