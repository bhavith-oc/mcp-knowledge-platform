"""Parsing and chunking.

Pure functions, so these are the fastest and most numerous tests in the
project. They are also where retrieval quality is decided: a chunk is the unit
that gets embedded, retrieved and cited.
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from knowledge_platform.domain.chunking import ChunkingConfig, chunk_document, estimate_tokens
from knowledge_platform.domain.parsing import normalize, parse, parse_markdown


class TestNormalization:
    def test_line_endings_are_canonicalized(self) -> None:
        """Otherwise byte offsets differ between a file authored on Windows and
        the same content on Unix, and a stored citation stops resolving."""
        assert normalize("a\r\nb\rc\nd") == "a\nb\nc\nd"

    def test_a_byte_order_mark_is_stripped(self) -> None:
        """It is invisible, and would otherwise become part of the first heading."""
        assert normalize("﻿# Title") == "# Title"

    def test_trailing_whitespace_is_removed_per_line(self) -> None:
        assert normalize("a   \nb\t\n") == "a\nb"

    def test_long_runs_of_blank_lines_collapse(self) -> None:
        """Preserves paragraph structure while stopping a padded document from
        consuming a context window."""
        assert normalize("a\n\n\n\n\n\nb") == "a\n\nb"

    def test_normalization_is_idempotent(self) -> None:
        """It has to be: a citation stored today must resolve against the same
        document parsed tomorrow."""
        messy = "﻿# T\r\n\r\n\r\n\r\nbody   \r\n"
        assert normalize(normalize(messy)) == normalize(messy)


class TestMarkdownParsing:
    def test_atx_headings_are_found_with_their_levels(self) -> None:
        doc = parse_markdown("# One\n\ntext\n\n## Two\n\n### Three")
        assert [(h.level, h.text) for h in doc.headings] == [
            (1, "One"),
            (2, "Two"),
            (3, "Three"),
        ]

    def test_setext_headings_are_found(self) -> None:
        doc = parse_markdown("Title\n=====\n\nbody\n\nSection\n-------")
        assert [(h.level, h.text) for h in doc.headings] == [(1, "Title"), (2, "Section")]

    def test_hashes_inside_a_fenced_block_are_not_headings(self) -> None:
        """Missing this turns every shell script in the corpus into a heading."""
        doc = parse_markdown("# Real\n\n```bash\n# a comment\n## another\n```\n\n## Also real")
        assert [h.text for h in doc.headings] == ["Real", "Also real"]

    def test_tilde_fences_are_handled_too(self) -> None:
        doc = parse_markdown("# Real\n\n~~~\n# not a heading\n~~~\n")
        assert [h.text for h in doc.headings] == ["Real"]

    def test_the_title_prefers_the_first_top_level_heading(self) -> None:
        doc = parse_markdown("## Sub\n\n# Main\n\n## Other", fallback_title="file.md")
        assert doc.title == "Main"

    def test_the_title_falls_back_to_the_filename(self) -> None:
        doc = parse_markdown("just text, no headings", fallback_title="notes.md")
        assert doc.title == "notes.md"

    def test_line_numbers_are_one_based(self) -> None:
        doc = parse_markdown("# One\nsecond\nthird")
        assert doc.line_at(0) == 1
        assert doc.line_at(doc.text.index("second")) == 2
        assert doc.line_at(doc.text.index("third")) == 3

    def test_the_enclosing_heading_is_found_for_an_offset(self) -> None:
        doc = parse_markdown("# A\n\nalpha\n\n## B\n\nbravo")
        assert doc.heading_at(doc.text.index("alpha")) == "A"
        assert doc.heading_at(doc.text.index("bravo")) == "B"

    def test_text_before_the_first_heading_has_no_heading(self) -> None:
        doc = parse_markdown("preamble\n\n# First\n\nbody")
        assert doc.heading_at(0) == ""


class TestDispatch:
    def test_plain_text_gets_no_headings(self) -> None:
        doc = parse("text/plain", "# Not a heading here\n\nbody")
        assert doc.headings == ()

    def test_an_unknown_media_type_falls_back_to_plain_text(self) -> None:
        doc = parse("application/octet-stream", "# x")
        assert doc.headings == ()


class TestChunking:
    def test_an_empty_document_produces_no_chunks(self) -> None:
        """An empty chunk would be embedded, indexed and retrievable, and would
        match every query weakly for no reason."""
        assert chunk_document(parse("text/plain", "   \n\n  ")) == []

    def test_a_short_document_is_one_chunk(self) -> None:
        chunks = chunk_document(parse("text/markdown", "# T\n\nShort body."))
        assert len(chunks) == 1
        assert chunks[0].text == "# T\n\nShort body."

    def test_sections_split_at_headings(self) -> None:
        """A heading boundary is a semantic boundary the author already chose."""
        text = "# A\n\n" + "alpha " * 60 + "\n\n# B\n\n" + "bravo " * 60
        chunks = chunk_document(parse("text/markdown", text))
        assert len(chunks) == 2
        assert chunks[0].heading == "A"
        assert chunks[1].heading == "B"

    def test_an_oversized_section_is_split(self) -> None:
        text = "# A\n\n" + ("word " * 2000)
        chunks = chunk_document(parse("text/markdown", text), ChunkingConfig(max_chars=500))
        assert len(chunks) > 1
        assert all(c.char_count <= 700 for c in chunks)

    def test_chunks_do_not_start_mid_word(self) -> None:
        """The overlap steps back a fixed distance, which routinely lands inside
        a word -- producing a chunk that begins 'xt. Install...'. That reads
        badly in a citation and embeds slightly worse."""
        text = "# A\n\n" + ("supercalifragilistic " * 300)
        chunks = chunk_document(parse("text/markdown", text), ChunkingConfig(max_chars=400))
        for chunk in chunks[1:]:
            first = chunk.text.split(" ", 1)[0].lstrip("#").strip()
            assert first in ("", "supercalifragilistic"), f"chunk starts mid-word: {first!r}"

    def test_tiny_sections_are_merged_into_their_neighbour(self) -> None:
        """A document of many short headings otherwise produces a chunk per
        heading, each too small to carry meaning."""
        text = "\n\n".join(f"## H{i}\n\nshort" for i in range(8))
        chunks = chunk_document(parse("text/markdown", text))
        assert len(chunks) < 8

    def test_ordinals_are_contiguous_from_zero(self) -> None:
        text = "# A\n\n" + ("word " * 3000)
        chunks = chunk_document(parse("text/markdown", text), ChunkingConfig(max_chars=400))
        assert [c.ordinal for c in chunks] == list(range(len(chunks)))

    def test_offsets_are_strictly_increasing(self) -> None:
        text = "# A\n\n" + ("word " * 3000)
        chunks = chunk_document(parse("text/markdown", text), ChunkingConfig(max_chars=400))
        for previous, following in pairwise(chunks):
            assert following.start_offset > previous.start_offset

    def test_offsets_resolve_back_to_the_original_text(self) -> None:
        """A citation is only trustworthy if its offsets still point at the
        text they were derived from."""
        document = parse("text/markdown", "# A\n\n" + ("word " * 500))
        for chunk in chunk_document(document, ChunkingConfig(max_chars=400)):
            assert document.text[chunk.start_offset : chunk.end_offset] == chunk.text

    def test_line_numbers_bracket_the_chunk(self) -> None:
        document = parse("text/markdown", "# A\n\nline two\nline three\nline four\n")
        for chunk in chunk_document(document):
            assert 1 <= chunk.start_line <= chunk.end_line

    def test_chunking_is_deterministic(self) -> None:
        """Re-ingesting unchanged content must produce identical chunks, or
        every stored citation shifts."""
        document = parse("text/markdown", "# A\n\n" + ("word " * 900))
        first = chunk_document(document)
        second = chunk_document(document)
        assert [(c.start_offset, c.end_offset) for c in first] == [
            (c.start_offset, c.end_offset) for c in second
        ]

    def test_no_chunk_is_empty_or_untrimmed(self) -> None:
        document = parse("text/markdown", "# A\n\n\n\nbody\n\n## B\n\n\n\nmore")
        for chunk in chunk_document(document):
            assert chunk.text
            assert chunk.text == chunk.text.strip()


class TestMerging:
    """Merging grows runts; it does not pack chunks full.

    Found in Phase 4: a handbook of five short sections became one chunk
    covering five unrelated topics, which is the "too large" failure the module
    exists to avoid, arriving through the rule meant to prevent "too small".
    """

    HANDBOOK = (
        "# Handbook\n\n"
        "## Deployment\n\n" + "Deploys run every weekday at fourteen hundred UTC. " * 3 + "\n\n"
        "## On-call\n\n" + "The rotation is weekly and hands over on Monday. " * 3 + "\n\n"
        "## Expenses\n\n" + "Claims are submitted monthly and need approval. " * 3 + "\n\n"
        "## Timeouts\n\n" + "The default statement timeout is thirty seconds. " * 3 + "\n"
    )

    def test_short_sections_do_not_collapse_into_one_chunk(self) -> None:
        chunks = chunk_document(parse("text/markdown", self.HANDBOOK))
        assert len(chunks) > 1, "distinct topics must not merge into a single vector"

    def test_merging_stops_once_a_piece_is_viable(self) -> None:
        config = ChunkingConfig(max_chars=1800, min_chars=200, overlap_chars=200)
        chunks = chunk_document(parse("text/markdown", self.HANDBOOK), config)

        # Every chunk except possibly the last reaches the minimum: that is what
        # merging is for. None runs away towards max_chars: that is what the
        # stopping rule is for.
        assert all(c.char_count >= config.min_chars for c in chunks[:-1])
        assert all(c.char_count < config.max_chars for c in chunks)

    def test_a_heading_only_section_is_still_absorbed(self) -> None:
        text = "## Configuration\n\n## Timeouts\n\n" + "The default is thirty seconds. " * 12
        chunks = chunk_document(parse("text/markdown", text))
        assert len(chunks) == 1, "a bare heading must not become a chunk of its own"


class TestChunkingConfig:
    def test_overlap_must_be_smaller_than_the_chunk(self) -> None:
        """Otherwise the loop cannot advance and chunking never terminates."""
        with pytest.raises(ValueError, match="overlap"):
            ChunkingConfig(max_chars=100, overlap_chars=100)

    def test_minimum_must_not_exceed_the_maximum(self) -> None:
        with pytest.raises(ValueError, match="min_chars"):
            ChunkingConfig(max_chars=100, min_chars=200, overlap_chars=10)


def test_token_estimate_is_positive_even_for_one_character() -> None:
    """A zero would make a chunk look free to a later budgeting step."""
    assert estimate_tokens("a") >= 1
