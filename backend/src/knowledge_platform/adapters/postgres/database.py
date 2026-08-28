"""Connection pool and the tenant-scoped unit of work.

The single most important thing in this module is `tenant_scope`: it opens a
transaction *and* binds the tenant to it, so every statement inside is filtered
by row-level security. A query that forgets its `WHERE tenant_id = ...` returns
nothing instead of returning another tenant's rows.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Self

import psycopg
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from knowledge_platform.adapters.postgres.repositories import (
    PostgresAuditRepository,
    PostgresChunkRepository,
    PostgresDocumentRepository,
    PostgresIngestionJobRepository,
    PostgresKnowledgeBaseRepository,
    PostgresSourceRepository,
)
from knowledge_platform.domain.errors import DependencyUnavailableError
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# Guards the tenant identifier before it reaches SET LOCAL. `SET LOCAL` cannot
# take a bound parameter, so the value is interpolated -- which is only safe
# because nothing but a UUID can pass this check. The identifier already comes
# from a verified principal; this is the second lock on the same door.
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class PostgresUnitOfWork:
    """Repositories bound to one transaction and one tenant."""

    __slots__ = (
        "_audit",
        "_chunks",
        "_conn",
        "_documents",
        "_ingestion_jobs",
        "_knowledge_bases",
        "_sources",
        "_tenant_id",
    )

    def __init__(self, conn: AsyncConnection[DictRow], tenant_id: str) -> None:
        self._conn = conn
        self._tenant_id = tenant_id
        self._knowledge_bases = PostgresKnowledgeBaseRepository(conn, tenant_id)
        self._sources = PostgresSourceRepository(conn, tenant_id)
        self._documents = PostgresDocumentRepository(conn, tenant_id)
        self._chunks = PostgresChunkRepository(conn, tenant_id)
        self._ingestion_jobs = PostgresIngestionJobRepository(conn, tenant_id)
        self._audit = PostgresAuditRepository(conn, tenant_id)

    @property
    def tenant_id(self) -> str:
        return self._tenant_id

    @property
    def knowledge_bases(self) -> PostgresKnowledgeBaseRepository:
        return self._knowledge_bases

    @property
    def sources(self) -> PostgresSourceRepository:
        return self._sources

    @property
    def documents(self) -> PostgresDocumentRepository:
        return self._documents

    @property
    def chunks(self) -> PostgresChunkRepository:
        return self._chunks

    @property
    def ingestion_jobs(self) -> PostgresIngestionJobRepository:
        return self._ingestion_jobs

    @property
    def audit(self) -> PostgresAuditRepository:
        return self._audit


class PostgresDatabase:
    """Owns the connection pool and hands out tenant-scoped transactions."""

    def __init__(self, dsn: str, *, min_size: int = 2, max_size: int = 10) -> None:
        # Parameterized so the type checker knows every borrowed connection
        # yields dict rows, matching the row_factory passed below.
        self._pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            # Constructed without connecting, so building the application never
            # blocks on the database. The pool opens during lifespan startup.
            open=False,
            kwargs={"row_factory": dict_row, "autocommit": True},
            # A connection idle longer than this is recycled. Guards against
            # connections silently killed by a firewall or a failover.
            max_idle=300,
            # Validate a connection before handing it out, replacing it if the
            # server closed it. Without this, a database restart leaves the
            # pool full of dead connections and every request fails until the
            # background reconnect worker catches up -- measured at roughly
            # 15-20 seconds. The check costs one round trip per checkout.
            check=AsyncConnectionPool.check_connection,
        )
        self._dsn = dsn

    async def open(self) -> None:
        await self._pool.open(wait=True, timeout=10.0)
        _log.info(
            "database_pool_opened", min_size=self._pool.min_size, max_size=self._pool.max_size
        )

    async def close(self) -> None:
        await self._pool.close()
        _log.info("database_pool_closed")

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    @asynccontextmanager
    async def tenant_scope(self, tenant_id: str) -> AsyncIterator[PostgresUnitOfWork]:
        """Open a transaction scoped to one tenant.

        `SET LOCAL` is what makes this safe: the setting is reverted when the
        transaction ends, so a connection returned to the pool never carries a
        previous request's tenant. Using `SET` instead would leak the scope to
        whichever request borrowed the connection next -- a cross-tenant read
        that only appears under concurrency.
        """
        if not _UUID.match(tenant_id):
            raise ValueError(f"tenant_id must be a UUID, got {tenant_id!r}")

        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute(f"SET LOCAL app.tenant_id = '{tenant_id}'")
                yield PostgresUnitOfWork(conn, tenant_id)
        except psycopg.OperationalError as exc:
            raise DependencyUnavailableError(
                "database", log_detail=f"{type(exc).__name__}: {exc}"
            ) from exc

    @asynccontextmanager
    async def unscoped(self) -> AsyncIterator[AsyncConnection[DictRow]]:
        """A connection with no tenant bound.

        Only for tables that are not row-level secured -- `tenants` and `users`
        -- which are read during principal construction, before a tenant is
        known. Any tenant-scoped table read through this returns nothing,
        because the policies fail closed.
        """
        try:
            async with self._pool.connection() as conn:
                yield conn
        except psycopg.OperationalError as exc:
            raise DependencyUnavailableError(
                "database", log_detail=f"{type(exc).__name__}: {exc}"
            ) from exc

    async def ping(self) -> str:
        """Readiness probe.

        Reports pool saturation rather than a bare 'ok': a pool at its maximum
        with requests waiting is the shape of an incipient outage, and it is
        visible here before latency rises.
        """
        async with self._pool.connection() as conn:
            await conn.execute("SELECT 1")
        stats = self._pool.get_stats()
        used = stats.get("pool_size", 0) - stats.get("pool_available", 0)
        return f"pool {used}/{self._pool.max_size} in use"
