"""Fixtures for tests that need a real PostgreSQL.

These never mock the database. The whole point is to catch what a mock gets
wrong: constraint violations, transaction boundaries, and -- most importantly
here -- row-level security, which has no in-memory equivalent.

Each test runs against a schema-migrated database and cleans up after itself by
truncating, which is faster than recreating the schema and keeps tests
order-independent.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator, Iterator

import httpx
import psycopg
import pytest

from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.adapters.s3 import S3ObjectStore
from knowledge_platform.api.app import create_app
from knowledge_platform.domain.errors import DependencyUnavailableError
from knowledge_platform.infrastructure import migrations
from knowledge_platform.infrastructure.bootstrap import BootstrapResult, bootstrap_development
from knowledge_platform.infrastructure.config import Settings, migrations_directory

# Tables truncated between tests. tenants cascades to everything tenant-scoped;
# users and audit_events are listed because neither cascades from tenants.
_TRUNCATE = "TRUNCATE tenants, users, audit_events RESTART IDENTITY CASCADE"


def _settings() -> Settings:
    return Settings(environment="test", log_format="console", log_level="warning")


@pytest.fixture(scope="session")
def database_available() -> bool:
    """Skip integration tests when no database is reachable.

    A developer without `make up` running should get skips, not a wall of
    connection errors that hides a real failure.
    """
    try:
        with psycopg.connect(_settings().database.dsn, connect_timeout=3):
            return True
    except psycopg.OperationalError:
        return False


@pytest.fixture(scope="session")
def migrated_database(database_available: bool) -> Iterator[Settings]:
    if not database_available:
        pytest.skip("PostgreSQL is not reachable; run `make up`")

    settings = _settings()

    # Applied once per session. The runner is idempotent, so this is a no-op
    # when the schema is already current.
    migrations.apply_all(settings.database.dsn, migrations_directory())
    migrations.provision_app_role(
        settings.database.dsn,
        role=settings.database.app_user,
        password=settings.database.app_password.get_secret_value(),
    )
    yield settings


@pytest.fixture
def clean_database(migrated_database: Settings) -> Iterator[Settings]:
    """Empty the database before and after each test.

    Before as well as after, so a test that crashed without cleaning up cannot
    make the next one fail for an unrelated reason.
    """
    with psycopg.connect(migrated_database.database.dsn, autocommit=True) as conn:
        conn.execute(_TRUNCATE)
    yield migrated_database
    with psycopg.connect(migrated_database.database.dsn, autocommit=True) as conn:
        conn.execute(_TRUNCATE)


@pytest.fixture
async def db(clean_database: Settings) -> AsyncIterator[PostgresDatabase]:
    """A connected pool using the least-privilege app role.

    Connecting as the app role is what makes these tests meaningful: the owner
    role is a superuser, and superusers bypass row-level security entirely, so
    an isolation test run as the owner would pass while proving nothing.
    """
    database = PostgresDatabase(clean_database.database.app_dsn, min_size=1, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def owner_dsn(clean_database: Settings) -> str:
    """Owner connection, for seeding rows in tables the app cannot write."""
    return clean_database.database.dsn


@pytest.fixture
def tenant_a(owner_dsn: str) -> str:
    return _create_tenant(owner_dsn, "acme", "Acme Corp")


@pytest.fixture
def tenant_b(owner_dsn: str) -> str:
    return _create_tenant(owner_dsn, "globex", "Globex Inc")


def _create_tenant(dsn: str, slug: str, display_name: str) -> str:
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "INSERT INTO tenants (slug, display_name) VALUES (%s, %s) RETURNING id",
            (slug, display_name),
        ).fetchone()
    assert row is not None
    return str(row[0])


os.environ.setdefault("KP_ENVIRONMENT", "test")


# --- RPC fixtures -----------------------------------------------------------
#
# These drive the real ASGI application in-process. No socket is opened: httpx's
# ASGITransport speaks to the app directly, so the tests exercise the actual
# middleware stack, the actual Connect codecs and the actual handlers, without
# a server to start and wait for.


@pytest.fixture
def rpc_settings(clean_database: Settings) -> Settings:
    settings = Settings(
        environment="local",
        log_format="console",
        log_level="warning",
        dev_auth_enabled=True,
    )
    # A separate collection from the development one. Tests truncate PostgreSQL
    # between cases; sharing a collection would leave points behind whose chunk
    # rows no longer exist, and a test would then measure the policy filter
    # dropping another test's leftovers.
    settings.vector_store.collection = "knowledge_chunks_test"
    return settings


@pytest.fixture
async def seeded(rpc_settings: Settings) -> BootstrapResult:
    """A tenant, an admin user and a knowledge base."""
    return await bootstrap_development(rpc_settings)


@pytest.fixture
async def clean_vector_index(
    rpc_settings: Settings, vector_index_available: bool
) -> AsyncIterator[None]:
    """Drop the test collection before each test.

    Dropped rather than emptied: the collection is recreated at application
    startup from the dimensionality the embedding server reports, so dropping
    it also exercises that path on every test.
    """
    if not vector_index_available:
        pytest.skip("Qdrant is not reachable; run `make up`")

    index = QdrantVectorIndex(
        url=rpc_settings.vector_store.url, collection=rpc_settings.vector_store.collection
    )
    await index.open()
    # An absent collection is the normal case on the first test of a run.
    with contextlib.suppress(DependencyUnavailableError):
        await index.drop_collection()
    await index.close()
    yield


@pytest.fixture
async def rpc_client(
    rpc_settings: Settings,
    object_store_available: bool,
    embedder_available: bool,
    clean_vector_index: None,
) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client bound to the real application, lifespan included.

    Running the lifespan matters: it is what opens the connection pool and
    registers the readiness probe, so a test that skipped it would exercise a
    half-built application.
    """
    if not object_store_available:
        pytest.skip("object storage is not reachable; run `make up`")
    if not embedder_available:
        pytest.skip("the embedding server is not reachable; run `make up`")

    app = create_app(rpc_settings)

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


class LifespanManager:
    """Drives the ASGI lifespan protocol around a block of tests."""

    def __init__(self, app: object) -> None:
        self._app = app
        self._task: asyncio.Task[None] | None = None
        self._receive: asyncio.Queue[dict[str, str]] = asyncio.Queue()
        self._send: asyncio.Queue[dict[str, str]] = asyncio.Queue()

    async def __aenter__(self) -> None:
        async def run() -> None:
            await self._app(  # type: ignore[operator]
                {"type": "lifespan"}, self._receive.get, self._send.put
            )

        self._task = asyncio.create_task(run())
        await self._receive.put({"type": "lifespan.startup"})
        message = await self._send.get()
        if message["type"] != "lifespan.startup.complete":
            raise RuntimeError(f"startup failed: {message}")

    async def __aexit__(self, *exc: object) -> None:
        await self._receive.put({"type": "lifespan.shutdown"})
        await self._send.get()
        if self._task is not None:
            await self._task


@pytest.fixture
async def object_store(rpc_settings: Settings) -> AsyncIterator[S3ObjectStore]:
    """A connected object store, emptied around each test.

    Emptied rather than mocked: deduplication, key derivation and content
    retrieval are all properties of the real store, and a fake would agree with
    whatever the code does.
    """
    store = S3ObjectStore(
        bucket=rpc_settings.object_storage.bucket,
        endpoint_url=rpc_settings.object_storage.endpoint_url,
        region=rpc_settings.object_storage.region,
        access_key_id=rpc_settings.object_storage.access_key_id.get_secret_value(),
        secret_access_key=rpc_settings.object_storage.secret_access_key.get_secret_value(),
        use_path_style=rpc_settings.object_storage.use_path_style,
    )
    await store.open()
    try:
        yield store
    finally:
        await store.close()


@pytest.fixture(scope="session")
def object_store_available() -> bool:
    """Skip object-storage tests when MinIO is not running."""
    import socket
    from urllib.parse import urlparse

    endpoint = _settings().object_storage.endpoint_url
    if endpoint is None:
        return False
    parsed = urlparse(endpoint)
    try:
        with socket.create_connection((parsed.hostname or "", parsed.port or 80), timeout=2):
            return True
    except OSError:
        return False


def _reachable(url: str | None, default_port: int) -> bool:
    import socket
    from urllib.parse import urlparse

    if not url:
        return False
    parsed = urlparse(url)
    try:
        with socket.create_connection((parsed.hostname or "", parsed.port or default_port), 2):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def vector_index_available() -> bool:
    """Skip retrieval tests when Qdrant is not running."""
    return _reachable(_settings().vector_store.url, 6333)


@pytest.fixture(scope="session")
def embedder_available() -> bool:
    """Skip retrieval tests when the embedding server is not running.

    A TCP check rather than an embed call: the model server takes minutes to
    download weights on a first run, and a health check that embeds would make
    collection time depend on that.
    """
    return _reachable(_settings().embedding.base_url, 8080)
