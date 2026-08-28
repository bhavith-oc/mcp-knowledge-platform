"""Validating untrusted uploaded content.

Everything here treats its input as hostile. A filename is chosen by whoever
uploads it, a declared media type is an assertion rather than a fact, and the
bytes may be anything.

Three rules:

1. A filename never reaches a filesystem path or an object key unsanitized.
2. A declared media type is checked against the actual bytes, never trusted.
3. Size is bounded before the content is buffered, not after.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass

from knowledge_platform.domain.errors import InvalidArgumentError

# What the platform can parse today. PDF and code arrive in Phase 9.
SUPPORTED_MEDIA_TYPES = {
    "text/markdown": (".md", ".markdown"),
    "text/plain": (".txt", ".text", ""),
}

_EXTENSION_TO_MEDIA_TYPE = {
    ext: media_type
    for media_type, extensions in SUPPORTED_MEDIA_TYPES.items()
    for ext in extensions
    if ext
}

# Anything outside this set is stripped from a filename. Deliberately a
# whitelist: a blacklist of dangerous characters is a list you will always be
# one entry short on.
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._\- ]")

_MAX_FILENAME_LENGTH = 255

# Byte sequences that mean "this is not text", checked against the actual
# content rather than the declared type.
_BINARY_SIGNATURES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"PK\x03\x04", "application/zip"),
    (b"\x7fELF", "application/x-executable"),
    (b"GIF8", "image/gif"),
)


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    """An upload that has passed every check."""

    filename: str
    media_type: str
    content: bytes
    content_hash: str

    @property
    def size_bytes(self) -> int:
        return len(self.content)


def sanitize_filename(filename: str) -> str:
    """Reduce a client-supplied filename to something safe to store.

    A filename reaches two dangerous places: an object storage key and a
    document path shown to users. Neither may contain traversal sequences, path
    separators, or control characters.

    Rejects rather than silently repairs when nothing usable remains, because a
    caller who sent `../../etc/passwd` should learn their input was refused, not
    find a file named `etcpasswd`.
    """
    if not filename or not filename.strip():
        raise InvalidArgumentError(
            "A filename is required.",
            field_violations={"filename": "must not be empty"},
        )

    # Normalize first: `.�üˢ` and similar can normalize into ASCII that would
    # otherwise slip past the character filter.
    normalized = unicodedata.normalize("NFKC", filename)

    # Take the last path component under both separators, so `a/b\c.md`
    # yields `c.md` regardless of which platform produced it.
    candidate = normalized.replace("\\", "/").rsplit("/", 1)[-1]

    # Strip control characters explicitly. A newline in a filename can forge a
    # log line; a NUL can truncate a C-level path.
    candidate = "".join(ch for ch in candidate if ch.isprintable())

    cleaned = _SAFE_FILENAME.sub("", candidate).strip(" .")

    if not cleaned:
        raise InvalidArgumentError(
            "That filename is not usable.",
            log_detail=f"filename rejected: {filename!r}",
            field_violations={"filename": "contains no usable characters"},
        )

    if len(cleaned) > _MAX_FILENAME_LENGTH:
        # Truncate from the front so the extension survives, since the
        # extension is what determines the parser.
        stem, dot, extension = cleaned.rpartition(".")
        keep = _MAX_FILENAME_LENGTH - len(extension) - len(dot)
        cleaned = f"{stem[:keep]}{dot}{extension}"

    return cleaned


def detect_media_type(filename: str, declared: str, content: bytes) -> str:
    """Resolve the media type, refusing to take the client's word for it.

    A declared type is an assertion. Trusting it lets a caller upload a PDF
    labelled `text/markdown` and have it parsed as text, or worse, have a later
    phase hand it to a parser that was never meant to see it.
    """
    _reject_binary_content(content)

    extension = f".{filename.rsplit('.', 1)[-1].lower()}" if "." in filename else ""
    from_extension = _EXTENSION_TO_MEDIA_TYPE.get(extension)

    # A media type may carry parameters: "text/markdown; charset=utf-8".
    declared_type = declared.split(";", 1)[0].strip().lower()

    if declared_type and declared_type not in SUPPORTED_MEDIA_TYPES:
        raise InvalidArgumentError(
            f"Files of type {declared_type!r} are not supported yet.",
            field_violations={
                "media_type": f"supported types: {', '.join(sorted(SUPPORTED_MEDIA_TYPES))}"
            },
        )

    if declared_type and from_extension and declared_type != from_extension:
        # A mismatch is a signal, not a formatting quirk. Refuse rather than
        # guess which of the two the caller meant.
        raise InvalidArgumentError(
            "The file extension does not match the declared type.",
            log_detail=f"declared={declared_type!r} extension={extension!r}",
            field_violations={"media_type": f"{filename} looks like {from_extension}"},
        )

    resolved = declared_type or from_extension
    if resolved is None:
        raise InvalidArgumentError(
            "The file type could not be determined.",
            field_violations={"filename": "add a .md or .txt extension, or declare a media type"},
        )
    return resolved


def _reject_binary_content(content: bytes) -> None:
    """Refuse content that is demonstrably not text.

    Checked against the bytes, so a renamed PDF is caught regardless of what
    the filename or the declared type claims.
    """
    for signature, kind in _BINARY_SIGNATURES:
        if content.startswith(signature):
            raise InvalidArgumentError(
                f"That looks like {kind}, which is not supported yet.",
                log_detail=f"binary signature {signature!r} in a text upload",
                field_violations={"content": "expected UTF-8 text"},
            )

    # A NUL byte in the first block is the classic heuristic for binary
    # content, and catches formats without a known signature.
    if b"\x00" in content[:8192]:
        raise InvalidArgumentError(
            "That file is not text.",
            log_detail="NUL byte within the first 8 KiB",
            field_violations={"content": "expected UTF-8 text"},
        )


def decode_text(content: bytes) -> str:
    """Decode UTF-8, rejecting anything that is not.

    `errors="replace"` would be friendlier and would silently corrupt the
    document, producing chunks with replacement characters that later get
    embedded and cited as if they were the author's words.
    """
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidArgumentError(
            "That file is not valid UTF-8 text.",
            log_detail=f"decode failed at byte {exc.start}",
            field_violations={"content": "must be UTF-8"},
        ) from exc


def validate_upload(
    *, filename: str, declared_media_type: str, content: bytes, max_bytes: int
) -> ValidatedUpload:
    """Run every check, in the cheapest-first order."""
    # Size first: it is a length check on bytes already in memory, and the
    # remaining checks are pointless if the upload is going to be rejected.
    if len(content) > max_bytes:
        raise InvalidArgumentError(
            f"That file is larger than the {max_bytes // (1024 * 1024)} MB limit.",
            field_violations={"content": f"{len(content)} bytes exceeds {max_bytes}"},
        )

    if not content:
        raise InvalidArgumentError(
            "That file is empty.",
            field_violations={"content": "must not be empty"},
        )

    safe_name = sanitize_filename(filename)
    media_type = detect_media_type(safe_name, declared_media_type, content)
    decode_text(content)  # raises if the bytes are not UTF-8

    return ValidatedUpload(
        filename=safe_name,
        media_type=media_type,
        content=content,
        content_hash=content_hash(content),
    )


def content_hash(content: bytes) -> str:
    """SHA-256 of the raw bytes, lowercase hex.

    Drives deduplication, version detection and integrity checking. Computed
    over the original bytes rather than the normalized text, so a change in
    line endings alone still produces a new version -- the stored object really
    is different.
    """
    return hashlib.sha256(content).hexdigest()


def object_key(*, tenant_id: str, document_id: str, content_hash: str, filename: str) -> str:
    """Build the object storage key for a document version.

    **Content-addressed**, not version-numbered. The version number is assigned
    by the database when the row is inserted, so a key built from it cannot be
    computed until after the insert -- which invites writing a provisional key,
    correcting it afterwards, and leaving the two out of step when the
    correction is forgotten.

    A content hash is known before anything is written. Identical bytes always
    produce the same key, so re-writing them is a genuine no-op rather than a
    second object.

    Tenant first, so everything belonging to one organization shares a prefix,
    which makes per-tenant export, deletion and lifecycle rules a single prefix
    operation.

    Every structural component is server-generated. The only client-influenced
    part is the filename, and it has already been sanitized.
    """
    return f"{tenant_id}/{document_id}/{content_hash}/{filename}"
