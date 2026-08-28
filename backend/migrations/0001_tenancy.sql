-- Tenancy: organizations, global user identities, and the membership that
-- links them.
--
-- `users` is deliberately NOT tenant-scoped. A person can belong to several
-- organizations with different roles in each, so identity is global and
-- authorization is per-membership.

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS citext;     -- case-insensitive slugs and emails

CREATE TABLE tenants (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Human-readable, appears in URLs. Separate from `id` so renaming an
    -- organization does not invalidate stored references.
    slug          citext      NOT NULL,

    display_name  text        NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT tenants_slug_key UNIQUE (slug),
    CONSTRAINT tenants_slug_format CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$')
);

COMMENT ON TABLE tenants IS
    'Organizations. Every tenant-scoped row references one of these.';

CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),

    -- OIDC identity. `subject` is only unique within an issuer, so the pair is
    -- the natural key. Storing the issuer means a second identity provider can
    -- be added without a collision.
    issuer        text        NOT NULL,
    subject       text        NOT NULL,

    email         citext,
    display_name  text        NOT NULL DEFAULT '',
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT users_issuer_subject_key UNIQUE (issuer, subject)
);

COMMENT ON TABLE users IS
    'Global identities. Not tenant-scoped: one person may belong to many tenants.';

-- Organization-wide role. Text plus CHECK rather than a native enum: adding a
-- value is an ordinary migration, whereas ALTER TYPE ADD VALUE cannot be used
-- in the same transaction that adds it. A contract test asserts this list
-- matches knowledge.v1's role vocabulary.
CREATE TABLE memberships (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    user_id     uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,

    role        text        NOT NULL,

    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT memberships_tenant_user_key UNIQUE (tenant_id, user_id),
    CONSTRAINT memberships_role_check CHECK (role IN ('org_member', 'kb_reader', 'kb_editor', 'admin'))
);

-- Answers "which tenants does this user belong to", which runs on every
-- request during principal construction. The unique constraint above already
-- covers (tenant_id, user_id); this covers the other direction.
CREATE INDEX memberships_user_id_idx ON memberships (user_id);
