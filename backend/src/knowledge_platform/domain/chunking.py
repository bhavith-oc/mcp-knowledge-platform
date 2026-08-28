"""Splitting a document into retrievable passages.

Chunking is the least glamorous decision in a RAG system and one of the most
consequential. A chunk is the unit that gets embedded, retrieved and cited, so
its boundaries decide what an answer can be grounded in.

Two failure modes bound the choice:

- **Too large**: the embedding averages several unrelated ideas, so it matches
  everything weakly and nothing strongly. Retrieved context also wastes the
  model's window on text that is not about the question.
- **Too small**: a passage loses the context that makes it meaningful. "It
  defaults to 30 seconds" is useless without knowing what "it" is.

The strategy here is **structure first, size second**: split at headings, and
only fall back to size-based splitting inside a section that is too long. A
heading boundary is a real semantic boundary that the author already chose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from knowledge_platform.domain.parsing import ParsedDocument

# Defaults in characters rather than tokens. Token counts need a tokenizer,
# which is model-specific and would tie chunking to an embedding provider --
# and a re-chunk invalidates every stored citation, so that coupling is
# expensive to undo.
#
# At the measured median of 3.6 characters per token, 1,800 characters is about
# 500 tokens. That is inside a 512-token model limit for most content and not
# for all of it: the densest 1% of this project's own chunks reach 665 tokens.
# Bounding tokens by bounding characters is therefore an approximation, and the
# residue is handled where the real tokenizer lives -- see the embedding
# adapter and ADR-015.
DEFAULT_MAX_CHARS = 1800
DEFAULT_MIN_CHARS = 200
DEFAULT_OVERLAP_CHARS = 200

# Paragraph break, then sentence end, then line break. Splitting mid-sentence
# is the last resort.
_PARAGRAPH = re.compile(r"\n\s*\n")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True, slots=True)
class TextChunk:
    """A passage plus enough position to build a citation from it."""

    ordinal: int
    text: str
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    heading: str

    @property
    def char_count(self) -> int:
        return len(self.text)


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    max_chars: int = DEFAULT_MAX_CHARS
    min_chars: int = DEFAULT_MIN_CHARS

    # Repeated text at each boundary, so a sentence split across two chunks is
    # complete in at least one of them. Costs storage and duplicate retrieval
    # hits; buys not losing an answer that straddles a boundary.
    overlap_chars: int = DEFAULT_OVERLAP_CHARS

    def __post_init__(self) -> None:
        if self.overlap_chars >= self.max_chars:
            raise ValueError("overlap must be smaller than max_chars, or chunking cannot advance")
        if self.min_chars > self.max_chars:
            raise ValueError("min_chars must not exceed max_chars")


def chunk_document(
    document: ParsedDocument, config: ChunkingConfig | None = None
) -> list[TextChunk]:
    """Split a parsed document into chunks.

    Returns an empty list for an empty document rather than one empty chunk:
    an empty chunk would be embedded, indexed and retrievable, and would match
    queries weakly for no reason.
    """
    config = config or ChunkingConfig()
    if not document.text.strip():
        return []

    sections = _split_at_headings(document)

    pieces: list[tuple[int, int]] = []
    for start, end in sections:
        section = document.text[start:end]
        if len(section) <= config.max_chars:
            pieces.append((start, end))
        else:
            pieces.extend(_split_oversized(document.text, start, end, config))

    merged = _merge_undersized(document.text, pieces, config)
    return [_build(document, start, end, ordinal) for ordinal, (start, end) in enumerate(merged)]


def _split_at_headings(document: ParsedDocument) -> list[tuple[int, int]]:
    """Section boundaries, using the author's own headings.

    A document with no headings is one section, which then falls through to
    size-based splitting.
    """
    if not document.headings:
        return [(0, len(document.text))]

    boundaries = [h.offset for h in document.headings]

    # Text before the first heading is its own section -- often a preamble or
    # an abstract, and losing it would lose the document's summary.
    if boundaries[0] > 0:
        boundaries.insert(0, 0)

    boundaries.append(len(document.text))
    return [
        (boundaries[i], boundaries[i + 1])
        for i in range(len(boundaries) - 1)
        if boundaries[i + 1] > boundaries[i]
    ]


def _split_oversized(
    text: str, start: int, end: int, config: ChunkingConfig
) -> list[tuple[int, int]]:
    """Split one oversized section, preferring natural boundaries.

    Tries paragraph breaks, then sentence ends, then line breaks, then a hard
    cut. Each fallback is worse than the last, and the hard cut only happens
    for text with no structure at all -- minified content, or a single enormous
    line.
    """
    pieces: list[tuple[int, int]] = []
    cursor = start

    while cursor < end:
        limit = min(cursor + config.max_chars, end)

        if limit < end:
            limit = _best_boundary(text, cursor, limit)

        pieces.append((cursor, limit))

        if limit >= end:
            break

        # Step back by the overlap, but never behind where this piece started,
        # or the loop would not advance.
        overlap_start = max(limit - config.overlap_chars, cursor + 1)
        cursor = _align_to_word(text, overlap_start, limit)

    return pieces


def _align_to_word(text: str, position: int, limit: int) -> int:
    """Nudge an overlap boundary forward off the middle of a word.

    Stepping back a fixed number of characters routinely lands mid-word, so a
    chunk begins "xt. Install text..." -- which reads badly in a citation and
    embeds slightly worse, because the leading fragment is noise the model has
    to account for.

    Only ever moves forward, and never past `limit`, so the loop still advances.
    """
    if position <= 0 or position >= limit:
        return position
    if text[position - 1].isspace() or text[position].isspace():
        return position

    space = text.find(" ", position, limit)
    newline = text.find("\n", position, limit)

    candidates = [c + 1 for c in (space, newline) if c != -1]
    if not candidates:
        return position
    return min(candidates)


def _best_boundary(text: str, start: int, limit: int) -> int:
    """The latest natural boundary at or before `limit`.

    Searches only the final third of the window, so a boundary is never chosen
    so early that the chunk becomes tiny.
    """
    window_start = start + (limit - start) * 2 // 3
    window = text[window_start:limit]

    paragraph = list(_PARAGRAPH.finditer(window))
    if paragraph:
        return window_start + paragraph[-1].end()

    sentence = list(_SENTENCE_END.finditer(window))
    if sentence:
        return window_start + sentence[-1].end()

    newline = window.rfind("\n")
    if newline != -1:
        return window_start + newline + 1

    # No structure at all. A hard cut is worse than a natural boundary and far
    # better than an unbounded chunk.
    return limit


def _merge_undersized(
    text: str, pieces: list[tuple[int, int]], config: ChunkingConfig
) -> list[tuple[int, int]]:
    """Fold tiny pieces into their neighbour, and stop as soon as they are big enough.

    A document of many short headings otherwise produces a chunk per heading,
    each too small to carry meaning -- "## Configuration" embedded alone matches
    every configuration question equally and answers none.

    Merging stops when the accumulated piece reaches `min_chars`, **not** when
    it reaches `max_chars`. Absorbing up to the maximum turns a document of
    several short sections into one chunk covering several unrelated topics,
    which is the other failure this module exists to avoid: a handbook with
    Deployment, On-call and Expenses sections becomes a single vector that is
    near all three questions and answers none of them well.

    So the rule is "grow a runt until it is viable", not "pack chunks full".
    Heading boundaries are the author's own structure, and structure is
    preserved wherever a piece can stand on its own.
    """
    if not pieces:
        return []

    merged: list[tuple[int, int]] = [pieces[0]]

    for start, end in pieces[1:]:
        previous_start, previous_end = merged[-1]
        accumulated_length = previous_end - previous_start
        combined_length = end - previous_start

        if (
            accumulated_length < config.min_chars
            and combined_length <= config.max_chars
            # Only merge pieces that are genuinely adjacent. Pieces from
            # `_split_oversized` overlap, so this slice is empty for them; a
            # gap would mean silently swallowing the text in between.
            and text[previous_end:start].strip() == ""
        ):
            merged[-1] = (previous_start, end)
        else:
            merged.append((start, end))

    return merged


def _build(document: ParsedDocument, start: int, end: int, ordinal: int) -> TextChunk:
    """Attach position and heading to a piece of text.

    Offsets are into the *normalized* text, which is why normalization has to
    be deterministic: a citation stored today must resolve against the same
    document parsed tomorrow.
    """
    raw = document.text[start:end]
    stripped = raw.strip()

    # Stripping shifts the boundaries, so the recorded offsets must shift too,
    # or a citation would point a few characters off.
    leading = len(raw) - len(raw.lstrip())
    true_start = start + leading
    true_end = true_start + len(stripped)

    return TextChunk(
        ordinal=ordinal,
        text=stripped,
        start_offset=true_start,
        end_offset=true_end,
        start_line=document.line_at(true_start),
        end_line=document.line_at(max(true_end - 1, true_start)),
        heading=document.heading_at(true_start),
    )


# Characters per token, measured rather than assumed: 1,071 chunks of this
# project's own Markdown, tokenized by the bge-small-en-v1.5 server, gave a
# median of 3.60 and a minimum of 2.27. The common "four characters per token"
# figure is for prose without code, and it under-counts technical writing by
# about ten percent.
CHARS_PER_TOKEN = 3.6


def estimate_tokens(text: str) -> int:
    """Approximate token count, for reporting only.

    Deliberately not used for chunk sizing. An accurate count needs the
    embedding model's own tokenizer, and tying chunk boundaries to one model
    would make switching models a re-chunk rather than a re-embed -- and a
    re-chunk invalidates every stored citation.

    It is an average, not a bound: the densest chunks in the same sample ran at
    2.27 characters per token, so a chunk at `max_chars` can exceed a 512-token
    model limit. That case is handled at the embedding boundary, not here.
    """
    return max(1, int(len(text) / CHARS_PER_TOKEN))
