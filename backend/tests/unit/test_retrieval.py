"""Query normalization, limits and candidate sizing.

Pure functions, so these need nothing running. The stage pipeline itself is
tested against real infrastructure in `tests/integration/test_search.py`.
"""

from __future__ import annotations

import pytest

from knowledge_platform.domain.retrieval import (
    DEFAULT_LIMIT,
    MAX_CANDIDATES,
    MAX_LIMIT,
    RetrievalStage,
    candidate_count,
    clamp_limit,
    normalize_query,
    rank_and_score,
)


class TestQueryNormalization:
    def test_whitespace_is_collapsed_and_trimmed(self) -> None:
        assert normalize_query("  how   do I\tconfigure\ntimeouts? ") == (
            "how do I configure timeouts?"
        )

    def test_zero_width_characters_are_removed(self) -> None:
        """Invisible characters change what a query matches, for no visible reason."""
        assert normalize_query("time\u200bout") == "timeout"  # zero-width space

    def test_directional_overrides_are_removed(self) -> None:
        assert normalize_query("\u202edeploys") == "deploys"  # right-to-left override

    def test_case_is_preserved(self) -> None:
        """Case folding is harmful here.

        The embedding model was trained on natural text and uses case as signal;
        an acronym lowercased is a different token sequence. This is the
        opposite of what a lexical index would want, which is why Phase 7's
        sparse path will normalize differently.
        """
        assert normalize_query("Why is TLS failing") == "Why is TLS failing"

    def test_punctuation_is_preserved(self) -> None:
        assert normalize_query("what is a chunk?") == "what is a chunk?"

    def test_accents_survive_normalization(self) -> None:
        assert normalize_query("café naïve") == "café naïve"

    def test_fullwidth_characters_fold_to_ascii(self) -> None:
        assert normalize_query("\uff21\uff30\uff29 key") == "API key"  # fullwidth "API"

    def test_normalization_is_idempotent(self) -> None:
        """A stored query and a re-normalized one must embed identically."""
        query = "  How   do\u200b I\tconfigure  timeouts? "
        once = normalize_query(query)
        assert normalize_query(once) == once


class TestLimits:
    def test_an_unset_limit_becomes_the_default(self) -> None:
        """Zero is what an unset proto int32 decodes to; it must not mean "none"."""
        assert clamp_limit(0) == DEFAULT_LIMIT

    def test_a_negative_limit_becomes_the_default(self) -> None:
        assert clamp_limit(-5) == DEFAULT_LIMIT

    def test_an_oversized_limit_is_clamped(self) -> None:
        assert clamp_limit(10_000) == MAX_LIMIT

    def test_a_reasonable_limit_is_respected(self) -> None:
        assert clamp_limit(7) == 7


class TestCandidateSizing:
    def test_more_candidates_are_fetched_than_returned(self) -> None:
        """Later stages need something to work with.

        Phase 7 fuses two ranked lists and Phase 8 reranks a candidate set.
        Fetching exactly `limit` would leave both nothing to improve on.
        """
        assert candidate_count(10) > 10

    def test_the_candidate_pool_is_bounded(self) -> None:
        assert candidate_count(MAX_LIMIT) <= MAX_CANDIDATES

    def test_the_pool_is_never_smaller_than_the_limit(self) -> None:
        for limit in (1, 10, 50, MAX_LIMIT):
            assert candidate_count(limit) >= limit


class TestRanking:
    def test_ranks_are_contiguous_from_zero(self) -> None:
        chunks = [(object(), 0.9), (object(), 0.5), (object(), 0.1)]
        scored = rank_and_score(chunks, RetrievalStage.DENSE_SEARCH)  # type: ignore[arg-type]
        assert [s.rank for s in scored] == [0, 1, 2]

    def test_the_given_order_is_preserved(self) -> None:
        """Ranking is the entire output of retrieval; re-sorting here would discard it."""
        chunks = [(object(), 0.3), (object(), 0.9)]
        scored = rank_and_score(chunks, RetrievalStage.DENSE_SEARCH)  # type: ignore[arg-type]
        assert [s.score for s in scored] == [0.3, 0.9]

    def test_the_stage_is_recorded_on_every_result(self) -> None:
        """Scores are only comparable within a stage, so each carries its origin."""
        scored = rank_and_score([(object(), 1.0)], RetrievalStage.RERANK)  # type: ignore[arg-type]
        assert scored[0].stage is RetrievalStage.RERANK


@pytest.mark.parametrize("query", ["", "   ", "\u200b\u200b"])
def test_a_query_of_only_invisible_characters_normalizes_to_empty(query: str) -> None:
    """The service rejects this; the domain reports it faithfully rather than guessing."""
    assert normalize_query(query) == ""
