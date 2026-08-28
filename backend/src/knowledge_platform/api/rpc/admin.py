"""`knowledge.v1.AdminService` handlers."""

from __future__ import annotations

from connectrpc.request import RequestContext
from knowledge.v1 import admin_service_pb2 as pb

from knowledge_platform.api.auth import Authenticator
from knowledge_platform.api.rpc import _convert
from knowledge_platform.api.rpc._base import HandlerBase, unimplemented
from knowledge_platform.application.admin import AdminService


class AdminHandler(HandlerBase):
    def __init__(self, service: AdminService, authenticator: Authenticator) -> None:
        super().__init__(authenticator)
        self._service = service

    async def get_system_health(
        self, request: pb.GetSystemHealthRequest, ctx: RequestContext[object, object]
    ) -> pb.GetSystemHealthResponse:
        async def work() -> pb.GetSystemHealthResponse:
            call = await self._context(ctx)
            health = await self._service.get_system_health(call)
            return pb.GetSystemHealthResponse(
                status=_convert.serving_status_to_proto(health.status),
                dependencies=[_convert.dependency_to_proto(d) for d in health.dependencies],
                version=health.version,
                git_sha=health.git_sha,
                started_at=_convert.to_timestamp(health.started_at),
            )

        return await self._guard(work)

    async def get_retrieval_stats(
        self, request: pb.GetRetrievalStatsRequest, ctx: RequestContext[object, object]
    ) -> pb.GetRetrievalStatsResponse:
        raise unimplemented("GetRetrievalStats", "Phase 13, with retrieval telemetry")
