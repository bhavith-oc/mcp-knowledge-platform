-- Ingestion jobs and their per-step progress.
--
-- These rows are what makes ingestion observable: the UI renders progress from
-- them, and an operator sees exactly which step a failed job stopped at.

CREATE TABLE ingestion_jobs (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    knowledge_base_id  uuid        NOT NULL REFERENCES knowledge_bases (id) ON DELETE CASCADE,
    source_id          uuid        REFERENCES sources (id) ON DELETE SET NULL,

    -- Client-supplied. The unique constraint below is what makes
    -- StartIngestion safe to retry: a repeated call returns the existing job
    -- instead of starting a second workflow.
    idempotency_key    text        NOT NULL,

    status             text        NOT NULL DEFAULT 'queued',
    current_step       text        NOT NULL DEFAULT 'register_source',
    failure_reason     text        NOT NULL DEFAULT '',

    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),

    -- Scoped to the tenant so one tenant's key cannot collide with another's.
    CONSTRAINT ingestion_jobs_tenant_key_key UNIQUE (tenant_id, idempotency_key),
    CONSTRAINT ingestion_jobs_status_check CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'skipped_duplicate', 'cancelled')
    ),
    CONSTRAINT ingestion_jobs_step_check CHECK (
        current_step IN (
            'register_source', 'fetch', 'hash', 'deduplicate', 'parse', 'normalize',
            'chunk', 'embed', 'sparse_index', 'persist_metadata', 'upsert_vectors',
            'validate_index', 'publish'
        )
    )
);

-- Serves ListIngestions: a tenant's jobs in a base, newest first.
CREATE INDEX ingestion_jobs_tenant_kb_created_idx
    ON ingestion_jobs (tenant_id, knowledge_base_id, created_at DESC, id DESC);

-- Serves workflow recovery after a restart: find jobs that were mid-flight.
-- Partial, because a healthy system has very few of these and a full index
-- would be almost entirely terminal states.
CREATE INDEX ingestion_jobs_active_idx
    ON ingestion_jobs (tenant_id, updated_at)
    WHERE status IN ('queued', 'running');

CREATE TABLE ingestion_job_steps (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    ingestion_job_id  uuid        NOT NULL REFERENCES ingestion_jobs (id) ON DELETE CASCADE,

    step              text        NOT NULL,
    status            text        NOT NULL DEFAULT 'queued',

    -- Includes retries. A value above 1 on a succeeded step means a retry
    -- worked, which is the expected outcome of a transient failure, not an
    -- anomaly.
    attempt_count     integer     NOT NULL DEFAULT 0,

    started_at        timestamptz,
    finished_at       timestamptz,
    failure_reason    text        NOT NULL DEFAULT '',

    -- Step-specific counters: chunks_created, vectors_upserted, bytes_fetched.
    attributes        jsonb       NOT NULL DEFAULT '{}'::jsonb,

    -- One row per step per job. Makes the step write idempotent: a retried
    -- step upserts its own row rather than appending a second one.
    CONSTRAINT ingestion_job_steps_job_step_key UNIQUE (ingestion_job_id, step),
    CONSTRAINT ingestion_job_steps_status_check CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'skipped_duplicate', 'cancelled')
    ),
    CONSTRAINT ingestion_job_steps_attempts_nonnegative CHECK (attempt_count >= 0)
);

-- Documents produced by a job. A repository ingestion produces many, so this
-- is a join table rather than a column on either side.
CREATE TABLE ingestion_job_documents (
    tenant_id         uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    ingestion_job_id  uuid NOT NULL REFERENCES ingestion_jobs (id) ON DELETE CASCADE,
    document_id       uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,

    PRIMARY KEY (ingestion_job_id, document_id)
);

-- Serves the reverse lookup "which job produced this document", used when
-- diagnosing a bad chunk.
CREATE INDEX ingestion_job_documents_document_idx
    ON ingestion_job_documents (tenant_id, document_id);
