-- Knowledge bases and the per-base grants that constrain access to them.

CREATE TABLE knowledge_bases (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,

    slug          citext      NOT NULL,
    display_name  text        NOT NULL,
    description   text        NOT NULL DEFAULT '',

    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),

    -- Scoped to the tenant, not global: two organizations may both have a
    -- knowledge base called "handbook".
    CONSTRAINT knowledge_bases_tenant_slug_key UNIQUE (tenant_id, slug),
    CONSTRAINT knowledge_bases_slug_format CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$')
);

-- Serves ListKnowledgeBases: "bases in my tenant, newest first".
--
-- tenant_id leads because every query filters on it. An index led by
-- created_at would have to scan rows from every tenant and discard most of
-- them; led by tenant_id, the planner seeks straight to this tenant's slice
-- and reads it in order, so the ORDER BY needs no sort.
CREATE INDEX knowledge_bases_tenant_created_idx
    ON knowledge_bases (tenant_id, created_at DESC, id DESC);

CREATE TABLE knowledge_base_grants (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Denormalized from knowledge_bases. Required so the row-level security
    -- policy can filter without a join: a policy that joined would need read
    -- access to the joined table, which reintroduces the problem it solves.
    tenant_id          uuid        NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,

    knowledge_base_id  uuid        NOT NULL REFERENCES knowledge_bases (id) ON DELETE CASCADE,
    user_id            uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    role               text        NOT NULL,

    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT kb_grants_kb_user_key UNIQUE (knowledge_base_id, user_id),
    CONSTRAINT kb_grants_role_check CHECK (role IN ('kb_reader', 'kb_editor'))
);

-- Answers "which bases may this user read", which runs during principal
-- construction on every authenticated request.
CREATE INDEX kb_grants_tenant_user_idx
    ON knowledge_base_grants (tenant_id, user_id);
