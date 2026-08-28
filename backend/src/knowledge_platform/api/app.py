"""Composition root: builds the ASGI application and wires dependencies.

Construction happens here and nowhere else. Modules below this one receive
their collaborators as arguments rather than importing singletons, which is
what allows a test to substitute a fake adapter without patching imports.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from knowledge.v1.admin_service_connect import AdminServiceASGIApplication
from knowledge.v1.ingestion_service_connect import IngestionServiceASGIApplication
from knowledge.v1.knowledge_service_connect import KnowledgeServiceASGIApplication

from knowledge_platform import __version__
from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.adapters.s3 import S3ObjectStore
from knowledge_platform.api.auth import Authenticator
from knowledge_platform.api.cors import CorsMiddleware
from knowledge_platform.api.middleware import (
    ASGIApp,
    Receive,
    RequestContextMiddleware,
    Scope,
    Send,
)
from knowledge_platform.api.rpc import AdminHandler, IngestionHandler, KnowledgeHandler
from knowledge_platform.application.admin import AdminService
from knowledge_platform.application.ingestion import IngestionService
from knowledge_platform.application.knowledge import KnowledgeService
from knowledge_platform.application.retrieval import RetrievalService
from knowledge_platform.domain.health import HealthRegistry, ServingStatus
from knowledge_platform.infrastructure import migrations
from knowledge_platform.infrastructure.config import (
    Settings,
    get_settings,
    migrations_directory,
)
from knowledge_platform.infrastructure.logging import configure_logging, get_logger

_log = get_logger(__name__)

_STATUS_TO_HTTP = {
    ServingStatus.HEALTHY: 200,
    ServingStatus.DEGRADED: 200,
    ServingStatus.UNHEALTHY: 503,
}


class Application:
    """Routes by exact path prefix, then delegates.

    Connect service applications own a fixed path prefix of the form
    `/<package>.<Service>/`, so prefix routing is sufficient and avoids pulling
    in a routing framework for a handful of endpoints.
    """

    def __init__(
        self,
        settings: Settings,
        health: HealthRegistry,
        database: PostgresDatabase,
        object_store: S3ObjectStore,
        embedder: OpenAICompatibleEmbedder,
        index: QdrantVectorIndex,
    ) -> None:
        self._settings = settings
        self._health = health
        self._database = database
        self._object_store = object_store
        self._embedder = embedder
        self._index = index
        self._routes: list[tuple[str, ASGIApp]] = []

    def mount(self, prefix: str, app: ASGIApp) -> None:
        self._routes.append((prefix, app))
        _log.info("route_mounted", prefix=prefix)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return

        if scope["type"] != "http":
            raise RuntimeError(f"Unsupported ASGI scope type: {scope['type']}")

        path: str = scope["path"]

        if path == "/healthz":
            await self._respond_liveness(send)
            return
        if path == "/readyz":
            await self._respond_readiness(send)
            return

        for prefix, app in self._routes:
            if path.startswith(prefix):
                await app(scope, receive, send)
                return

        await _send_json(send, 404, {"error": "not_found", "path": path})

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        """Startup and shutdown.

        Draining on shutdown matters: the server stops accepting new connections
        but lets in-flight requests finish, so a deploy does not turn into a
        burst of client-visible failures.
        """
        while True:
            message = await receive()

            if message["type"] == "lifespan.startup":
                try:
                    await self._startup()
                except Exception as exc:
                    # Refusing to start is correct: a replica that cannot reach
                    # its database should never enter the load balancer pool.
                    _log.error("startup_failed", exc_info=exc)
                    await send(
                        {
                            "type": "lifespan.startup.failed",
                            "message": f"startup failed: {type(exc).__name__}",
                        }
                    )
                    return
                await send({"type": "lifespan.startup.complete"})

            elif message["type"] == "lifespan.shutdown":
                await self._shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return

    async def _startup(self) -> None:
        if self._settings.migrate_on_startup:
            # Convenience for local and test only; validate_runtime() refuses
            # this setting elsewhere, so a rollout cannot have several replicas
            # racing to migrate.
            migrations.apply_all(self._settings.database.dsn, migrations_directory())
            migrations.provision_app_role(
                self._settings.database.dsn,
                role=self._settings.database.app_user,
                password=self._settings.database.app_password.get_secret_value(),
            )

        await self._database.open()
        await self._object_store.open()
        await self._embedder.open()
        await self._index.open()

        # The collection is created from the dimensionality the embedding
        # server actually reports, not from configuration. It also refuses to
        # reuse a collection built with a different model, so a model change
        # fails at boot rather than producing scores that look valid and mean
        # nothing.
        model = self._embedder.describe()
        await self._index.ensure_collection(dimensions=model.dimensions, model=model.name)

        # Registered after each dependency opens, so the first readiness check
        # probes something that exists.
        self._health.register("postgres", self._database.ping, critical=True)
        self._health.register("object_storage", self._object_store.ping, critical=True)
        self._health.register("vector_index", self._index.ping, critical=True)
        # Not critical: without it a search fails but every read still works,
        # so a replica whose model server is down should degrade rather than
        # leave the pool.
        self._health.register("embeddings", self._embedder.ping, critical=False)

        _log.info(
            "startup",
            environment=self._settings.environment,
            version=self._settings.version,
        )

    async def _shutdown(self) -> None:
        # Closing the pool waits for in-flight queries, which is what lets a
        # deploy drain instead of severing connections mid-transaction.
        await self._index.close()
        await self._embedder.close()
        await self._object_store.close()
        await self._database.close()
        _log.info("shutdown")

    async def _respond_liveness(self, send: Send) -> None:
        # Deliberately dependency-free: this answers "is the event loop alive",
        # not "is Postgres reachable".
        await _send_json(
            send,
            200,
            {
                "status": "ok",
                "version": self._settings.version,
                "uptime_seconds": round(time.time() - self._health.started_at, 1),
            },
        )

    async def _respond_readiness(self, send: Send) -> None:
        status, dependencies = await self._health.check_all()
        await _send_json(
            send,
            _STATUS_TO_HTTP[status],
            {
                "status": status.value,
                "version": self._settings.version,
                "git_sha": self._settings.git_sha,
                "dependencies": [
                    {
                        "name": d.name,
                        "status": d.status.value,
                        "latency_ms": d.latency_ms,
                        "detail": d.detail,
                    }
                    for d in dependencies
                ],
            },
        )


async def _send_json(send: Send, status: int, body: dict[str, Any]) -> None:
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
                # Probe responses must never be cached by an intermediary; a
                # cached "ready" would keep traffic flowing to a dead replica.
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


def create_app(settings: Settings | None = None) -> ASGIApp:
    """Build the fully wired ASGI application.

    Phase 1 wires the database pool and registers its readiness probe. Connect
    service applications are mounted here in Phase 2 and the MCP adapter in
    Phase 11; both will receive the same application-service instances
    constructed at this point.
    """
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, fmt=settings.log_format)

    health = HealthRegistry()

    # Constructed here, connected during lifespan startup. Building the
    # application must not require a reachable database, or tests and `--help`
    # would need one.
    database = PostgresDatabase(
        settings.database.app_dsn,
        min_size=settings.database.pool_min_size,
        max_size=settings.database.pool_max_size,
    )

    object_store = S3ObjectStore(
        bucket=settings.object_storage.bucket,
        endpoint_url=settings.object_storage.endpoint_url,
        region=settings.object_storage.region,
        access_key_id=settings.object_storage.access_key_id.get_secret_value(),
        secret_access_key=settings.object_storage.secret_access_key.get_secret_value(),
        use_path_style=settings.object_storage.use_path_style,
    )

    embedder = OpenAICompatibleEmbedder(
        base_url=settings.embedding.base_url,
        model=settings.embedding.model,
        dimensions=settings.embedding.dimensions,
        api_key=(
            settings.embedding.api_key.get_secret_value() if settings.embedding.api_key else None
        ),
        timeout_seconds=settings.embedding.timeout_seconds,
        batch_size=settings.embedding.batch_size,
        max_input_tokens=settings.embedding.max_input_tokens,
        query_prefix=settings.embedding.query_prefix,
        document_prefix=settings.embedding.document_prefix,
    )

    index = QdrantVectorIndex(
        url=settings.vector_store.url,
        collection=settings.vector_store.collection,
        api_key=(
            settings.vector_store.api_key.get_secret_value()
            if settings.vector_store.api_key
            else None
        ),
        timeout_seconds=settings.vector_store.timeout_seconds,
    )

    application = Application(
        settings=settings,
        health=health,
        database=database,
        object_store=object_store,
        embedder=embedder,
        index=index,
    )

    # Application services own the business rules. Both the Connect handlers
    # below and the MCP adapter in Phase 11 receive these same instances, which
    # is what makes "MCP is an adapter, not a second implementation" structural
    # rather than aspirational.
    authenticator = Authenticator(database, settings)
    cursor_secret = settings.cursor_signing_secret.get_secret_value().encode()
    knowledge_service = KnowledgeService(database, object_store, cursor_secret=cursor_secret)
    ingestion_service = IngestionService(
        database,
        object_store,
        embedder,
        index,
        cursor_secret=cursor_secret,
        max_upload_bytes=settings.max_upload_bytes,
    )
    retrieval_service = RetrievalService(database, embedder, index)
    admin_service = AdminService(
        health,
        version=settings.version,
        git_sha=settings.git_sha,
        started_at=datetime.fromtimestamp(health.started_at, tz=UTC),
    )

    knowledge_rpc = KnowledgeServiceASGIApplication(
        KnowledgeHandler(knowledge_service, retrieval_service, authenticator),
        # Rejects an oversized request before it is buffered, so a large body
        # costs no memory.
        read_max_bytes=settings.max_upload_bytes,
    )
    admin_rpc = AdminServiceASGIApplication(
        AdminHandler(admin_service, authenticator),
        read_max_bytes=settings.max_upload_bytes,
    )
    ingestion_rpc = IngestionServiceASGIApplication(
        IngestionHandler(ingestion_service, authenticator),
        # An upload arrives inline in the request body, so this bound is what
        # stops an oversized file being buffered before validation runs.
        # Generous headroom for base64 expansion in JSON mode, which inflates
        # bytes by a third.
        read_max_bytes=settings.max_upload_bytes * 2,
    )

    # Connect derives each path from the schema: /<package>.<Service>/<Method>.
    # There is no route table -- the prefix comes from the generated code.
    application.mount(knowledge_rpc.path, knowledge_rpc)
    application.mount(admin_rpc.path, admin_rpc)
    application.mount(ingestion_rpc.path, ingestion_rpc)

    _log.info("application_created", version=__version__, environment=settings.environment)

    # Outermost first: every response, including CORS preflights and 404s, gets
    # a request id, and CORS headers are applied to whatever the router returns.
    return RequestContextMiddleware(
        CorsMiddleware(application, allowed_origins=settings.cors_allowed_origins)
    )


app = create_app()
