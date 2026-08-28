# ADR-011: Plain SQL migrations with a small runner

**Status:** Accepted · **Date:** 2026-08-27

## Context

The schema must evolve across environments and replicas, exactly once, in a
known order, without two processes racing to apply the same change.

The project also has a teaching goal: a reader should be able to see what the
database actually does. That makes the choice of migration tool a choice about
what is visible.

## Decision

**Numbered SQL files applied by a ~180-line runner** in
`infrastructure/migrations.py`.

```
backend/migrations/
  0001_tenancy.sql
  0002_knowledge_bases.sql
  0003_documents.sql
  0004_ingestion.sql
  0005_audit.sql
  0006_app_role_and_rls.sql
  0007_tenant_composite_foreign_keys.sql
```

## Alternatives considered

### Alembic

The default for Python, and genuinely good — but it is built around
SQLAlchemy's model metadata, and this project deliberately has no ORM
([the repositories are plain SQL](../ARCHITECTURE.md)). Using Alembic without
models means writing `op.execute("...")` wrappers around the SQL we would have
written anyway, plus a `env.py` and a version-graph abstraction on top.

Its `--autogenerate` is the main draw, and it is also its main hazard: it
diffs models against the database and produces a migration that looks right.
It routinely misses constraint changes, index options and anything expressed in
raw SQL — which here includes every row-level security policy. A tool that
silently omits a security policy is worse than no tool.

### yoyo-migrations, dbmate, golang-migrate

All reasonable. `dbmate` and `golang-migrate` are external binaries, which adds
a toolchain dependency to a project that already needs uv, Node, Docker and
buf. `yoyo` is Python but brings its own connection handling and a
rollback model we do not want (see below).

### No migrations, just a schema file applied at startup

Works exactly once, then never again.

## Why a small runner is defensible here

The three properties that make applying migrations safe are each a few lines,
and writing them makes them reviewable:

**1. Advisory lock.**

```python
cur.execute("SELECT pg_advisory_lock(%s)", (_ADVISORY_LOCK_KEY,))
```

Concurrent runners serialize. Without it, two replicas starting simultaneously
both see version 6 as the latest applied and both try to apply 7.

**2. Transactional DDL.**

PostgreSQL, unlike MySQL, supports DDL inside a transaction. The migration and
its `schema_migrations` row commit together:

```python
with conn.transaction(), conn.cursor() as cur:
    cur.execute(migration.sql)
    cur.execute("INSERT INTO schema_migrations ...")
```

A crash between them would otherwise leave a migration applied but unrecorded,
and the next run would apply it a second time.

**3. Checksums.**

```python
if checksum != migration.checksum:
    raise RuntimeError("Migrations are immutable: add a new one instead.")
```

An applied file that has since been edited is a hard error. Editing one leaves
every environment that already ran it permanently out of step with the file,
and nothing downstream would notice.

This rule was exercised almost immediately. Migration 0007 fixes a real
tenant-isolation gap in 0003 and 0004; it exists as a new file precisely
because editing the originals is refused.

## No down migrations

There is deliberately no `down` direction.

Rollback scripts are written when the schema is fresh in mind and executed
during an incident when it is not. They are rarely tested, and a `DROP COLUMN`
that "reverses" a migration destroys the data that arrived since. The honest
recovery paths are: restore from backup, or write a new forward migration.

Where a change is genuinely risky, the answer is to make it in compatible
steps — add a nullable column, backfill, start writing it, start reading it,
then make it `NOT NULL` — so that no single step needs reversing.

## Two roles, two privilege levels

Migrations run as the **owner**, which holds DDL rights. The application runs
as `knowledge_app`, which has DML only. That split is what makes
[ADR-012](ADR-012-row-level-security.md) work at all, and it means a compromised
application cannot drop a policy.

The runner also provisions the app role's password from configuration, so no
credential is committed to a migration file:

```python
migrations.provision_app_role(dsn, role=..., password=...)
```

## Consequences

**Accepted:**

- No autogeneration. Every migration is written by hand — which is the point,
  since a hand-written index comes with a written reason for existing.
- No dependency graph. Migrations are a linear sequence, which is correct for
  one team and would need revisiting for many.
- The runner is ours to maintain. It is small, tested
  (`tests/integration/test_migrations.py`), and does one thing.

**Gained:**

- Migrations are readable SQL. A reviewer sees the constraint, not a builder
  call that generates it.
- Applying twice is a no-op, so every replica may run it at startup in
  development, and CI asserts the idempotence.
- Editing an applied migration is refused rather than silently divergent.
