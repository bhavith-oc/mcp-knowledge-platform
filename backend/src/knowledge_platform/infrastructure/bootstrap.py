"""Seed a local development environment.

Creates an organization, a user, a membership and an empty knowledge base, so
the web app has something to show and a credential to present before OIDC
exists.

Idempotent: every write is an upsert, so running it twice changes nothing. That
matters because it is easier to re-run than to remember whether it was run.
"""

from __future__ import annotations

from dataclasses import dataclass

from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.postgres.identity import (
    PostgresTenantRepository,
    PostgresUserRepository,
)
from knowledge_platform.api.auth import DEV_ISSUER
from knowledge_platform.domain.errors import AlreadyExistsError
from knowledge_platform.domain.identity import Role
from knowledge_platform.infrastructure.config import Settings
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    tenant_id: str
    tenant_slug: str
    user_id: str
    subject: str
    knowledge_base_id: str
    knowledge_base_slug: str


async def bootstrap_development(settings: Settings) -> BootstrapResult:
    """Create the development tenant, user and knowledge base."""
    if settings.environment not in ("local", "test"):
        # Seeded credentials in a deployed environment are an authentication
        # bypass with extra steps.
        raise RuntimeError(f"bootstrap is refused in the {settings.environment!r} environment")

    database = PostgresDatabase(settings.database.app_dsn, min_size=1, max_size=2)
    await database.open()
    try:
        async with database.unscoped() as conn:
            tenants = PostgresTenantRepository(conn)
            users = PostgresUserRepository(conn)

            tenant = await tenants.get_by_slug(settings.bootstrap_tenant_slug)
            if tenant is None:
                tenant = await tenants.create(
                    slug=settings.bootstrap_tenant_slug,
                    display_name=settings.bootstrap_tenant_name,
                )

            user = await users.upsert_from_identity(
                issuer=DEV_ISSUER,
                subject=settings.dev_auth_subject,
                email=settings.dev_auth_subject,
                display_name="Development User",
            )

            # Admin, so a local developer can exercise every surface without
            # first building a role-granting UI.
            await users.grant_membership(
                tenant_id=tenant.id, user_id=user.id, role=Role.ADMIN.value
            )

        # The knowledge base is tenant-scoped, so it needs a scoped transaction
        # rather than the unscoped connection above.
        async with database.tenant_scope(tenant.id) as uow:
            existing = await uow.knowledge_bases.get_by_slug(settings.bootstrap_knowledge_base_slug)
            if existing is None:
                try:
                    existing = await uow.knowledge_bases.create(
                        slug=settings.bootstrap_knowledge_base_slug,
                        display_name="Engineering Handbook",
                        description="Seeded by `make bootstrap`.",
                    )
                except AlreadyExistsError:
                    # Two bootstraps racing. The constraint decided; re-read.
                    existing = await uow.knowledge_bases.get_by_slug(
                        settings.bootstrap_knowledge_base_slug
                    )
                    assert existing is not None

        result = BootstrapResult(
            tenant_id=tenant.id,
            tenant_slug=tenant.slug,
            user_id=user.id,
            subject=user.subject,
            knowledge_base_id=existing.id,
            knowledge_base_slug=existing.slug,
        )
        _log.info("bootstrap_complete", tenant=result.tenant_slug, subject=result.subject)
        return result
    finally:
        await database.close()
