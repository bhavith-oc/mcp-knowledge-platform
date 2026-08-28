"""Operator-facing use cases."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from knowledge_platform.application.authorization import require_org_role
from knowledge_platform.application.context import CallContext
from knowledge_platform.domain.health import DependencyHealth, HealthRegistry, ServingStatus
from knowledge_platform.domain.identity import Role


@dataclass(frozen=True, slots=True)
class SystemHealth:
    status: ServingStatus
    version: str
    git_sha: str
    started_at: datetime
    dependencies: tuple[DependencyHealth, ...] = field(default_factory=tuple)


class AdminService:
    """Application service backing `knowledge.v1.AdminService`."""

    def __init__(
        self,
        health: HealthRegistry,
        *,
        version: str,
        git_sha: str,
        started_at: datetime,
    ) -> None:
        self._health = health
        self._version = version
        self._git_sha = git_sha
        self._started_at = started_at

    async def get_system_health(self, ctx: CallContext) -> SystemHealth:
        """Dependency health, for an administrator.

        Requires the administrator role, unlike the unauthenticated `/readyz`
        probe. The probe answers a load balancer's yes-or-no question; this
        names every dependency and its latency, which is operational detail a
        tenant member has no reason to see.
        """
        require_org_role(ctx.principal, Role.ADMIN)

        status, dependencies = await self._health.check_all()
        return SystemHealth(
            status=status,
            version=self._version,
            git_sha=self._git_sha,
            started_at=self._started_at,
            dependencies=tuple(dependencies),
        )
