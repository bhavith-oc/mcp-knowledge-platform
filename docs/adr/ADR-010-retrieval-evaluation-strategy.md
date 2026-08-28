# ADR-010: Measured retrieval evaluation

**Status:** Accepted · **Date:** 2026-08-27

## Context

Retrieval quality is easy to change and hard to observe. A chunk-size tweak, a
fusion weight, a reranker swap — each plausibly improves things, and each can
quietly make them worse. The usual approach is to try three favourite queries
and ship if they look better. Those three queries are the ones already known to
work.

Without measurement, the pipeline's phases (dense → hybrid → reranking) are
articles of faith rather than improvements.

## Decision

**Build evaluation from the beginning, on a small checked-in dataset, with
metrics computed by repeatable commands.**

```bash
make eval-retrieval   # Recall@K, Precision@K, MRR, nDCG, hit rate
make eval-rag         # citation correctness, groundedness, relevance
```

The dataset lives in the repository and is version-controlled alongside the code
it evaluates, so a metric change is attributable to a specific commit.

## Retrieval metrics, and what each one catches

| Metric | Question | Catches |
| --- | --- | --- |
| **Recall@K** | Of the relevant chunks, how many are in the top K? | The primary RAG failure: the answer was never retrieved, so generation cannot succeed |
| **Precision@K** | Of the top K, how many are relevant? | Context dilution — noise crowding out signal in a finite context window |
| **MRR** | How high is the *first* relevant result? | Poor ordering when only the top few chunks fit in the prompt |
| **nDCG** | Are more relevant results ranked higher, discounted by position? | Ranking quality with graded relevance, which is what reranking targets |
| **Hit rate** | Was *any* relevant chunk retrieved? | Total misses — queries the corpus simply does not answer |

Recall@K matters most. A generator cannot cite evidence that was not retrieved,
so recall bounds the whole system.

## Answer metrics

| Metric | Question |
| --- | --- |
| **Citation correctness** | Does each citation point at a location that actually supports the claim? |
| **Groundedness** | Is every claim traceable to retrieved context, or did the model invent it? |
| **Answer relevance** | Does the answer address the question asked? |
| **Context relevance** | Was the retrieved context actually about the question? |

Citation correctness is non-negotiable. A fabricated citation is worse than no
answer, because it looks verified.

## Why a small checked-in dataset

- **Reviewable.** A relevance judgement is a claim about the corpus, and it
  belongs in a pull request where it can be argued with.
- **Deterministic.** The same commit yields the same numbers.
- **Honest about size.** A few dozen queries with graded judgements is enough to
  catch a regression. It is not enough to prove a small improvement is real, and
  the reports will say so rather than implying more confidence than exists.
- **Growable.** A query that fails in production becomes a new evaluation case,
  so the dataset tracks real failure modes rather than imagined ones.

## Comparing implementations without changing application code

Retrieval sits behind the `VectorIndex` port
([ADR-003](ADR-003-qdrant-vs-pgvector-vs-opensearch.md)), so the benchmark
harness runs the same dataset through different implementations — Qdrant,
pgvector, OpenSearch — and different pipeline configurations, with no
application change.

This is what makes each retrieval phase a claim rather than a hope:

| Phase | Claim to be demonstrated |
| --- | --- |
| 4 → 7 | Hybrid retrieval beats dense-only on the same dataset |
| 7 → 8 | Reranking improves nDCG enough to justify its latency |
| Any | A chunking change did not regress recall |

Phase 7 and Phase 8 each require a before/after comparison. If the numbers do
not move, the phase's complexity is not kept.

## Latency is measured alongside quality

Reranking improves ranking and costs a cross-encoder forward pass per candidate.
Reporting nDCG without p95 latency hides half the trade. Every evaluation report
carries both, and per-stage timings come from the same `StageTrace` records the
Retrieval Inspector renders — one instrumentation source, two consumers.

## CI

Evaluation runs on pull requests that touch retrieval, chunking, embedding or
prompts. A significant drop in Recall@K or citation correctness fails the build.

Thresholds are ranges, not exact values: embedding servers and LLMs are not
bit-deterministic, so an exact-match assertion would be permanently flaky.

## Consequences

**Accepted:**

- Building and maintaining relevance judgements is real work.
- A small dataset can mislead about small differences. Reports state the sample
  size next to every metric.
- Evaluation runs are slower than unit tests, so they are scoped to relevant
  changes rather than every commit.

**Gained:**

- Retrieval changes are evaluated on evidence rather than anecdote.
- Regressions are caught in CI instead of by a user with a bad answer.
- Each pipeline stage must earn its complexity with a number.
