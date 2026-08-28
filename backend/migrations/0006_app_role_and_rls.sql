-- Least-privilege application role, and row-level security as a second layer
-- of tenant isolation.
--
-- The application layer already filters by tenant. This migration makes the
-- database enforce it too, so a query that forgets the filter returns nothing
-- instead of returning another tenant's rows.
--
-- Why a separate role: row-level security does not apply to superusers, and
-- POSTGRES_USER is created as a superuser. Connecting as that role would make
-- every policy below a no-op. `knowledge_app` is an ordinary role, so policies
-- apply to it.
--
-- The role is created without a password here. The migration runner sets it
-- afterwards from configuration, so no credential is committed to a file.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'knowledge_app') THEN
        CREATE ROLE knowledge_app LOGIN;
    END IF;
END
$$;

-- DML only. The application never issues DDL; migrations do, as the owner.
GRANT USAGE ON SCHEMA public TO knowledge_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO knowledge_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO knowledge_app;

-- Tables created by later migrations inherit the same grants, so a new table
-- is not silently unreadable by the application.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO knowledge_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO knowledge_app;

-- Reads the tenant the current transaction is scoped to.
--
-- `current_setting(..., true)` returns NULL when the setting is absent rather
-- than raising, which makes the policies below fail closed: an unscoped
-- connection matches no rows at all. Forgetting to set the scope produces an
-- empty result, never a leak.
--
-- STABLE, so the planner may evaluate it once per statement instead of once
-- per row.
CREATE FUNCTION app_current_tenant() RETURNS uuid
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;

COMMENT ON FUNCTION app_current_tenant() IS
    'Tenant of the current transaction, set by SET LOCAL app.tenant_id. NULL when unscoped, which denies all rows.';

-- Apply the same policy to every tenant-scoped table.
--
-- USING governs which existing rows are visible to SELECT, UPDATE and DELETE.
-- WITH CHECK governs which new rows INSERT and UPDATE may write, so a scoped
-- transaction cannot create a row belonging to a different tenant.
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'knowledge_bases',
        'knowledge_base_grants',
        'sources',
        'documents',
        'document_versions',
        'chunks',
        'ingestion_jobs',
        'ingestion_job_steps',
        'ingestion_job_documents',
        'memberships'
    ]
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);

        -- Without FORCE, the table owner bypasses its own policies. Migrations
        -- run as the owner, so this also keeps a careless migration honest.
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);

        EXECUTE format($p$
            CREATE POLICY tenant_isolation ON %I
                USING (tenant_id = app_current_tenant())
                WITH CHECK (tenant_id = app_current_tenant())
        $p$, t);
    END LOOP;
END
$$;

-- audit_events is append-only and its tenant_id is nullable, so it gets a
-- policy of its own: a scoped transaction sees only its tenant's events, and
-- may insert only for its own tenant. Untenanted events (a failed login) are
-- written by the unscoped migration/system role and are not readable through a
-- tenant-scoped connection.
ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON audit_events
    USING (tenant_id = app_current_tenant())
    WITH CHECK (tenant_id = app_current_tenant());

-- tenants and users are deliberately NOT row-level secured.
--
-- `users` is global by design: one person belongs to several tenants, so there
-- is no tenant_id to filter on. `tenants` holds only a slug and display name.
-- Access to both is constrained by the application, and neither contains
-- document content. Adding a policy here would require a join, and a policy
-- that joins needs read access to the joined table, which reintroduces the
-- problem it is meant to solve.
