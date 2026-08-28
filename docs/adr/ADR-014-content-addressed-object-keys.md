# ADR-014: Content-addressed object storage keys

**Status:** Accepted · **Date:** 2026-08-28

## Context

Phase 3 gave documents bytes. PostgreSQL holds the metadata — a document row, a
version row, chunk rows — and an S3-compatible store holds the original file.
The version row carries an `object_key`, and everything that later reads a
document follows it.

The obvious key is version-numbered:

```
{tenant_id}/{document_id}/v{version}/{filename}
```

It reads well and sorts usefully. It is also unbuildable at the moment it is
needed. The version number is assigned by the database — `add_version` computes
it from the rows already present — so the key cannot be computed until after the
insert, and the insert is what stores the key.

The first implementation resolved that by writing a provisional key, then
correcting it. The correction was written for one path and forgotten on
another, and the result was a document whose row said `.../v0/handbook.md` and
whose bytes were at `.../v1/handbook.md`. Every write succeeded. Every read
returned `NotFoundError`, and no test failed, because the tests at that point
asserted the job succeeded rather than that the content came back.

## Decision

**Derive the object key from the SHA-256 of the content, not from the version
number.**

```python
def object_key(*, tenant_id: str, document_id: str, content_hash: str, filename: str) -> str:
    return f"{tenant_id}/{document_id}/{content_hash}/{filename}"
```

The hash is known before anything is written — it is computed during upload
validation, in the `HASH` step, before a row exists. The key is therefore fully
determined at the point of use. There is no provisional value, so there is
nothing to correct, so there is no path on which the correction can be missed.

## Consequences

**Gained:**

- **Writes are idempotent by construction.** Identical bytes produce an
  identical key, so re-running `UPSERT_VECTORS` after a crash overwrites the
  same object with the same content. Phase 10 replays steps freely.
- **No ordering constraint between the database and the store.** The key does
  not depend on anything the insert returns, so the two writes can happen in
  either order, or concurrently.
- **The tenant prefix is a real boundary.** Every object an organization owns
  shares `{tenant_id}/`, so per-tenant export, deletion and lifecycle rules are
  one prefix operation rather than a query-then-delete loop.
- **Integrity is checkable without a database.** The key states what the bytes
  should hash to.

**Accepted:**

- **Keys are not human-sortable by recency.** `v3` after `v2` is legible; two
  hashes are not. Version ordering lives in the database, which is where the
  question is actually asked.
- **Two documents with identical content in the same knowledge base would share
  a hash** but not a key, because the document id is still in the path.
  Deduplication catches that case earlier anyway.
- **Deleting a version's bytes is not automatically safe** if another version
  of the same document points at the same hash. Phase 8 handles deletion and
  must check for other references before removing an object.

## Alternatives considered

**Version-numbered keys with a two-phase write** — insert the row, then compute
the key, then update the row, then store the bytes. This is what failed. It also
widens the window in which a row points at an object that does not exist yet.

**A UUID per version, assigned by the application.** This removes the ordering
problem too, and the application can generate it before the insert. It loses
idempotency: a retried step generates a new UUID and writes a second copy of
identical bytes, which then have to be garbage-collected.

**Bytes in PostgreSQL as `bytea`.** Removes the second system entirely and makes
the write one transaction. Rejected in [ADR-004](ADR-004-postgres-source-of-truth.md):
documents are large, and every byte would inflate the table, the backups and the
write-ahead log, and would have to pass through the application to reach a
client. Object storage streams and expires; a database column does neither.

**The lesson worth keeping:** the version-numbered key was not wrong because
version numbers are a bad idea. It was wrong because it required a value that
did not exist yet, and every design that requires a value before it exists
invites a placeholder that something has to remember to fix.
