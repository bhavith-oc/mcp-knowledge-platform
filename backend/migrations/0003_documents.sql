-- Sources, documents, immutable versions, and chunk metadata.
--
-- The split matters: a `document` is a stable identity (a path within a
-- source), while a `document_version` is an immutable snapshot of bytes. A
-- re-upload with different content creates version N+1 rather than mutating
-- version N, so a citation into version N stays valid forever.

CREATE TABLE sources (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    knowledge_base_id  uuid        NOT NULL REFERENCES knowledge_bases (id) ON DELETE CASCADE,

    kind               text        NOT NULL,

    -- Canonical location: s3://bucket/key, git+https://host/repo, https://...
    uri                text        NOT NULL DEFAULT '',

    -- Kind-specific settings, e.g. git revision and include globs. Kept as
    -- jsonb rather than columns because the shape differs per kind and the
    -- database never filters on it.
    config             jsonb       NOT NULL DEFAULT '{}'::jsonb,

    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT sources_kind_check CHECK (kind IN ('upload', 'git_repository', 'http'))
);

CREATE INDEX sources_tenant_kb_idx ON sources (tenant_id, knowledge_base_id);

CREATE TABLE documents (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    knowledge_base_id   uuid        NOT NULL REFERENCES knowledge_bases (id) ON DELETE CASCADE,
    source_id           uuid        NOT NULL REFERENCES sources (id) ON DELETE CASCADE,

    -- Path within the source: a repository file path, or an uploaded filename.
    path                text        NOT NULL,
    title               text        NOT NULL DEFAULT '',

    status              text        NOT NULL DEFAULT 'pending',

    -- Set only when status is 'failed'. Operator-facing.
    failure_reason      text        NOT NULL DEFAULT '',

    -- The version retrieval currently serves. NULL until the first version is
    -- published, which is what keeps a partially-ingested document invisible.
    -- The foreign key is added in 0004 once document_versions exists.
    current_version_id  uuid,

    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),

    -- A path within a source identifies a document. Re-ingesting the same path
    -- updates this row and adds a version rather than creating a duplicate.
    CONSTRAINT documents_source_path_key UNIQUE (source_id, path),
    CONSTRAINT documents_status_check CHECK (
        status IN ('pending', 'parsing', 'embedding', 'indexing', 'ready', 'failed', 'deleted')
    )
);

-- Serves ListDocuments: a tenant's documents in a base, newest first, with a
-- keyset cursor. id is the tiebreaker so the ordering is total — two documents
-- created in the same transaction share a created_at, and without a tiebreaker
-- a cursor can skip or repeat one.
CREATE INDEX documents_tenant_kb_created_idx
    ON documents (tenant_id, knowledge_base_id, created_at DESC, id DESC);

-- Serves the operator query "show me what failed". Partial, so it indexes only
-- the handful of failed rows rather than every document; a full index here
-- would be almost entirely 'ready' entries that nobody looks up by status.
CREATE INDEX documents_failed_idx
    ON documents (tenant_id, updated_at DESC)
    WHERE status = 'failed';

CREATE TABLE document_versions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    document_id   uuid        NOT NULL REFERENCES documents (id) ON DELETE CASCADE,

    -- Monotonic within a document, starting at 1.
    version       integer     NOT NULL,

    -- SHA-256 of the raw bytes, lowercase hex. Drives deduplication, version
    -- detection and integrity checking.
    content_hash  char(64)    NOT NULL,

    size_bytes    bigint      NOT NULL,
    media_type    text        NOT NULL,

    -- Key in object storage. The bytes live there; only the pointer lives here.
    object_key    text        NOT NULL,

    created_at    timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT document_versions_document_version_key UNIQUE (document_id, version),

    -- Makes re-uploading identical bytes a no-op rather than a new version.
    -- The database rejects the duplicate; the application does not check first
    -- and then insert, which would race with a concurrent identical upload.
    CONSTRAINT document_versions_document_hash_key UNIQUE (document_id, content_hash),

    CONSTRAINT document_versions_version_positive CHECK (version >= 1),
    CONSTRAINT document_versions_size_nonnegative CHECK (size_bytes >= 0),
    CONSTRAINT document_versions_hash_format CHECK (content_hash ~ '^[0-9a-f]{64}$')
);

ALTER TABLE documents
    ADD CONSTRAINT documents_current_version_fkey
    FOREIGN KEY (current_version_id) REFERENCES document_versions (id) ON DELETE SET NULL;

-- Cross-document deduplication within a knowledge base: "have these exact
-- bytes already been ingested here?" Not unique, because the same LICENSE file
-- legitimately appears at several paths.
CREATE INDEX document_versions_tenant_hash_idx
    ON document_versions (tenant_id, content_hash);

CREATE TABLE chunks (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,

    -- Denormalized from documents so retrieval filters and the RLS policy do
    -- not need a join. Chunks are the hottest table in the system.
    knowledge_base_id    uuid        NOT NULL REFERENCES knowledge_bases (id) ON DELETE CASCADE,

    document_id          uuid        NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    document_version_id  uuid        NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,

    -- Position within the version, 0-based.
    ordinal              integer     NOT NULL,

    text                 text        NOT NULL,
    token_count          integer     NOT NULL DEFAULT 0,

    -- Source location, mirroring knowledge.v1.SourceLocation. Every value is
    -- derived from real parsed content; a citation renders directly from these.
    -- 0 means "not applicable": a Markdown file has no page, a PDF has no lines.
    path                 text        NOT NULL DEFAULT '',
    page                 integer     NOT NULL DEFAULT 0,
    heading              text        NOT NULL DEFAULT '',
    start_line           integer     NOT NULL DEFAULT 0,
    end_line             integer     NOT NULL DEFAULT 0,
    start_offset         bigint      NOT NULL DEFAULT 0,
    end_offset           bigint      NOT NULL DEFAULT 0,
    commit_sha           text        NOT NULL DEFAULT '',
    source_uri           text        NOT NULL DEFAULT '',

    metadata             jsonb       NOT NULL DEFAULT '{}'::jsonb,

    -- Embedding provenance. Vectors from different models are not comparable,
    -- so a query embedded with model X must only search vectors from model X.
    -- NULL until the embed step runs.
    embedding_model      text,
    embedding_dimensions integer,
    embedding_version    integer,
    embedded_at          timestamptz,

    created_at           timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT chunks_version_ordinal_key UNIQUE (document_version_id, ordinal),
    CONSTRAINT chunks_ordinal_nonnegative CHECK (ordinal >= 0),
    CONSTRAINT chunks_embedding_complete CHECK (
        (embedding_model IS NULL AND embedding_dimensions IS NULL
             AND embedding_version IS NULL AND embedded_at IS NULL)
        OR (embedding_model IS NOT NULL AND embedding_dimensions IS NOT NULL
             AND embedding_version IS NOT NULL AND embedded_at IS NOT NULL)
    )
);

-- Serves the Retrieval Inspector: expand a retrieved chunk into its
-- neighbours. Covered by the unique constraint above, so no separate index is
-- created for (document_version_id, ordinal).

-- Serves "rebuild the vector index for this knowledge base", which walks
-- chunks in a stable order.
CREATE INDEX chunks_tenant_kb_idx ON chunks (tenant_id, knowledge_base_id, id);

-- Serves the re-embedding migration: find every chunk not yet embedded with
-- the active model. Partial, because once a migration completes almost no rows
-- match and the index stays tiny.
CREATE INDEX chunks_unembedded_idx
    ON chunks (tenant_id, knowledge_base_id)
    WHERE embedding_model IS NULL;
