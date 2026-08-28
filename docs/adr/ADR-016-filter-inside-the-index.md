# ADR-016: Tenant and scope filters are applied inside the index

**Status:** Accepted · **Date:** 2026-08-28

## Context

PostgreSQL enforces tenant isolation below the application, through row-level
security ([ADR-012](ADR-012-row-level-security.md)). Qdrant has no equivalent.
There are no policies, no roles, and no session variable a query is checked
against. Any caller who can name a point can read it.

So for the vector index, isolation is whatever the query says it is. There are
two places to say it.

**After the search** — fetch the nearest neighbours, then discard the ones the
caller may not see:

```python
hits = await index.search(vector=v, limit=10)
visible = [h for h in hits if h.tenant_id == ctx.tenant_id]
```

**Inside the search** — make the tenant a predicate the index evaluates while it
searches:

```python
hits = await index.search(vector=v, tenant_id=ctx.tenant_id, limit=10)
```

They look equivalent. They are not.

## The problem with post-filtering

Approximate nearest-neighbour search returns the top *k* by similarity, and then
the filter removes some of them. If the top 10 vectors all belong to another
tenant, the caller receives **nothing** — not because nothing matched, but
because the matches that would have qualified were never fetched.

This gets worse as the platform succeeds. With ten tenants of similar size, a
caller sees roughly a tenth of the candidates they asked for. The failure is
silent, it looks like "no results", and it is worst for the queries that matter
most: the ones where several tenants hold similar content.

It is also wasteful in exactly the wrong direction — the index does the full
scoring work for every tenant, and the application throws most of it away.

And it puts the security boundary in application code that a future refactor can
reorder, rather than in the query itself.

## Decision

**Every index query carries its filter, and `tenant_id` is a required parameter
with no default.**

```python
async def search(
    self,
    *,
    vector: Sequence[float],
    tenant_id: str,          # required, no default
    limit: int,
    knowledge_base_ids: Sequence[str] = (),
    document_ids: Sequence[str] = (),
    metadata: dict[str, str] | None = None,
    created_after: datetime | None = None,
) -> Sequence[VectorMatch]: ...
```

The port's signature is the control. There is no way to call it without a
tenant; forgetting one is a type error rather than a silent widening.

Every payload field a filter uses gets a Qdrant payload index, so the predicate
is evaluated against an index rather than by scanning:

```python
keyword_fields = (_TENANT, _KNOWLEDGE_BASE, _DOCUMENT, _VERSION, _MODEL)
```

Deletes carry the tenant predicate too, so a document id from one tenant cannot
address another tenant's points even by accident.

## Defence in depth

The index filter is the first control, not the only one. Retrieval returns
identifiers and scores; the chunk text is then loaded from PostgreSQL **inside a
tenant scope**, where row-level security applies:

```python
async with self._database.tenant_scope(ctx.tenant_id) as uow:
    chunks = await uow.chunks.get_many([chunk_id for chunk_id, _ in matches])
```

A point that survived a broken index filter resolves to no row, and drops out.
The two controls fail independently: one is a query predicate, the other is a
database policy, and no single mistake disables both.

This is also why the index stores no chunk text. If it did, a filter bug would
be a disclosure; as it is, the worst case is a wasted lookup.

## Consequences

**Gained:**

- **Requested results are actually returned.** The candidate pool is drawn from
  the caller's own data, so `limit` means what it says.
- **The boundary is in the signature.** A call without a tenant does not compile.
- **Less work.** The index scores fewer vectors.
- **Two independent controls**, in different systems, on different mechanisms.

**Accepted:**

- **Filtered ANN search can be slower per query** than unfiltered search on some
  index structures, because the graph traversal has to skip non-matching points.
  Qdrant's payload indexes and filterable HNSW are designed for this case, and
  at this corpus size the cost is not measurable. Worth re-measuring in Phase 14.
- **Payload duplicates identifiers PostgreSQL already holds.** Denormalization
  is the price of filtering where the vectors are.
- **Filters must be kept in step with the payload.** A payload key that stops
  being written silently disables the filter that uses it, which is why the keys
  are named constants used by both the writer and the query.

## Alternatives considered

**A collection per tenant.** Perfect isolation, and the strongest option on that
axis alone. Rejected because collection count becomes tenant count: every
tenant pays a fixed memory overhead, cross-tenant operator queries become fan-out
over N collections, and creating a tenant becomes an index operation that can
fail. Reconsider if a tenant ever needs its own retention or encryption
boundary.

**Post-filter with over-fetch.** Fetch `limit × 50` and filter down. Reduces the
empty-page problem without removing it, and the multiplier is a guess that is
wrong at some tenant count.

**Rely only on the PostgreSQL join.** The chunk lookup is already tenant-scoped,
so a foreign point resolves to nothing. True, and it means the *result set* is
safe — but the candidate pool is still contaminated, so the empty-page problem
remains and the index still does everyone else's work.

**The lesson worth keeping:** when a store has no access control of its own, the
query is the boundary — so put the boundary somewhere a caller cannot omit. A
required parameter with no default is a better control than a filter step that
lives one line further down.
