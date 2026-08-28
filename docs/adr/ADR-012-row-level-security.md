# ADR-012: Row-level security as a second layer of tenant isolation

**Status:** Accepted · **Date:** 2026-08-27

## Context

The platform stores every tenant's documents in shared tables discriminated by
`tenant_id` ([ADR-009](ADR-009-tenant-aware-retrieval.md)). Isolation therefore
depends on every query carrying the right filter.

That is a lot of queries, and the failure is silent. A `SELECT` missing its
`WHERE tenant_id = ...` returns more rows, not an error. It passes tests
written with one tenant's data. It passes review, because the absence of a
clause is invisible. And the consequence is the worst outcome this system can
produce.

The application layer already filters correctly. The question is whether that
should be the only thing standing between tenants.

## Decision

**Enable PostgreSQL row-level security on every tenant-scoped table, and run
the application as a role the policies apply to.**

```sql
CREATE FUNCTION app_current_tenant() RETURNS uuid
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON documents
    USING (tenant_id = app_current_tenant())
    WITH CHECK (tenant_id = app_current_tenant());
```

Every transaction binds its tenant first:

```python
async with conn.transaction():
    await conn.execute(f"SET LOCAL app.tenant_id = '{tenant_id}'")
    yield PostgresUnitOfWork(conn, tenant_id)
```

## Why the details matter

Each of the following is a decision that a naive implementation gets wrong, and
each failure is silent.

### `current_setting(..., true)` — fail closed

The second argument makes a missing setting return `NULL` instead of raising.
`tenant_id = NULL` is `NULL`, which is not `true`, so **an unscoped connection
matches no rows at all**.

Forgetting to set the scope produces an empty result. It never produces
everyone's data. A test asserts this directly.

### `SET LOCAL`, not `SET`

`SET LOCAL` is reverted when the transaction ends. `SET` persists for the
session — and connections are pooled, so the next request to borrow that
connection would inherit the previous request's tenant.

That is a cross-tenant read that only appears under concurrency, which is the
worst kind to find in production.
`test_the_tenant_scope_does_not_survive_into_the_next_transaction` pins it.

### `FORCE ROW LEVEL SECURITY`

Without `FORCE`, the table **owner** bypasses its own policies. Migrations run
as the owner, so this also keeps a careless migration honest.

### A separate, non-superuser application role

This is the one that matters most, and it was found by testing rather than by
reasoning.

**Superusers and roles with `BYPASSRLS` ignore every policy, unconditionally —
`FORCE` does not apply to them.** `POSTGRES_USER` is created as a superuser, so
an application connecting with it would have every policy silently disabled.

Verified during this phase: seeding two tenants and querying as the owner
returned both tenants' rows, and a cross-tenant insert succeeded. The same
queries as `knowledge_app` returned one tenant's rows and rejected the insert.

So migration 0006 creates `knowledge_app` with DML rights only, and
`Settings.validate_runtime()` refuses to start if the owner and app roles are
the same:

```python
if self.database.user == self.database.app_user:
    raise ValueError("the owner role bypasses row-level security ...")
```

`test_the_application_role_is_not_a_superuser` asserts neither `rolsuper` nor
`rolbypassrls` is set — because a future convenience change to the Compose file
could otherwise re-disable every policy without a single test failing.

### Composite foreign keys

**Row-level security governs which rows a query can see. It does not govern
which rows a foreign key may reference** — referential integrity checks run with
the system's own privileges and ignore policies.

With single-column keys, a tenant-scoped transaction could insert a row
pointing at another tenant's row: the reference resolved, and the new row's own
`tenant_id` was correct so `WITH CHECK` passed.

Found by `test_cannot_attach_another_tenants_document_to_a_job`, which expected
a rejection that never came. Content stayed unreadable, but the provenance
trail was corruptible and a job listing could surface a foreign identifier.

Migration 0007 gives every parent a `UNIQUE (tenant_id, id)` and makes each
child reference the pair, so a cross-tenant reference no longer resolves.
`test_every_tenant_scoped_foreign_key_includes_the_tenant` enumerates the
schema and fails if a new single-column key appears.

## Alternatives considered

**Application filtering only.** What most systems do. One forgotten `WHERE` is
a breach, and the code review that would catch it is looking for an absence.

**A database per tenant.** Strongest isolation, and the operational cost —
migrations, connections, backups, and pooling multiplied by tenant count — is
not justified at this scale. Worth revisiting for a small number of very large
customers.

**A schema per tenant.** Middle ground, but `search_path` manipulation has its
own pooling hazards, and migrations must run per schema. It also caps tenant
count on catalogue size.

**A database view per tenant.** Reimplements row-level security with more
moving parts.

## Consequences

**Accepted:**

- **Every tenant-scoped query must run inside `tenant_scope`.** Enforced
  structurally: repositories are only reachable through a `UnitOfWork`, which
  only exists inside a scoped transaction.
- **Two roles to provision.** Handled by the migration runner.
- **A small planning cost.** `app_current_tenant()` is `STABLE`, so it is
  evaluated once per statement rather than once per row.
- **Policies must be added when tables are.**
  `test_every_tenant_scoped_table_has_row_level_security` fails if one is not.
- **Debugging surprises.** A `psql` session as the app role shows nothing until
  `app.tenant_id` is set. `make psql-app` exists so this is encountered
  deliberately rather than during an incident.

**Gained:**

- A query that forgets its tenant filter returns nothing rather than everything.
- Isolation holds against raw SQL, not only against the repository layer —
  `TestDatabaseLevelEnforcement` issues queries with no tenant predicate at all
  and gets empty results.
- A compromised application cannot drop a policy, because it has no DDL rights.

**Not a replacement for application-level filtering.** The repositories still
write explicit `tenant_id` predicates: they let the planner use the
tenant-leading composite indexes, and they keep the queries correct if a policy
is ever dropped. Defence in depth means both.
