# ADR-005: DBOS for durable workflows, not Celery and Redis

**Status:** Accepted · **Date:** 2026-08-27

## Context

Ingestion is a long multi-step process: fetch, hash, deduplicate, parse,
normalize, chunk, embed, index, validate, publish. Embedding a large repository
takes minutes. The process will be restarted mid-flight — deploys, OOM kills,
node failures.

Requirements:

- Steps are idempotent and retries are safe
- A duplicate upload does not duplicate index records
- A workflow **recovers after process restart** and continues where it stopped
- Failed documents expose diagnostic information
- Partial ingestion is never visible as fully indexed content

An in-process `asyncio.create_task` fails every one of these: the work vanishes
on restart with no record it was ever running.

## Decision

**DBOS durable workflows, backed by the PostgreSQL instance we already run.**

## Alternatives considered

### Celery with Redis

The default choice, and it is genuinely mature. But:

- **Two more services** — a broker and usually a result backend.
- **Redis is not durable by default.** With default persistence settings a
  crash loses queued tasks. Configuring AOF with `fsync` moves the problem
  rather than solving it, and now there is a second durability story to operate.
- **Task state and business state live in different systems.** "This document's
  ingestion failed at the embed step" spans a Redis result and a PostgreSQL row,
  which cannot be read consistently and cannot be updated atomically.
- **Recovery is manual.** Celery retries a task; it does not resume a
  multi-step workflow at the step that failed. Resumability has to be built by
  hand, which means building exactly what DBOS provides.

### Temporal

Genuinely excellent at this problem and the right answer at scale. But it is a
server cluster plus workers plus its own datastore — a large operational
commitment for a system with one workflow type.

### Hand-rolled state machine in PostgreSQL

A `jobs` table, a status column, a poller. Understandable and dependency-free.
But it is DBOS's model reimplemented worse: step-level checkpointing, retry
accounting, and crash recovery are each subtle, and getting them wrong produces
duplicate embeddings and phantom documents.

## Why DBOS

- **Durability lives in the database we already have.** Workflow state and
  business state are in the same PostgreSQL instance, so a step and its
  business write commit in **one transaction**. That is the property that makes
  "did this step run?" answerable without a distributed protocol.
- **Recovery is automatic.** On restart, DBOS resumes incomplete workflows from
  the last completed step. Completed steps do not re-run.
- **It is a library, not a service.** No broker, no scheduler, no extra
  deployment.
- **Steps are the unit of durability**, which maps exactly onto the
  `IngestionStep` enum already in the contract, so the UI renders real workflow
  progress rather than an estimate.

## Idempotency: which operations are safe to retry

| Operation | Idempotent | Made safe by |
| --- | --- | --- |
| Fetch source | Yes | Read-only |
| Compute content hash | Yes | Pure function of bytes |
| Detect duplicate | Yes | Read-only query |
| Parse / normalize / chunk | Yes | Pure functions of input |
| Generate embeddings | Yes | Same text, same model, same vector |
| Write canonical metadata | **Only with care** | `ON CONFLICT` keyed on `(tenant_id, content_hash)` |
| Upsert vectors | Yes | Deterministic chunk ids; upsert overwrites |
| Publish | Yes | Idempotent status transition |
| Charge a bill / send an email | **No** | Not present in this workflow, and must not be added without an outbox |

`StartIngestion` requires a client-supplied `idempotency_key`. A repeated call
with the same key and tenant returns the existing job and sets `created: false`,
so a retried request never starts a second workflow.

## Consequences

**Accepted:**

- Workflow load lands on PostgreSQL. Fine at this scale; if it stops being fine,
  that measurement is the trigger to revisit.
- DBOS is a younger project than Celery. Contained by keeping workflow
  definitions thin — each step calls an application service, so the logic is
  testable without DBOS and portable if it is ever replaced.
- Steps must be written to be idempotent. That is a discipline, and the table
  above is the checklist.

**Gained:**

- Ingestion survives restarts with no bespoke recovery code.
- One datastore, one backup, one consistency model.
- No broker, no result backend, no cache to operate or secure.
