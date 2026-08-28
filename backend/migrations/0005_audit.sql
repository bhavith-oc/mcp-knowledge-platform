-- Append-only record of security-relevant operations.
--
-- Distinct from logs. Logs are for debugging and may be sampled or dropped;
-- audit records are for accountability and must not be. Nothing in the
-- application updates or deletes these rows.

CREATE TABLE audit_events (
    -- bigint identity rather than uuid: this table is append-only and read in
    -- time order, so a monotonically increasing key keeps inserts at the right
    -- edge of the index instead of scattering them across it.
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- Nullable, because some auditable events happen before a tenant is known:
    -- a failed login, or a request with an invalid token.
    tenant_id       uuid REFERENCES tenants (id) ON DELETE SET NULL,

    -- Nullable for the same reason. `actor_subject` is recorded separately so
    -- the record survives the user row being deleted.
    actor_user_id   uuid REFERENCES users (id) ON DELETE SET NULL,
    actor_subject   text        NOT NULL DEFAULT '',

    -- Verb, e.g. 'document.upload', 'search.execute', 'permission.grant'.
    action          text        NOT NULL,

    resource_type   text        NOT NULL DEFAULT '',
    resource_id     text        NOT NULL DEFAULT '',

    -- Joins this record back to the logs and traces of the request that
    -- produced it.
    request_id      text        NOT NULL DEFAULT '',

    result          text        NOT NULL,

    -- Additional context. Must never contain document text or secrets.
    detail          jsonb       NOT NULL DEFAULT '{}'::jsonb,

    created_at      timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT audit_events_result_check CHECK (result IN ('allowed', 'denied', 'error'))
);

-- Serves "what happened in this tenant", the primary audit query.
CREATE INDEX audit_events_tenant_created_idx
    ON audit_events (tenant_id, created_at DESC);

-- Serves "what did this actor do", used during an investigation.
CREATE INDEX audit_events_actor_created_idx
    ON audit_events (actor_user_id, created_at DESC);

-- Serves "show me every denial", which is how abuse is spotted. Partial,
-- because denials are a small fraction of events.
CREATE INDEX audit_events_denied_idx
    ON audit_events (tenant_id, created_at DESC)
    WHERE result = 'denied';
