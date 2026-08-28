# ADR-015: Embedding provenance is persisted, not assumed

**Status:** Accepted · **Date:** 2026-08-28

## Context

A vector is only meaningful relative to the model that produced it. Cosine
similarity between a vector from `bge-small-en-v1.5` and one from
`all-MiniLM-L6-v2` is a number in the right range, with the right type, that
means nothing at all. It does not raise, it does not look wrong, and it ranks
results confidently.

The obvious approach is to read the model from configuration at query time and
assume every stored vector came from it. That assumption breaks on the first day
anybody changes the setting, and it breaks silently: the query is embedded with
the new model, the corpus with the old one, and retrieval quality degrades to
approximately random while every health check stays green.

Configuration is also not the authority. The embedding server decides what it
serves. A deployment can point at a server running a different model than the
one configured, and nothing about the configured value makes that untrue.

## Decision

**Persist the model, its dimensionality, a pipeline version and a timestamp on
every chunk, and read the model's real identity from the server rather than from
configuration.**

Four columns on `chunks`, present since the Phase 1 schema and populated from
Phase 4:

```sql
embedding_model      text,
embedding_dimensions integer,
embedding_version    integer,
embedded_at          timestamptz,

CONSTRAINT chunks_embedding_complete CHECK (
    (embedding_model IS NULL AND embedding_dimensions IS NULL
         AND embedding_version IS NULL AND embedded_at IS NULL)
    OR (embedding_model IS NOT NULL AND embedding_dimensions IS NOT NULL
         AND embedding_version IS NOT NULL AND embedded_at IS NOT NULL)
)
```

The CHECK is load-bearing: a chunk cannot claim a model without also recording
the dimensionality a query must match.

At startup the adapter asks the server what it is serving, and measures the
dimensionality by embedding one token:

```python
async def _probe(self) -> None:
    info = await self._http.get(f"{self._root_url}/info")   # optional
    probed = await self._probe_by_embedding()               # always
    if probed.dimensions != self._configured_dimensions:
        raise DependencyUnavailableError(...)
```

The Qdrant collection is then created from the **probed** dimensionality, and
`ensure_collection` refuses to reuse a collection whose dimensionality differs.

## Why a version as well as a model name

The model name does not capture everything that makes vectors incomparable. All
of these change the vectors while the name stays identical:

- a different pooling strategy (CLS versus mean)
- adding or removing the query instruction prefix
- a change to text normalization before embedding
- the provider silently updating weights behind a stable name

`embedding_version` is bumped by hand when the *pipeline* changes. Without it, a
re-embedding migration has no way to tell old vectors from new ones, because
every row would claim the same model.

## Consequences

**Gained:**

- **A model change fails at boot**, not at query time. A replica whose
  dimensionality disagrees with its collection never enters the pool.
- **A re-embedding migration is expressible.** "Every chunk whose
  `embedding_model` is not X, or whose `embedding_version` is below N" is a
  query, and `chunks_unembedded_idx` serves it.
- **An answer can name its model.** The retrieval trace carries
  `embedding_model`, so a comparison between two runs is a comparison of two
  known things.
- **Mixed vectors are detectable.** A corpus half-migrated is visible as two
  distinct values in one column rather than as unexplained bad results.

**Accepted:**

- **Four columns and a probe at startup.** The probe costs one embedding call
  per process start.
- **Provenance can disagree with the index.** The database says a chunk is
  embedded; the index is where the vector actually is. The workflow writes
  provenance *after* a successful upsert, and `VALIDATE_INDEX` refuses to
  publish a document with any unembedded chunk, but the two stores are not
  transactional with each other and cannot be.

## Alternatives considered

**Trust configuration.** Simplest, and it is the failure mode this ADR exists to
prevent. The setting is a claim about the server, not a fact about it.

**A collection per model.** Genuinely appealing: `chunks_bge_small_384` cannot
be confused with `chunks_minilm_384`, and switching models is a config change
plus a rebuild rather than a migration. Rejected for now because it multiplies
operational surface — collection lifecycle, aliasing, cleanup of abandoned
collections — to solve a problem the dimensionality check already catches. Worth
revisiting in Phase 14 if evaluation needs several models live at once.

**Store the vector in PostgreSQL too, as pgvector.** Removes the two-store
consistency question entirely. Rejected in
[ADR-003](ADR-003-qdrant-vs-pgvector-vs-opensearch.md) for reasons that still
hold; provenance is the smaller price.

**The lesson worth keeping:** the dangerous failures in a retrieval system are
the ones that produce well-formed numbers. A dimension mismatch raises; a model
mismatch returns a confident ranking of the wrong things. Anything that can only
be caught by comparison has to be recorded at write time, because at read time
there is nothing left to compare against.
