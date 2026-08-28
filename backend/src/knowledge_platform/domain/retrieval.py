"""Retrieval: query normalization, candidates, and the trace that explains them.

Everything here is transport-agnostic and free of I/O. The Protobuf messages in
`knowledge.v1` mirror these shapes, but the pipeline is defined by these types
so the MCP adapter in Phase 11 and the Retrieval Inspector in Phase 6 describe
the same thing rather than two parallel vocabularies.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from knowledge_platform.domain.models import Chunk

# Bounds on what a query may be. A query is embedded, so an unbounded one is an
# unbounded amount of work on a request thread.
MAX_QUERY_CHARS = 2000
MIN_QUERY_CHARS = 1

DEFAULT_LIMIT = 10
MAX_LIMIT = 100

# Retrieval fetches more candidates than it returns, so later stages have
# something to work with: Phase 7 fuses two ranked lists and Phase 8 reranks a
# candidate set. Fetching exactly `limit` would leave both nothing to improve.
CANDIDATE_MULTIPLIER = 4
MAX_CANDIDATES = 200


class RetrievalMode(StrEnum):
    DENSE = "dense"
    SPARSE = "sparse"
    HYBRID = "hybrid"


class RetrievalStage(StrEnum):
    NORMALIZE = "normalize"
    EMBED = "embed"
    DENSE_SEARCH = "dense_search"
    SPARSE_SEARCH = "sparse_search"
    FUSION = "fusion"
    RERANK = "rerank"
    POLICY_FILTER = "policy_filter"
    CONTEXT_BUILD = "context_build"
    GENERATE = "generate"


@dataclass(frozen=True, slots=True)
class RetrievalFilter:
    """Server-side restrictions applied before retrieval touches the index.

    Tenant scope is deliberately absent: it comes from the authenticated
    principal and is injected by the adapter, so a client cannot widen it by
    constructing a filter.
    """

    knowledge_base_ids: tuple[str, ...] = ()
    document_ids: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict)
    created_after: datetime | None = None


@dataclass(frozen=True, slots=True)
class ScoredChunk:
    chunk: Chunk
    score: float
    rank: int
    stage: RetrievalStage


@dataclass(slots=True)
class StageTrace:
    """What one pipeline stage did.

    Mutable, because a stage records its outcome as it completes. Frozen
    everywhere else in the domain; this is the one place a builder is simpler
    than threading partial values through.
    """

    stage: RetrievalStage
    duration_ms: float = 0.0
    input_count: int = 0
    output_count: int = 0
    candidates: tuple[ScoredChunk, ...] = ()
    attributes: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class RetrievalTrace:
    retrieval_id: str
    original_query: str
    normalized_query: str = ""
    mode: RetrievalMode = RetrievalMode.DENSE
    stages: list[StageTrace] = field(default_factory=list)
    total_duration_ms: float = 0.0
    embedding_model: str = ""
    reranker_model: str = ""


@dataclass(frozen=True, slots=True)
class SearchResult:
    retrieval_id: str
    results: tuple[ScoredChunk, ...]

    # Populated only when the caller asked for it: a trace carries every
    # candidate considered, which is both large and revealing.
    trace: RetrievalTrace | None = None


_WHITESPACE = re.compile(r"\s+")

# Zero-width and directional formatting characters. Invisible, and they change
# what a query matches -- two queries that look identical would embed
# differently and produce different results for no visible reason.
_INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")


def normalize_query(query: str) -> str:
    """Reduce a query to the form that is embedded and logged.

    Deliberately conservative. Case folding, stemming and stop-word removal are
    *harmful* to a dense retriever: the embedding model was trained on natural
    text and handles case and morphology itself, so stripping them removes
    signal the model uses.

    What is removed is only what carries no meaning: invisible characters, and
    inconsistent whitespace.
    """
    cleaned = unicodedata.normalize("NFKC", query)
    cleaned = _INVISIBLE.sub("", cleaned)
    return _WHITESPACE.sub(" ", cleaned).strip()


def clamp_limit(limit: int) -> int:
    """An unset limit means the default, not zero."""
    if limit <= 0:
        return DEFAULT_LIMIT
    return min(limit, MAX_LIMIT)


def candidate_count(limit: int) -> int:
    """How many candidates to fetch from the index for a given result count."""
    return min(max(limit * CANDIDATE_MULTIPLIER, limit), MAX_CANDIDATES)


def rank_and_score(
    chunks: list[tuple[Chunk, float]], stage: RetrievalStage
) -> tuple[ScoredChunk, ...]:
    """Attach a 0-based rank to an already-ordered list of scored chunks."""
    return tuple(
        ScoredChunk(chunk=chunk, score=score, rank=rank, stage=stage)
        for rank, (chunk, score) in enumerate(chunks)
    )
