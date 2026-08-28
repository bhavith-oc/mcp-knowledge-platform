"""Tenant and user repositories.

These read `tenants`, `users`, `memberships` and `knowledge_base_grants`.

The first two have no row-level security policy — `users` is global by design,
since one person belongs to several organizations — so they are reached through
an unscoped connection. The two grant tables *are* policy-protected, which is
why `load_authorization` scopes itself before reading them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from psycopg import AsyncConnection
from psycopg.rows import DictRow

from knowledge_platform.adapters.postgres import _rows
from knowledge_platform.domain.errors import AlreadyExistsError
from knowledge_platform.domain.models import Tenant, User


@dataclass(frozen=True, slots=True)
class Grants:
    """Roles resolved for one user in one tenant.

    Plain strings rather than `Role`, because the database is free to hold a
    value this build does not know about — a rolling deploy where one replica
    is a version behind. The caller converts, and ignores what it cannot parse.
    """

    org_roles: frozenset[str] = frozenset()
    kb_roles: dict[str, frozenset[str]] = field(default_factory=dict)


class PostgresTenantRepository:
    """Tenants are not row-level secured, so this takes a raw connection."""

    __slots__ = ("_conn",)

    def __init__(self, conn: AsyncConnection[DictRow]) -> None:
        self._conn = conn

    async def get_by_id(self, tenant_id: str) -> Tenant | None:
        row = await (
            await self._conn.execute("SELECT * FROM tenants WHERE id = %s", (tenant_id,))
        ).fetchone()
        return _rows.to_tenant(row) if row else None

    async def list_all(self) -> list[Tenant]:
        """Every tenant, for operator commands that act across all of them.

        Not exposed through any RPC. A caller who could enumerate tenants could
        enumerate the platform's customers, which is exactly the disclosure the
        rest of the design works to prevent.
        """
        rows = await (
            await self._conn.execute("SELECT * FROM tenants ORDER BY created_at")
        ).fetchall()
        return [_rows.to_tenant(r) for r in rows]

    async def get_by_slug(self, slug: str) -> Tenant | None:
        row = await (
            await self._conn.execute("SELECT * FROM tenants WHERE slug = %s", (slug,))
        ).fetchone()
        return _rows.to_tenant(row) if row else None

    async def create(self, *, slug: str, display_name: str) -> Tenant:
        row = await (
            await self._conn.execute(
                """
                INSERT INTO tenants (slug, display_name) VALUES (%s, %s)
                ON CONFLICT (slug) DO NOTHING
                RETURNING *
                """,
                (slug, display_name),
            )
        ).fetchone()
        if row is None:
            raise AlreadyExistsError(
                f"An organization with the slug {slug!r} already exists.",
                field_violations={"slug": "must be unique"},
            )
        return _rows.to_tenant(row)


class PostgresUserRepository:
    __slots__ = ("_conn",)

    def __init__(self, conn: AsyncConnection[DictRow]) -> None:
        self._conn = conn

    async def get_by_subject(self, *, issuer: str, subject: str) -> User | None:
        row = await (
            await self._conn.execute(
                "SELECT * FROM users WHERE issuer = %s AND subject = %s",
                (issuer, subject),
            )
        ).fetchone()
        return _rows.to_user(row) if row else None

    async def upsert_from_identity(
        self, *, issuer: str, subject: str, email: str | None, display_name: str
    ) -> User:
        """Create or refresh a user from a verified token.

        Called on every login, so it must be idempotent. `ON CONFLICT DO
        UPDATE` rather than `DO NOTHING`, so the statement always returns a row
        and a changed email or display name is picked up.
        """
        row = await (
            await self._conn.execute(
                """
                INSERT INTO users (issuer, subject, email, display_name)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (issuer, subject) DO UPDATE
                    SET email = EXCLUDED.email,
                        display_name = COALESCE(
                            NULLIF(EXCLUDED.display_name, ''), users.display_name
                        ),
                        updated_at = now()
                RETURNING *
                """,
                (issuer, subject, email, display_name),
            )
        ).fetchone()
        assert row is not None
        return _rows.to_user(row)

    async def load_authorization(self, *, user_id: str, tenant_id: str) -> Grants:
        """Every role this user holds in this tenant.

        Read from the database on each request rather than carried in a token,
        because grants change more often than a token's lifetime and a grant
        embedded in a token cannot be revoked before it expires.

        `memberships` and `knowledge_base_grants` are row-level secured, so the
        reads happen inside a tenant-scoped transaction. Without the scope they
        would return nothing — which would look like "this user has no roles"
        rather than an error, so the scope is not optional.
        """
        async with self._conn.transaction():
            await self._conn.execute(f"SET LOCAL app.tenant_id = '{tenant_id}'")

            membership = await (
                await self._conn.execute(
                    "SELECT role FROM memberships WHERE tenant_id = %s AND user_id = %s",
                    (tenant_id, user_id),
                )
            ).fetchone()

            grant_rows = await (
                await self._conn.execute(
                    """
                    SELECT knowledge_base_id, role
                      FROM knowledge_base_grants
                     WHERE tenant_id = %s AND user_id = %s
                    """,
                    (tenant_id, user_id),
                )
            ).fetchall()

        kb_roles: dict[str, frozenset[str]] = {}
        for row in grant_rows:
            kb_roles[str(row["knowledge_base_id"])] = frozenset({row["role"]})

        return Grants(
            org_roles=frozenset({membership["role"]}) if membership else frozenset(),
            kb_roles=kb_roles,
        )

    async def find_membership_tenants(self, user_id: str) -> list[str]:
        """Tenants this user belongs to, most recently joined first.

        Goes through `app_user_tenants`, a SECURITY DEFINER function, because
        `memberships` is row-level secured and this runs *before* a tenant is
        known — the one query in the system that cannot be tenant-scoped, since
        its whole job is to discover the tenant.

        Reading the table directly here returns an empty result rather than an
        error, which is how this originally presented: a freshly bootstrapped
        user appeared to belong to no organization.
        """
        rows = await (
            await self._conn.execute("SELECT tenant_id FROM app_user_tenants(%s)", (user_id,))
        ).fetchall()
        return [str(r["tenant_id"]) for r in rows]

    async def grant_membership(self, *, tenant_id: str, user_id: str, role: str) -> None:
        async with self._conn.transaction():
            await self._conn.execute(f"SET LOCAL app.tenant_id = '{tenant_id}'")
            await self._conn.execute(
                """
                INSERT INTO memberships (tenant_id, user_id, role)
                VALUES (%s, %s, %s)
                ON CONFLICT (tenant_id, user_id) DO UPDATE
                    SET role = EXCLUDED.role, updated_at = now()
                """,
                (tenant_id, user_id, role),
            )
