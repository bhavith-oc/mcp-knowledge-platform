# ADR-008: OpenAI-compatible model interfaces

**Status:** Accepted · **Date:** 2026-08-27

## Context

The platform needs embeddings, a chat-completion model, and later a
cross-encoder reranker. Binding directly to one vendor's SDK makes switching a
code change across the codebase, and makes local development require a paid API
key.

## Decision

**Define provider interfaces in the domain layer. Implement them against the
OpenAI-compatible HTTP API.**

Default local implementation: **Hugging Face Text Embeddings Inference**, which
serves `/v1/embeddings`. Chat completion targets any OpenAI-compatible endpoint —
Ollama, vLLM, llama.cpp, or a hosted provider.

## The ports

```python
class EmbeddingProvider(Protocol):
    @property
    def model_id(self) -> str: ...
    @property
    def dimensions(self) -> int: ...
    async def embed(self, texts: Sequence[str]) -> Sequence[Vector]: ...

class LlmProvider(Protocol):
    async def complete(self, prompt: Prompt) -> Completion: ...
    def stream(self, prompt: Prompt) -> AsyncIterator[CompletionChunk]: ...

class Reranker(Protocol):
    async def rerank(
        self, query: str, candidates: Sequence[Chunk]
    ) -> Sequence[ScoredChunk]: ...
```

The application layer depends on these, never on `httpx` or a vendor SDK.

## Why OpenAI-compatible rather than a vendor SDK

- It has become the de facto interface. TEI, vLLM, Ollama, llama.cpp, LiteLLM
  and most hosted providers all speak it, so one adapter reaches all of them.
- Local development needs no API key and no network egress.
- Swapping providers is configuration (`KP_LLM_BASE_URL`, `KP_LLM_MODEL`), not
  a code change.
- It is plain HTTP and JSON, so a failing call is reproducible with `curl` —
  which matters more for debugging than it sounds.

## Embedding versioning, and why it is not optional

Vectors from different models are **not comparable**. Cosine similarity between
a `bge-small` vector and an `all-MiniLM` vector is a meaningless number that
looks like a valid score. Nothing in the vector store will object.

Therefore every stored vector persists:

- `embedding_model` — e.g. `BAAI/bge-small-en-v1.5`
- `embedding_dimensions` — e.g. `384`
- `embedding_version` — increments when the model or preprocessing changes
- `generated_at`

Enforcement:

1. A query embedded with model X only searches vectors from model X.
2. A dimension mismatch is rejected at write time, not discovered at query time.
3. Changing `KP_EMBEDDING_MODEL` is a **migration**, not a restart.

### Safe re-embedding migration

Because PostgreSQL is canonical ([ADR-004](ADR-004-postgres-source-of-truth.md))
and the index is rebuildable, re-embedding is a rebuild rather than a data
migration:

1. Deploy with the new model configured but not yet active.
2. Create a new Qdrant collection, or a new named vector, for the new model.
3. Re-embed every chunk from canonical chunk text into the new target.
4. Validate: compare Recall@K on the evaluation set (Phase 14) between old and
   new. A regression stops the migration here.
5. Flip the active model atomically.
6. Drop the old vectors once the new ones have served traffic without incident.

At no point does a query mix vector spaces, and rollback is a flip back.

## Why not LiteLLM now

LiteLLM adds provider routing, fallback, cost tracking, rate limiting and
centralized model policy. All useful — none needed by a system with one model
per role and no production traffic.

Adding a gateway now would add a hop in the latency path, a service to operate,
and a second place model configuration lives.

**Revisit when** any of these becomes true: multiple providers must be routed
between; automatic fallback on provider outage is required; per-tenant cost
attribution is needed; or rate limiting must be centralized rather than
per-adapter. Because the application depends on `LlmProvider` and not on a
vendor, introducing LiteLLM is a new adapter implementation, not a refactor.

## Consequences

**Accepted:**

- Provider-specific features outside the common interface are not directly
  reachable. If one is genuinely needed, it is added to the port deliberately,
  which forces the question of whether every provider can satisfy it.
- The OpenAI-compatible surface varies slightly between servers. Adapters
  normalize the differences and integration tests pin the behaviour.

**Gained:**

- Local development runs entirely offline after model download.
- Provider changes are configuration.
- Embedding-model changes are a validated, reversible migration rather than a
  silent corruption of every similarity score.
