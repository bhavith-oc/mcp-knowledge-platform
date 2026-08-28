"""Dense retrieval.

The pipeline is a sequence of named stages, each one timed and recorded. Phase 7
inserts sparse search and fusion, Phase 8 inserts reranking, and Phase 5 adds
generation; none of them changes the shape, because the stage list is data
rather than control flow.

Two properties hold regardless of which stages are present:

- **The tenant filter is applied inside the index**, not after it. A post-filter
  scores every tenant's vectors and then discards what the caller may not see,
  which can return an empty page while matches exist further down a list that
  was never fetched.
- **The policy filter runs before results are returned**, so authorization is
  never something a later stage -- or a language model -- is trusted to respect.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence

from knowledge_platform.application.authorization import (
    require_readable_base,
    visible_knowledge_bases,
)
from knowledge_platform.application.context import CallContext
from knowledge_platform.domain import retrieval as domain
from knowledge_platform.domain.errors import InvalidArgumentError
from knowledge_platform.domain.identifiers import is_identifier
from knowledge_platform.domain.models import Chunk
from knowledge_platform.domain.ports import Database, EmbeddingProvider, VectorIndex
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)


class RetrievalService:
    """Application service backing `knowledge.v1.KnowledgeService.Search`."""

    def __init__(
        self,
        database: Database,
        embedder: EmbeddingProvider,
        index: VectorIndex,
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._index = index

    async def search(
        self,
        ctx: CallContext,
        *,
        query: str,
        restriction: domain.RetrievalFilter,
        limit: int,
        mode: domain.RetrievalMode,
        include_trace: bool,
    ) -> domain.SearchResult:
        if mode is not domain.RetrievalMode.DENSE:
            # Honest refusal rather than a silent downgrade. A caller asking for
            # hybrid and receiving dense would compare two strategies that were
            # never actually different.
            from knowledge_platform.domain.errors import UnimplementedError

            raise UnimplementedError(f"{mode.value.capitalize()} retrieval", arrives_in="Phase 7")

        started = time.perf_counter()
        trace = domain.RetrievalTrace(
            retrieval_id=str(uuid.uuid4()),
            original_query=query,
            mode=mode,
            embedding_model=self._embedder.describe().name,
        )

        limit = domain.clamp_limit(limit)
        scope = await self._authorize(ctx, restriction)

        normalized = self._normalize(query, trace)
        vector = await self._embed(normalized, trace)
        matches = await self._dense_search(ctx, vector, restriction, scope, limit, trace)
        results = await self._resolve_and_filter(ctx, matches, limit, trace)

        trace.total_duration_ms = round((time.perf_counter() - started) * 1000, 2)

        _log.info(
            "search_completed",
            retrieval_id=trace.retrieval_id,
            results=len(results),
            duration_ms=trace.total_duration_ms,
        )

        return domain.SearchResult(
            retrieval_id=trace.retrieval_id,
            results=results,
            trace=trace if include_trace else None,
        )

    # --- Stages ------------------------------------------------------------

    async def _authorize(
        self, ctx: CallContext, restriction: domain.RetrievalFilter
    ) -> frozenset[str] | None:
        """Resolve which knowledge bases this search may touch.

        A base the caller named but cannot read -- or that does not exist -- is
        **rejected**, not silently dropped. Dropping it returns results from a
        narrower set than requested with no indication, so the caller believes
        they searched somewhere they did not. That matters more here than for a
        listing: an empty result set reads as "nothing matched", never as "that
        place was not searched".

        A **document** id, by contrast, is a filter value rather than an
        authorization boundary, so an unknown one narrows to nothing rather
        than raising. Only its shape is checked, so malformed text cannot reach
        the index.

        Returns `None` for a principal who may read every base in the tenant,
        meaning "do not narrow".
        """
        for document_id in restriction.document_ids:
            if not is_identifier(document_id):
                raise InvalidArgumentError(
                    "That document identifier is not valid.",
                    field_violations={"filter.document_ids": "must be a UUID"},
                )

        if restriction.knowledge_base_ids:
            async with self._database.tenant_scope(ctx.tenant_id) as uow:
                for knowledge_base_id in restriction.knowledge_base_ids:
                    await require_readable_base(uow, ctx, knowledge_base_id)

        return visible_knowledge_bases(ctx.principal)

    def _normalize(self, query: str, trace: domain.RetrievalTrace) -> str:
        stage = self._stage(domain.RetrievalStage.NORMALIZE, trace)
        started = time.perf_counter()

        normalized = domain.normalize_query(query)
        if len(normalized) < domain.MIN_QUERY_CHARS:
            raise InvalidArgumentError(
                "A query is required.",
                field_violations={"query": "must not be empty"},
            )
        if len(normalized) > domain.MAX_QUERY_CHARS:
            raise InvalidArgumentError(
                f"That query is longer than the {domain.MAX_QUERY_CHARS} character limit.",
                field_violations={"query": f"{len(normalized)} characters"},
            )

        trace.normalized_query = normalized
        stage.input_count = 1
        stage.output_count = 1
        stage.attributes["characters"] = str(len(normalized))
        stage.duration_ms = self._elapsed(started)
        return normalized

    async def _embed(self, query: str, trace: domain.RetrievalTrace) -> tuple[float, ...]:
        stage = self._stage(domain.RetrievalStage.EMBED, trace)
        started = time.perf_counter()

        vector = await self._embedder.embed_query(query)

        model = self._embedder.describe()
        stage.input_count = 1
        stage.output_count = 1
        stage.attributes["model"] = model.name
        stage.attributes["dimensions"] = str(len(vector))
        stage.duration_ms = self._elapsed(started)
        return vector

    async def _dense_search(
        self,
        ctx: CallContext,
        vector: tuple[float, ...],
        restriction: domain.RetrievalFilter,
        scope: frozenset[str] | None,
        limit: int,
        trace: domain.RetrievalTrace,
    ) -> Sequence[tuple[str, float]]:
        stage = self._stage(domain.RetrievalStage.DENSE_SEARCH, trace)
        started = time.perf_counter()

        # Narrow to the caller's readable bases when they hold per-base grants.
        # This is an optimization of the policy filter below, not a replacement
        # for it: the authoritative check runs against rows read through
        # row-level security.
        bases = tuple(restriction.knowledge_base_ids)
        if not bases and scope is not None:
            bases = tuple(sorted(scope))

        candidates = domain.candidate_count(limit)

        matches = await self._index.search(
            vector=vector,
            tenant_id=ctx.tenant_id,
            limit=candidates,
            knowledge_base_ids=bases,
            document_ids=tuple(restriction.document_ids),
            metadata=dict(restriction.metadata),
            created_after=restriction.created_after,
        )

        stage.input_count = candidates
        stage.output_count = len(matches)
        stage.attributes["requested"] = str(candidates)
        stage.attributes["knowledge_bases"] = str(len(bases)) if bases else "all"
        stage.duration_ms = self._elapsed(started)
        return [(m.chunk_id, m.score) for m in matches]

    async def _resolve_and_filter(
        self,
        ctx: CallContext,
        matches: Sequence[tuple[str, float]],
        limit: int,
        trace: domain.RetrievalTrace,
    ) -> tuple[domain.ScoredChunk, ...]:
        """Load chunk text from PostgreSQL, then drop anything the caller may not read.

        The index returns identifiers and scores only. Everything rendered --
        text, heading, line numbers -- comes from the canonical store, so a
        stale index can return a chunk that no longer exists and the result is
        a missing row rather than stale content presented as current.
        """
        stage = self._stage(domain.RetrievalStage.POLICY_FILTER, trace)
        started = time.perf_counter()
        stage.input_count = len(matches)

        if not matches:
            stage.duration_ms = self._elapsed(started)
            return ()

        scores = dict(matches)
        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            chunks = await uow.chunks.get_many([chunk_id for chunk_id, _ in matches])

        allowed = visible_knowledge_bases(ctx.principal)
        by_id: dict[str, Chunk] = {
            chunk.id: chunk
            for chunk in chunks
            if allowed is None or chunk.knowledge_base_id in allowed
        }

        # Re-ordered by the index's ranking, not by the database's. The
        # database returns rows in whatever order it likes; the ranking is the
        # entire output of retrieval.
        ordered = [
            (by_id[chunk_id], scores[chunk_id]) for chunk_id, _ in matches if chunk_id in by_id
        ]

        dropped = len(matches) - len(ordered)
        if dropped:
            # Worth a log line: a large drop means either a stale index or an
            # authorization boundary doing real work, and the two need
            # different responses.
            _log.info(
                "retrieval_candidates_dropped",
                retrieval_id=trace.retrieval_id,
                dropped=dropped,
                of=len(matches),
            )

        results = domain.rank_and_score(ordered[:limit], domain.RetrievalStage.DENSE_SEARCH)

        stage.output_count = len(results)
        stage.candidates = results
        stage.attributes["dropped"] = str(dropped)
        stage.duration_ms = self._elapsed(started)
        return results

    # --- Helpers -----------------------------------------------------------

    @staticmethod
    def _stage(stage: domain.RetrievalStage, trace: domain.RetrievalTrace) -> domain.StageTrace:
        record = domain.StageTrace(stage=stage)
        trace.stages.append(record)
        return record

    @staticmethod
    def _elapsed(started: float) -> float:
        return round((time.perf_counter() - started) * 1000, 2)
