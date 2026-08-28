-- A source is an identity, not a record of one ingestion run.
--
-- 0003 declared that "a path within a source identifies a document" and gave
-- `documents` a UNIQUE (source_id, path), so re-ingesting the same path would
-- update the row and add version N+1 rather than creating a duplicate.
--
-- The Phase 3 upload workflow defeated that by creating a fresh `sources` row
-- on every run. Each upload therefore got a new source_id, the unique
-- constraint never fired, and re-uploading an edited file produced a *second
-- document at version 1* instead of version 2 of the first. Every stored
-- citation still resolved, because nothing ever superseded anything -- the
-- version history the schema was designed around simply never happened.
--
-- The application-side fix is to look the source up before creating it. That
-- alone is not sufficient: two concurrent ingestions of the same file would
-- both miss and both insert. Uniqueness has to be the database's job.

-- Collapse documents that duplicate a path within what will become one source.
-- Newest wins: it is the most recently ingested content, and the older rows are
-- the artefacts of the defect rather than history anybody recorded on purpose.
-- Their versions and chunks go with them by cascade.
WITH ranked AS (
    SELECT d.id,
           row_number() OVER (
               PARTITION BY s.knowledge_base_id, s.kind, s.uri, d.path
               ORDER BY d.updated_at DESC, d.id DESC
           ) AS rank
      FROM documents d
      JOIN sources s ON s.id = d.source_id
)
DELETE FROM documents
 WHERE id IN (SELECT id FROM ranked WHERE rank > 1);

-- Re-point the survivors at the earliest source for their (base, kind, uri),
-- which is the one the constraint below will keep.
WITH survivor AS (
    SELECT DISTINCT ON (knowledge_base_id, kind, uri)
           knowledge_base_id, kind, uri, id
      FROM sources
     ORDER BY knowledge_base_id, kind, uri, created_at, id
)
UPDATE documents d
   SET source_id = survivor.id
  FROM sources s
  JOIN survivor
    ON survivor.knowledge_base_id = s.knowledge_base_id
   AND survivor.kind = s.kind
   AND survivor.uri = s.uri
 WHERE d.source_id = s.id
   AND d.source_id <> survivor.id;

DELETE FROM sources s
 WHERE EXISTS (
     SELECT 1
       FROM sources earlier
      WHERE earlier.knowledge_base_id = s.knowledge_base_id
        AND earlier.kind = s.kind
        AND earlier.uri = s.uri
        AND (earlier.created_at, earlier.id) < (s.created_at, s.id)
 );

-- The invariant, now enforced. `uri` is the canonical location within a kind --
-- `upload://handbook.md`, `git+https://host/repo`, `https://...` -- so this
-- says: one source per location per knowledge base.
--
-- knowledge_base_id leads rather than tenant_id because a knowledge base
-- belongs to exactly one tenant, so the narrower key implies the wider one.
ALTER TABLE sources
    ADD CONSTRAINT sources_kb_kind_uri_key UNIQUE (knowledge_base_id, kind, uri);
