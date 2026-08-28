"""Operator entrypoint: `python -m knowledge_platform <command>`.

Migrations are a separate command rather than an automatic startup step in
deployed environments, so a rollout cannot have several replicas racing to
migrate.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from knowledge_platform.adapters.embeddings import OpenAICompatibleEmbedder
from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.postgres.identity import PostgresTenantRepository
from knowledge_platform.adapters.qdrant import QdrantVectorIndex
from knowledge_platform.infrastructure import migrations
from knowledge_platform.infrastructure.bootstrap import bootstrap_development
from knowledge_platform.infrastructure.config import get_settings, migrations_directory
from knowledge_platform.infrastructure.logging import configure_logging


def _migrate() -> int:
    settings = get_settings()
    applied = migrations.apply_all(settings.database.dsn, migrations_directory())

    # Idempotent, and run after every migration so a newly created role always
    # ends up with the configured password.
    migrations.provision_app_role(
        settings.database.dsn,
        role=settings.database.app_user,
        password=settings.database.app_password.get_secret_value(),
    )

    for migration in applied:
        print(f"applied {migration.version:04d}_{migration.name}")
    if not applied:
        print("already up to date")
    return 0


def _status() -> int:
    settings = get_settings()
    version = migrations.current_version(settings.database.dsn)
    available = migrations.discover(migrations_directory())

    print(f"applied version: {version if version is not None else 'none'}")
    print(f"latest on disk : {available[-1].version if available else 'none'}")

    pending = [m for m in available if version is None or m.version > version]
    for migration in pending:
        print(f"pending: {migration.version:04d}_{migration.name}")
    return 1 if pending else 0


def _bootstrap() -> int:
    settings = get_settings()
    result = asyncio.run(bootstrap_development(settings))

    print(f"organization   {result.tenant_slug}  ({result.tenant_id})")
    print(f"user           {result.subject}  ({result.user_id})")
    print(f"knowledge base {result.knowledge_base_slug}  ({result.knowledge_base_id})")
    print()
    print("Call the API as this user with:")
    print(f'  -H "Authorization: Bearer dev:{result.subject}"')
    return 0


async def _run_reindex(tenant: str | None, knowledge_base: str | None, drop: bool) -> int:
    from knowledge_platform.application.reindex import reindex_knowledge_base

    settings = get_settings()
    database = PostgresDatabase(settings.database.app_dsn, min_size=1, max_size=4)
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
    )

    await database.open()
    await embedder.open()
    await index.open()
    try:
        if drop:
            # The only destructive path, and it is opt-in. Everything needed to
            # rebuild is in PostgreSQL, so this is recoverable -- but it leaves
            # the corpus unsearchable until the rebuild finishes.
            await index.drop_collection()
            print(f"dropped collection {settings.vector_store.collection}")

            # Recreated immediately, before any rebuilding. `ensure_collection`
            # also runs per knowledge base below, but that never happens when
            # there is nothing to rebuild -- and leaving the collection absent
            # takes the readiness probe down until the next restart, for a
            # command whose whole purpose is to be safe to run.
            model = embedder.describe()
            await index.ensure_collection(dimensions=model.dimensions, model=model.name)

        targets = await _reindex_targets(database, tenant, knowledge_base)
        if not targets:
            print("nothing to reindex")
            return 0

        total = 0
        for tenant_id, kb_id, slug in targets:
            report = await reindex_knowledge_base(
                database,
                embedder,
                index,
                tenant_id=tenant_id,
                knowledge_base_id=kb_id,
            )
            total += report.vectors
            print(
                f"{slug:<24} {report.chunks:>6} chunks  {report.vectors:>6} vectors  "
                f"{report.duration_seconds:>6.2f}s"
            )
        print(f"{'total':<24} {total:>6} vectors")
        return 0
    finally:
        await index.close()
        await embedder.close()
        await database.close()


async def _reindex_targets(
    database: PostgresDatabase, tenant: str | None, knowledge_base: str | None
) -> list[tuple[str, str, str]]:
    """Resolve which knowledge bases to rebuild.

    Reads the tenant list on an unscoped connection, which is safe because
    `tenants` is deliberately not row-level secured -- resolving a principal
    needs it before a tenant is known. Every knowledge base read below is
    inside a tenant scope, so the policies still apply to the rest.
    """
    tenant_ids: list[str]
    if tenant:
        tenant_ids = [tenant]
    else:
        async with database.unscoped() as conn:
            tenant_ids = [t.id for t in await PostgresTenantRepository(conn).list_all()]

    targets: list[tuple[str, str, str]] = []
    for tenant_id in tenant_ids:
        async with database.tenant_scope(tenant_id) as uow:
            bases, _ = await uow.knowledge_bases.list(limit=100, cursor=None)
        for base in bases:
            if knowledge_base in (None, base.id, base.slug):
                targets.append((tenant_id, base.id, base.slug))
    return targets


def _serve() -> int:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "knowledge_platform.api.app:app",
        host=settings.host,
        port=settings.port,
        reload=settings.environment == "local",
        log_config=None,  # structlog owns log output; uvicorn must not reconfigure it
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="knowledge_platform")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("migrate", help="apply pending migrations, then provision the app role")
    sub.add_parser("migrate-status", help="show applied and pending migrations")
    sub.add_parser("bootstrap", help="seed a development tenant, user and knowledge base")
    sub.add_parser("serve", help="run the HTTP server")

    reindex = sub.add_parser(
        "reindex", help="rebuild the vector index from PostgreSQL, the canonical store"
    )
    reindex.add_argument("--tenant", help="tenant id; default every tenant")
    reindex.add_argument("--knowledge-base", help="knowledge base id or slug; default all")
    reindex.add_argument(
        "--drop",
        action="store_true",
        help="delete the collection first, removing points for chunks that no longer exist",
    )

    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(level=settings.log_level, fmt=settings.log_format)

    match args.command:
        case "migrate":
            return _migrate()
        case "migrate-status":
            return _status()
        case "bootstrap":
            return _bootstrap()
        case "reindex":
            return asyncio.run(_run_reindex(args.tenant, args.knowledge_base, args.drop))
        case "serve" | None:
            return _serve()
        case _:  # pragma: no cover - argparse rejects unknown commands first
            parser.print_help()
            return 2


if __name__ == "__main__":
    sys.exit(main())
