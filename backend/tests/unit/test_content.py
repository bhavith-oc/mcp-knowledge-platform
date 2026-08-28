"""Validating untrusted uploaded content.

Every test here supplies input a hostile client would send.
"""

from __future__ import annotations

import pytest

from knowledge_platform.domain.content import (
    content_hash,
    decode_text,
    detect_media_type,
    object_key,
    sanitize_filename,
    validate_upload,
)
from knowledge_platform.domain.errors import InvalidArgumentError


class TestFilenameSanitization:
    @pytest.mark.parametrize(
        ("hostile", "expected"),
        [
            ("../../etc/passwd", "passwd"),
            ("..\\..\\windows\\system32\\config", "config"),
            ("/absolute/path/notes.md", "notes.md"),
            ("....//....//escape.md", "escape.md"),
            ("normal.md", "normal.md"),
        ],
    )
    def test_path_traversal_is_neutralized(self, hostile: str, expected: str) -> None:
        """A filename reaches an object key and a displayed path. Neither may
        contain traversal sequences or separators."""
        assert sanitize_filename(hostile) == expected

    def test_control_characters_are_removed(self) -> None:
        """A newline in a filename can forge a log line; a NUL can truncate a path."""
        assert sanitize_filename("notes\n\r\x00.md") == "notes.md"

    def test_unicode_is_normalized_before_filtering(self) -> None:
        """Compatibility forms normalize into characters the filter would
        otherwise never see.

        Written as escapes rather than literals: the fullwidth forms are
        visually indistinguishable from ASCII in most editors, which is exactly
        why they are worth testing and exactly why pasting them into source is
        a bad idea.
        """
        # FULLWIDTH LATIN SMALL LETTERS N O T E S, FULL STOP, M D.
        fullwidth = "\uff4e\uff4f\uff54\uff45\uff53\uff0e\uff4d\uff44"
        assert sanitize_filename(fullwidth) == "notes.md"

    @pytest.mark.parametrize("hostile", ["", "   ", "...", "///", "\x00\x01"])
    def test_unusable_filenames_are_rejected_not_repaired(self, hostile: str) -> None:
        """A caller who sends nonsense should learn it was refused, rather than
        find a file with an invented name."""
        with pytest.raises(InvalidArgumentError):
            sanitize_filename(hostile)

    def test_a_long_filename_is_truncated_but_keeps_its_extension(self) -> None:
        """The extension decides the parser, so it must survive truncation."""
        result = sanitize_filename("a" * 400 + ".md")
        assert len(result) <= 255
        assert result.endswith(".md")


class TestMediaTypeDetection:
    def test_a_renamed_pdf_is_rejected(self) -> None:
        """The declared type is an assertion; the bytes are the fact."""
        with pytest.raises(InvalidArgumentError, match="application/pdf"):
            detect_media_type("notes.md", "text/markdown", b"%PDF-1.7\nfake")

    @pytest.mark.parametrize(
        ("signature", "label"),
        [
            (b"\x89PNG\r\n\x1a\n", "image/png"),
            (b"\xff\xd8\xff\xe0", "image/jpeg"),
            (b"PK\x03\x04", "application/zip"),
            (b"\x7fELF\x02", "application/x-executable"),
        ],
    )
    def test_binary_signatures_are_rejected(self, signature: bytes, label: str) -> None:
        with pytest.raises(InvalidArgumentError, match=label.split("/")[1]):
            detect_media_type("notes.txt", "text/plain", signature + b"payload")

    def test_a_nul_byte_marks_content_as_binary(self) -> None:
        """Catches formats with no known signature."""
        with pytest.raises(InvalidArgumentError, match="not text"):
            detect_media_type("notes.txt", "text/plain", b"text\x00more")

    def test_an_extension_that_disagrees_with_the_declared_type_is_rejected(self) -> None:
        """A mismatch is a signal, not a formatting quirk. Refuse rather than
        guess which the caller meant."""
        with pytest.raises(InvalidArgumentError, match="does not match"):
            detect_media_type("notes.md", "text/plain", b"hello")

    def test_an_unsupported_type_is_rejected_by_name(self) -> None:
        with pytest.raises(InvalidArgumentError, match="application/pdf"):
            detect_media_type("report.pdf", "application/pdf", b"harmless text")

    def test_the_extension_resolves_the_type_when_none_is_declared(self) -> None:
        assert detect_media_type("notes.md", "", b"# Hi") == "text/markdown"

    def test_media_type_parameters_are_ignored(self) -> None:
        """`text/markdown; charset=utf-8` is still text/markdown."""
        assert (
            detect_media_type("notes.md", "text/markdown; charset=utf-8", b"# Hi")
            == "text/markdown"
        )

    def test_an_undeterminable_type_is_rejected(self) -> None:
        with pytest.raises(InvalidArgumentError, match="could not be determined"):
            detect_media_type("noextension", "", b"hello")


class TestDecoding:
    def test_invalid_utf8_is_rejected_rather_than_replaced(self) -> None:
        """`errors="replace"` would silently corrupt the document, producing
        chunks with replacement characters that get embedded and cited as if
        they were the author's words."""
        with pytest.raises(InvalidArgumentError, match="UTF-8"):
            decode_text(b"\xff\xfe\x41\x00")

    def test_valid_utf8_survives_intact(self) -> None:
        assert decode_text("héllo — wörld".encode()) == "héllo — wörld"


class TestValidateUpload:
    def test_a_valid_markdown_upload_passes(self) -> None:
        result = validate_upload(
            filename="notes.md",
            declared_media_type="text/markdown",
            content=b"# Title\n\nBody.",
            max_bytes=1024,
        )
        assert result.media_type == "text/markdown"
        assert result.filename == "notes.md"
        assert result.size_bytes == 14

    def test_an_oversized_upload_is_rejected(self) -> None:
        with pytest.raises(InvalidArgumentError, match="larger than"):
            validate_upload(
                filename="big.md",
                declared_media_type="text/markdown",
                content=b"a" * 2048,
                max_bytes=1024,
            )

    def test_size_is_checked_before_anything_else(self) -> None:
        """An oversized upload should not also be parsed, decoded and hashed."""
        with pytest.raises(InvalidArgumentError, match="larger than"):
            validate_upload(
                filename="../../etc/passwd",  # would also fail sanitization
                declared_media_type="application/pdf",  # and type detection
                content=b"a" * 2048,
                max_bytes=1024,
            )

    def test_an_empty_upload_is_rejected(self) -> None:
        with pytest.raises(InvalidArgumentError, match="empty"):
            validate_upload(
                filename="empty.md",
                declared_media_type="text/markdown",
                content=b"",
                max_bytes=1024,
            )

    def test_the_sanitized_filename_is_what_gets_stored(self) -> None:
        result = validate_upload(
            filename="../../etc/notes.md",
            declared_media_type="text/markdown",
            content=b"# Hi",
            max_bytes=1024,
        )
        assert result.filename == "notes.md"


class TestContentHash:
    def test_identical_bytes_hash_identically(self) -> None:
        assert content_hash(b"hello") == content_hash(b"hello")

    def test_different_bytes_hash_differently(self) -> None:
        assert content_hash(b"hello") != content_hash(b"hello ")

    def test_the_hash_is_lowercase_hex_of_the_expected_length(self) -> None:
        digest = content_hash(b"anything")
        assert len(digest) == 64
        assert digest == digest.lower()


class TestObjectKey:
    def test_the_key_is_content_addressed(self) -> None:
        """Derived from the content hash, not a version number.

        The version is assigned by the database on insert, so a key built from
        it cannot be computed beforehand -- which invites a provisional key and
        a correction that gets forgotten.
        """
        key = object_key(
            tenant_id="t1", document_id="d1", content_hash="abc123", filename="notes.md"
        )
        assert key == "t1/d1/abc123/notes.md"

    def test_identical_content_produces_an_identical_key(self) -> None:
        """Which is what makes re-writing the object a genuine no-op."""
        args = {"tenant_id": "t1", "document_id": "d1", "content_hash": "abc", "filename": "a.md"}
        assert object_key(**args) == object_key(**args)

    def test_the_tenant_leads_the_key(self) -> None:
        """So per-tenant export, deletion and lifecycle rules are one prefix."""
        key = object_key(tenant_id="tenant-1", document_id="d", content_hash="h", filename="f.md")
        assert key.startswith("tenant-1/")
