"""`knowledge.v1.KnowledgeService` handlers."""

from __future__ import annotations

from collections.abc import AsyncIterator

from connectrpc.request import RequestContext
from knowledge.v1 import knowledge_service_pb2 as pb

from knowledge_platform.api.auth import Authenticator
from knowledge_platform.api.rpc import _convert
from knowledge_platform.api.rpc._base import HandlerBase, unimplemented
from knowledge_platform.application.knowledge import KnowledgeService
from knowledge_platform.application.retrieval import RetrievalService


class KnowledgeHandler(HandlerBase):
    """Implements the generated `KnowledgeService` Protocol.

    Each method: resolve the principal, call one application service, convert
    the result. Authorization, tenant scoping and pagination decisions all
    happen inside the application service, so this file has nothing security
    relevant in it -- which is the design working.
    """

    def __init__(
        self,
        service: KnowledgeService,
        retrieval: RetrievalService,
        authenticator: Authenticator,
    ) -> None:
        super().__init__(authenticator)
        self._service = service
        self._retrieval = retrieval

    async def search(
        self, request: pb.SearchRequest, ctx: RequestContext[object, object]
    ) -> pb.SearchResponse:
        async def work() -> pb.SearchResponse:
            call = await self._context(ctx)
            result = await self._retrieval.search(
                call,
                query=request.query,
                restriction=_convert.retrieval_filter_from_proto(request.filter),
                limit=request.limit,
                mode=_convert.retrieval_mode_from_proto(request.mode),
                include_trace=request.include_trace,
            )
            return pb.SearchResponse(
                retrieval_id=result.retrieval_id,
                results=[_convert.scored_chunk_to_proto(r) for r in result.results],
                # Absent rather than empty when not requested. An empty trace
                # would be indistinguishable from a pipeline that ran no stages.
                trace=_convert.retrieval_trace_to_proto(result.trace) if result.trace else None,
            )

        return await self._guard(work)

    def ask(
        self, request: pb.AskRequest, ctx: RequestContext[object, object]
    ) -> AsyncIterator[pb.AskResponse]:
        raise unimplemented("Ask", "Phase 5, with grounded answers")

    async def get_document(
        self, request: pb.GetDocumentRequest, ctx: RequestContext[object, object]
    ) -> pb.GetDocumentResponse:
        async def work() -> pb.GetDocumentResponse:
            call = await self._context(ctx)
            detail = await self._service.get_document(
                call,
                document_id=request.document_id,
                include_content=request.include_content,
            )
            return pb.GetDocumentResponse(
                document=_convert.document_to_proto(detail.document),
                content=detail.content,
            )

        return await self._guard(work)

    async def list_documents(
        self, request: pb.ListDocumentsRequest, ctx: RequestContext[object, object]
    ) -> pb.ListDocumentsResponse:
        async def work() -> pb.ListDocumentsResponse:
            call = await self._context(ctx)
            page = await self._service.list_documents(
                call,
                knowledge_base_id=request.knowledge_base_id,
                status=_convert.document_status_from_proto(request.status),
                page_size=request.page.page_size,
                page_token=request.page.page_token,
            )
            return pb.ListDocumentsResponse(
                documents=[_convert.document_to_proto(d) for d in page.items],
                page=_convert.page_response(page.next_cursor),
            )

        return await self._guard(work)

    async def list_knowledge_bases(
        self, request: pb.ListKnowledgeBasesRequest, ctx: RequestContext[object, object]
    ) -> pb.ListKnowledgeBasesResponse:
        async def work() -> pb.ListKnowledgeBasesResponse:
            call = await self._context(ctx)
            page = await self._service.list_knowledge_bases(
                call,
                page_size=request.page.page_size,
                page_token=request.page.page_token,
            )
            return pb.ListKnowledgeBasesResponse(
                knowledge_bases=[_convert.knowledge_base_to_proto(kb) for kb in page.items],
                page=_convert.page_response(page.next_cursor),
            )

        return await self._guard(work)
