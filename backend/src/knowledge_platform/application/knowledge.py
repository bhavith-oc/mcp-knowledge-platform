"""Read-side use cases.

Each method follows the same shape: authorize, resolve scope, open one
tenant-scoped transaction, do the work. Nothing here knows what a Protobuf
message is, which is what lets ConnectRPC and MCP call it unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

from knowledge_platform.application.authorization import (
    require_knowledge_base_access,
    require_readable_base,
    visible_knowledge_bases,
)
from knowledge_platform.application.context import CallContext
from knowledge_platform.domain.content import decode_text
from knowledge_platform.domain.errors import FailedPreconditionError, NotFoundError
from knowledge_platform.domain.identifiers import is_identifier
from knowledge_platform.domain.identity import Role
from knowledge_platform.domain.models import Document, DocumentStatus, KnowledgeBase, Page
from knowledge_platform.domain.pagination import (
    Cursor,
    clamp_page_size,
    decode_cursor,
    encode_cursor,
)
from knowledge_platform.domain.ports import Database, ObjectStore


@dataclass(frozen=True, slots=True)
class DocumentDetail:
    document: Document

    # Empty until Phase 3 stores bytes in object storage.
    content: str = ""


class KnowledgeService:
    """Application service backing `knowledge.v1.KnowledgeService`.

    The name matches the Protobuf service deliberately: one capability, exposed
    over several transports, not a per-transport reinterpretation of it.
    """

    def __init__(
        self, database: Database, object_store: ObjectStore, *, cursor_secret: bytes
    ) -> None:
        self._database = database
        self._object_store = object_store
        self._cursor_secret = cursor_secret

    async def list_knowledge_bases(
        self, ctx: CallContext, *, page_size: int, page_token: str
    ) -> Page[KnowledgeBase]:
        cursor = self._decode(page_token, ctx)
        limit = clamp_page_size(page_size)

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            items, next_cursor = await uow.knowledge_bases.list(limit=limit, cursor=cursor)

        # Filtering after the query rather than inside it, because a principal
        # with an organization-wide reader role sees everything and the common
        # case should not pay for a predicate. Correct because the query is
        # already tenant-scoped: this narrows within a tenant, never across.
        allowed = visible_knowledge_bases(ctx.principal)
        if allowed is not None:
            items = [kb for kb in items if kb.id in allowed]

        return Page(
            items=tuple(items),
            next_cursor=self._encode(next_cursor),
        )

    async def list_documents(
        self,
        ctx: CallContext,
        *,
        knowledge_base_id: str,
        status: DocumentStatus | None,
        page_size: int,
        page_token: str,
    ) -> Page[Document]:
        cursor = self._decode(page_token, ctx)
        limit = clamp_page_size(page_size)

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            # A named knowledge base is checked before the query runs. An
            # identifier the caller cannot read is rejected, not silently
            # dropped: dropping it would return results from a narrower set
            # than requested with no indication, hiding an authorization event
            # inside a normal-looking response.
            if knowledge_base_id:
                await require_readable_base(uow, ctx, knowledge_base_id)

            items, next_cursor = await uow.documents.list(
                limit=limit,
                knowledge_base_id=knowledge_base_id or None,
                status=status,
                cursor=cursor,
            )

        if not knowledge_base_id:
            allowed = visible_knowledge_bases(ctx.principal)
            if allowed is not None:
                items = [d for d in items if d.knowledge_base_id in allowed]

        return Page(items=tuple(items), next_cursor=self._encode(next_cursor))

    async def get_document(
        self, ctx: CallContext, *, document_id: str, include_content: bool
    ) -> DocumentDetail:
        # A malformed identifier cannot name an existing document, so it is
        # rejected here rather than reaching the database as invalid UUID text
        # -- which raises InvalidTextRepresentation and surfaces as a 500,
        # reporting a client error as a server fault.
        if not is_identifier(document_id):
            raise NotFoundError(
                "That document does not exist.",
                log_detail=f"malformed document id {document_id!r}",
            )

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            document = await uow.documents.get(document_id)

        # Row-level security already made another tenant's document invisible,
        # so `None` covers both "absent" and "not yours" without the handler
        # having to decide which to report.
        if document is None:
            raise NotFoundError("That document does not exist.")

        require_knowledge_base_access(ctx.principal, document.knowledge_base_id, Role.KB_READER)

        if not include_content:
            return DocumentDetail(document=document)

        # Content lives in object storage; only the key lives in the database.
        # A document with no current version has no bytes to return, which is
        # the normal state of one that has not finished ingesting.
        if document.current_version_id is None:
            raise FailedPreconditionError(
                "That document has not finished ingesting yet.",
                log_detail=f"document {document.id} has no current version",
            )

        async with self._database.tenant_scope(ctx.tenant_id) as uow:
            version = await uow.documents.get_version(document.current_version_id)

        if version is None:
            raise NotFoundError(
                "That document content is not available.",
                log_detail=f"version {document.current_version_id} missing",
            )

        raw = await self._object_store.get(version.object_key)
        return DocumentDetail(document=document, content=decode_text(raw))

    def _decode(self, token: str, ctx: CallContext) -> Cursor | None:
        """An empty token means "first page", which is not an error."""
        if not token:
            return None
        return decode_cursor(token, secret=self._cursor_secret, tenant_id=ctx.tenant_id)

    def _encode(self, cursor: Cursor | None) -> str | None:
        """None means "no more results", which the contract renders as an empty token."""
        if cursor is None:
            return None
        return encode_cursor(cursor, secret=self._cursor_secret)
