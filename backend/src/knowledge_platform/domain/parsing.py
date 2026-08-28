"""Parsing and normalizing text documents.

Normalization exists so that every downstream stage -- chunking, offsets,
citations -- works against one canonical form. Without it, a document with
Windows line endings produces different offsets than the same document with
Unix line endings, and a citation into one does not resolve in the other.

Pure functions on strings. No I/O, no configuration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# A Markdown ATX heading: one to six hashes, a space, then the text.
# Setext headings (underlined with === or ---) are handled separately.
_ATX_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_SETEXT_UNDERLINE = re.compile(r"^(=+|-+)\s*$")

_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True, slots=True)
class Heading:
    """A heading and where it sits in the normalized text."""

    level: int
    text: str
    line: int
    offset: int


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """A document reduced to canonical text plus its structure."""

    text: str
    title: str
    headings: tuple[Heading, ...] = ()

    # Character offset of the start of each 1-based line, so a chunk's offsets
    # can be converted to line numbers without rescanning the document.
    line_offsets: tuple[int, ...] = field(default_factory=tuple)

    def line_at(self, offset: int) -> int:
        """1-based line number containing a character offset."""
        # Binary search over a sorted list; documents can be large and this is
        # called once per chunk boundary.
        import bisect

        return bisect.bisect_right(self.line_offsets, offset)

    def heading_at(self, offset: int) -> str:
        """The nearest enclosing heading for an offset, or an empty string.

        Used to give a citation somewhere meaningful to point at when the
        format has no page numbers.
        """
        found = ""
        for heading in self.headings:
            if heading.offset > offset:
                break
            found = heading.text
        return found


def normalize(text: str) -> str:
    """Reduce text to a canonical form.

    Four transformations, each with a reason:

    - **Line endings to `\\n`.** Otherwise byte offsets differ between a file
      authored on Windows and the same content authored on Unix, and a stored
      citation stops resolving.
    - **Strip a UTF-8 BOM.** It is invisible, and it would otherwise become
      part of the first heading's text.
    - **Trailing whitespace removed per line.** It carries no meaning in
      Markdown, and it inflates chunk sizes with characters nobody reads.
    - **Runs of blank lines collapsed to one.** One blank line is a paragraph
      break, which is structure worth keeping. More than one carries no
      additional meaning and would let a document padded with whitespace
      consume a context window.
    """
    text = text.removeprefix("﻿")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]

    collapsed: list[str] = []
    blank_run = 0
    for line in lines:
        if line:
            blank_run = 0
            collapsed.append(line)
            continue
        blank_run += 1
        if blank_run <= 1:
            collapsed.append(line)

    return "\n".join(collapsed).strip("\n")


def parse_markdown(text: str, *, fallback_title: str = "") -> ParsedDocument:
    """Parse Markdown into canonical text plus its heading structure.

    Deliberately not a full Markdown parser. Chunking needs headings, line
    positions and plain text -- it does not need an AST, and building one would
    mean either a dependency or a large amount of code whose failure modes are
    subtle.
    """
    normalized = normalize(text)
    lines = normalized.split("\n")

    line_offsets: list[int] = []
    headings: list[Heading] = []
    offset = 0
    in_fence = False

    for index, line in enumerate(lines):
        line_offsets.append(offset)

        # A `#` inside a fenced code block is a comment, not a heading. Missing
        # this turns every shell script in the corpus into a heading.
        if _FENCE.match(line):
            in_fence = not in_fence

        if not in_fence:
            atx = _ATX_HEADING.match(line)
            if atx:
                headings.append(
                    Heading(
                        level=len(atx.group(1)),
                        text=atx.group(2).strip(),
                        line=index + 1,
                        offset=offset,
                    )
                )
            elif (
                index > 0
                and line
                and _SETEXT_UNDERLINE.match(line)
                and lines[index - 1].strip()
                and not _ATX_HEADING.match(lines[index - 1])
            ):
                # Setext: the heading is the *previous* line, underlined.
                headings.append(
                    Heading(
                        level=1 if line.startswith("=") else 2,
                        text=lines[index - 1].strip(),
                        line=index,
                        offset=line_offsets[index - 1],
                    )
                )

        offset += len(line) + 1  # +1 for the newline that join() will add

    title = _resolve_title(headings, fallback_title)
    return ParsedDocument(
        text=normalized,
        title=title,
        headings=tuple(headings),
        line_offsets=tuple(line_offsets),
    )


def parse_text(text: str, *, fallback_title: str = "") -> ParsedDocument:
    """Parse plain text: normalization and line offsets, no structure."""
    normalized = normalize(text)
    lines = normalized.split("\n")

    line_offsets: list[int] = []
    offset = 0
    for line in lines:
        line_offsets.append(offset)
        offset += len(line) + 1

    return ParsedDocument(
        text=normalized,
        title=fallback_title,
        headings=(),
        line_offsets=tuple(line_offsets),
    )


def parse(media_type: str, text: str, *, fallback_title: str = "") -> ParsedDocument:
    """Dispatch to the parser for a media type.

    A registry rather than a chain of conditionals, so Phase 9 adds PDF and code
    by adding an entry.
    """
    parsers = {
        "text/markdown": parse_markdown,
        "text/plain": parse_text,
    }
    parser = parsers.get(media_type, parse_text)
    return parser(text, fallback_title=fallback_title)


def _resolve_title(headings: list[Heading], fallback: str) -> str:
    """Prefer the document's own first top-level heading over its filename."""
    for heading in headings:
        if heading.level == 1:
            return heading.text
    if headings:
        return headings[0].text
    return fallback
