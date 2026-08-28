"""`knowledge.v1.IngestionService` handlers."""

from __future__ import annotations

from connectrpc.request import RequestContext
from knowledge.v1 import ingestion_service_pb2 as pb

from knowledge_platform.api.auth import Authenticator
from knowledge_platform.api.rpc import _convert
from knowledge_platform.api.rpc._base import HandlerBase, unimplemented
from knowledge_platform.application.ingestion import IngestionService, UploadInput


class IngestionHandler(HandlerBase):
    def __init__(self, service: IngestionService, authenticator: Authenticator) -> None:
        super().__init__(authenticator)
        self._service = service

    async def start_ingestion(
        self, request: pb.StartIngestionRequest, ctx: RequestContext[object, object]
    ) -> pb.StartIngestionResponse:
        async def work() -> pb.StartIngestionResponse:
            call = await self._context(ctx)

            # The `source` oneof means exactly one kind is set; `WhichOneof`
            # reports which, or None when the client set none.
            match request.WhichOneof("source"):
                case "upload":
                    result = await self._service.start_upload(
                        call,
                        knowledge_base_id=request.knowledge_base_id,
                        idempotency_key=request.idempotency_key,
                        upload=UploadInput(
                            filename=request.upload.filename,
                            media_type=request.upload.media_type,
                            content=request.upload.content,
                        ),
                        metadata=dict(request.metadata),
                    )
                case "git_repository":
                    raise unimplemented("Git repository ingestion", "Phase 9")
                case "http":
                    raise unimplemented("HTTP source ingestion", "Phase 9")
                case _:
                    from knowledge_platform.domain.errors import InvalidArgumentError

                    raise InvalidArgumentError(
                        "A source is required.",
                        field_violations={"source": "set upload, git_repository or http"},
                    )

            return pb.StartIngestionResponse(
                job=_convert.ingestion_job_to_proto(result.job),
                created=result.created,
            )

        return await self._guard(work)

    async def get_ingestion(
        self, request: pb.GetIngestionRequest, ctx: RequestContext[object, object]
    ) -> pb.GetIngestionResponse:
        async def work() -> pb.GetIngestionResponse:
            call = await self._context(ctx)
            job = await self._service.get(call, job_id=request.ingestion_job_id)
            return pb.GetIngestionResponse(job=_convert.ingestion_job_to_proto(job))

        return await self._guard(work)

    async def list_ingestions(
        self, request: pb.ListIngestionsRequest, ctx: RequestContext[object, object]
    ) -> pb.ListIngestionsResponse:
        async def work() -> pb.ListIngestionsResponse:
            call = await self._context(ctx)
            page = await self._service.list(
                call,
                knowledge_base_id=request.knowledge_base_id,
                status=_convert.ingestion_status_from_proto(request.status),
                page_size=request.page.page_size,
                page_token=request.page.page_token,
            )
            return pb.ListIngestionsResponse(
                jobs=[_convert.ingestion_job_to_proto(j) for j in page.items],
                page=_convert.page_response(page.next_cursor),
            )

        return await self._guard(work)

    async def cancel_ingestion(
        self, request: pb.CancelIngestionRequest, ctx: RequestContext[object, object]
    ) -> pb.CancelIngestionResponse:
        async def work() -> pb.CancelIngestionResponse:
            call = await self._context(ctx)
            job = await self._service.cancel(call, job_id=request.ingestion_job_id)
            return pb.CancelIngestionResponse(job=_convert.ingestion_job_to_proto(job))

        return await self._guard(work)
