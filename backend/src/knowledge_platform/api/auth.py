"""Turning a credential into a `Principal`.

Phase 12 replaces the credential check with OIDC token verification. What is
built here is the part that does not change: the **shape** of authentication.

Three properties hold regardless of how the credential is verified:

1. `tenant_id` comes from the database, keyed on a verified identity. It is
   never read from a request field — no request message in `knowledge.v1` even
   has one.
2. Roles are loaded per request rather than carried in the credential, so a
   revoked grant takes effect immediately.
3. An unauthenticated request produces `UnauthenticatedError`, never a
   `Principal` with empty roles. "Nobody" and "somebody with no permissions"
   are different, and conflating them makes every authorization check ambiguous.
"""

from __future__ import annotations

from knowledge_platform.adapters.postgres import PostgresDatabase
from knowledge_platform.adapters.postgres.identity import (
    PostgresTenantRepository,
    PostgresUserRepository,
)
from knowledge_platform.domain.errors import PermissionDeniedError, UnauthenticatedError
from knowledge_platform.domain.identity import Principal, Role
from knowledge_platform.infrastructure.config import Settings
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# Development credentials look like `Bearer dev:<subject>`. The prefix is
# deliberately not a JWT shape, so a development token can never be mistaken
# for a real one by a log reader or by future verification code.
_DEV_SCHEME = "dev:"

DEV_ISSUER = "urn:knowledge-platform:dev"


class Authenticator:
    """Resolves the caller of a request.

    Holds the database rather than a repository, because principal resolution
    spans an unscoped read (users) and a scoped one (grants).
    """

    def __init__(self, database: PostgresDatabase, settings: Settings) -> None:
        self._database = database
        self._settings = settings

    async def authenticate(self, authorization: str | None) -> Principal:
        """Verify a credential and build the caller's principal.

        Raises `UnauthenticatedError` when the credential is missing or
        unusable, and `PermissionDeniedError` when the identity is valid but
        belongs to no tenant.
        """
        if not self._settings.dev_auth_enabled:
            # Phase 12 verifies an OIDC token here. Until then the platform has
            # no way to establish identity, and saying so is better than
            # inventing a default principal that quietly grants access.
            raise UnauthenticatedError(
                "Authentication is not configured on this server.",
                log_detail="dev_auth disabled and no OIDC verifier is wired yet",
            )

        subject = self._dev_subject(authorization)
        return await self._principal_for_subject(subject)

    def _dev_subject(self, authorization: str | None) -> str:
        """Extract the subject from a development credential.

        A missing header falls back to the configured default subject, so the
        web app works out of the box locally. Supplying
        `Authorization: Bearer dev:someone@example.com` switches user, which is
        what makes cross-tenant behaviour testable in a browser before OIDC
        exists.
        """
        if authorization is None or not authorization.strip():
            return self._settings.dev_auth_subject

        scheme, _, value = authorization.partition(" ")
        if scheme.lower() != "bearer" or not value.startswith(_DEV_SCHEME):
            raise UnauthenticatedError(
                "The credential is not valid.",
                log_detail=f"unrecognized authorization scheme: {scheme!r}",
            )

        subject = value.removeprefix(_DEV_SCHEME).strip()
        if not subject:
            raise UnauthenticatedError(
                "The credential is not valid.",
                log_detail="dev credential carried an empty subject",
            )
        return subject

    async def _principal_for_subject(self, subject: str) -> Principal:
        async with self._database.unscoped() as conn:
            users = PostgresUserRepository(conn)

            user = await users.get_by_subject(issuer=DEV_ISSUER, subject=subject)
            if user is None:
                # Deliberately not auto-created. A development mode that
                # conjures users on demand hides the fact that real
                # authentication has an enrolment step, and makes a typo look
                # like a permissions problem.
                raise UnauthenticatedError(
                    "No account exists for that identity.",
                    log_detail=f"unknown dev subject {subject!r}; run `make bootstrap`",
                )

            tenants = await users.find_membership_tenants(user.id)
            if not tenants:
                raise PermissionDeniedError(
                    "Your account does not belong to any organization.",
                    log_detail=f"user {user.id} has no memberships",
                )

            tenant_id = tenants[0]
            grants = await users.load_authorization(user_id=user.id, tenant_id=tenant_id)

        principal = Principal(
            subject=user.subject,
            tenant_id=tenant_id,
            org_roles=_parse_roles(grants.org_roles),
            kb_roles={kb: _parse_roles(roles) for kb, roles in grants.kb_roles.items()},
        )
        _log.debug("principal_resolved", subject=principal.subject, tenant_id=tenant_id)
        return principal

    async def resolve_tenant_slug(self, tenant_id: str) -> str | None:
        async with self._database.unscoped() as conn:
            tenant = await PostgresTenantRepository(conn).get_by_id(tenant_id)
        return tenant.slug if tenant else None


def _parse_roles(values: frozenset[str]) -> frozenset[Role]:
    """Convert stored role strings, ignoring any this build does not know.

    A rolling deploy can have one replica a version behind, reading a role a
    newer migration introduced. Ignoring it grants less than intended, which is
    the safe direction to fail; raising would take the replica offline for a
    row it simply cannot use yet.
    """
    parsed: set[Role] = set()
    for value in values:
        try:
            parsed.add(Role(value))
        except ValueError:
            _log.warning("unknown_role_ignored", role=value)
    return frozenset(parsed)
