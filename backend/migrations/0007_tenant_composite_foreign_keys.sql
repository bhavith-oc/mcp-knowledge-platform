-- Make foreign keys tenant-aware.
--
-- Row-level security governs which rows a query can SEE. It does not govern
-- which rows a foreign key may REFERENCE: referential integrity checks run
-- with the system's own privileges and ignore policies. So with single-column
-- foreign keys, a tenant-scoped transaction can insert a row that points at
-- another tenant's row -- the reference resolves, the WITH CHECK passes
-- because the new row's own tenant_id is correct, and nothing objects.
--
-- Caught by test_cannot_attach_another_tenants_document_to_a_job, which
-- attached a foreign document to a job and expected a rejection that never
-- came. The content stayed unreadable, but the provenance trail was
-- corruptible, and a job listing could surface an identifier from another
-- organization.
--
-- The fix is structural: give every parent a UNIQUE (tenant_id, id) and make
-- each child reference the pair. A cross-tenant reference then fails to
-- resolve at all, because no parent row matches both columns.
--
-- This is a new migration rather than an edit to 0003 and 0004. Applied
-- migrations are immutable: editing one would leave every environment that
-- already ran it permanently out of step with the file, and the runner's
-- checksum verification refuses it outright.

-- Composite unique constraints. Redundant with each primary key on its own,
-- and required as the target of a composite foreign key.
ALTER TABLE knowledge_bases   ADD CONSTRAINT knowledge_bases_tenant_id_key   UNIQUE (tenant_id, id);
ALTER TABLE sources           ADD CONSTRAINT sources_tenant_id_key           UNIQUE (tenant_id, id);
ALTER TABLE documents         ADD CONSTRAINT documents_tenant_id_key         UNIQUE (tenant_id, id);
ALTER TABLE document_versions ADD CONSTRAINT document_versions_tenant_id_key UNIQUE (tenant_id, id);
ALTER TABLE ingestion_jobs    ADD CONSTRAINT ingestion_jobs_tenant_id_key    UNIQUE (tenant_id, id);

-- knowledge_base_grants -> knowledge_bases
ALTER TABLE knowledge_base_grants
    DROP CONSTRAINT knowledge_base_grants_knowledge_base_id_fkey,
    ADD CONSTRAINT knowledge_base_grants_kb_fkey
        FOREIGN KEY (tenant_id, knowledge_base_id)
        REFERENCES knowledge_bases (tenant_id, id) ON DELETE CASCADE;

-- sources -> knowledge_bases
ALTER TABLE sources
    DROP CONSTRAINT sources_knowledge_base_id_fkey,
    ADD CONSTRAINT sources_kb_fkey
        FOREIGN KEY (tenant_id, knowledge_base_id)
        REFERENCES knowledge_bases (tenant_id, id) ON DELETE CASCADE;

-- documents -> knowledge_bases, sources
ALTER TABLE documents
    DROP CONSTRAINT documents_knowledge_base_id_fkey,
    ADD CONSTRAINT documents_kb_fkey
        FOREIGN KEY (tenant_id, knowledge_base_id)
        REFERENCES knowledge_bases (tenant_id, id) ON DELETE CASCADE,
    DROP CONSTRAINT documents_source_id_fkey,
    ADD CONSTRAINT documents_source_fkey
        FOREIGN KEY (tenant_id, source_id)
        REFERENCES sources (tenant_id, id) ON DELETE CASCADE;

-- document_versions -> documents
ALTER TABLE document_versions
    DROP CONSTRAINT document_versions_document_id_fkey,
    ADD CONSTRAINT document_versions_document_fkey
        FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents (tenant_id, id) ON DELETE CASCADE;

-- documents.current_version_id -> document_versions
ALTER TABLE documents
    DROP CONSTRAINT documents_current_version_fkey,
    ADD CONSTRAINT documents_current_version_fkey
        FOREIGN KEY (tenant_id, current_version_id)
        REFERENCES document_versions (tenant_id, id) ON DELETE SET NULL (current_version_id);

-- chunks -> knowledge_bases, documents, document_versions
ALTER TABLE chunks
    DROP CONSTRAINT chunks_knowledge_base_id_fkey,
    ADD CONSTRAINT chunks_kb_fkey
        FOREIGN KEY (tenant_id, knowledge_base_id)
        REFERENCES knowledge_bases (tenant_id, id) ON DELETE CASCADE,
    DROP CONSTRAINT chunks_document_id_fkey,
    ADD CONSTRAINT chunks_document_fkey
        FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents (tenant_id, id) ON DELETE CASCADE,
    DROP CONSTRAINT chunks_document_version_id_fkey,
    ADD CONSTRAINT chunks_version_fkey
        FOREIGN KEY (tenant_id, document_version_id)
        REFERENCES document_versions (tenant_id, id) ON DELETE CASCADE;

-- ingestion_jobs -> knowledge_bases, sources
ALTER TABLE ingestion_jobs
    DROP CONSTRAINT ingestion_jobs_knowledge_base_id_fkey,
    ADD CONSTRAINT ingestion_jobs_kb_fkey
        FOREIGN KEY (tenant_id, knowledge_base_id)
        REFERENCES knowledge_bases (tenant_id, id) ON DELETE CASCADE,
    DROP CONSTRAINT ingestion_jobs_source_id_fkey,
    ADD CONSTRAINT ingestion_jobs_source_fkey
        FOREIGN KEY (tenant_id, source_id)
        REFERENCES sources (tenant_id, id) ON DELETE SET NULL (source_id);

-- ingestion_job_steps -> ingestion_jobs
ALTER TABLE ingestion_job_steps
    DROP CONSTRAINT ingestion_job_steps_ingestion_job_id_fkey,
    ADD CONSTRAINT ingestion_job_steps_job_fkey
        FOREIGN KEY (tenant_id, ingestion_job_id)
        REFERENCES ingestion_jobs (tenant_id, id) ON DELETE CASCADE;

-- ingestion_job_documents -> ingestion_jobs, documents.
-- This is the pair the failing test exercised.
ALTER TABLE ingestion_job_documents
    DROP CONSTRAINT ingestion_job_documents_ingestion_job_id_fkey,
    ADD CONSTRAINT ingestion_job_documents_job_fkey
        FOREIGN KEY (tenant_id, ingestion_job_id)
        REFERENCES ingestion_jobs (tenant_id, id) ON DELETE CASCADE,
    DROP CONSTRAINT ingestion_job_documents_document_id_fkey,
    ADD CONSTRAINT ingestion_job_documents_document_fkey
        FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents (tenant_id, id) ON DELETE CASCADE;
