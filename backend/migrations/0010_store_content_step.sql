-- Name the object-storage write.
--
-- Phase 3 wrote the original bytes under the `upsert_vectors` step, because
-- 0004's step list -- written before the workflow existed -- had no entry for
-- it. That was tolerable while nothing wrote vectors. Phase 4 does, and two
-- different writes cannot share one step: a job that fails would name a step
-- that could mean either.
--
-- `store_content` is added to the enum after `publish` rather than in execution
-- order, because these values are wire format and stored data. Order is a
-- property of the workflow, not of the list.

ALTER TABLE ingestion_jobs
    DROP CONSTRAINT ingestion_jobs_step_check;

ALTER TABLE ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_step_check CHECK (
        current_step IN (
            'register_source', 'fetch', 'hash', 'deduplicate', 'parse', 'normalize',
            'chunk', 'embed', 'sparse_index', 'persist_metadata', 'upsert_vectors',
            'validate_index', 'publish', 'store_content'
        )
    );
