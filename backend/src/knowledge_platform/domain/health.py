"""Dependency health.

Lives in the domain, not in `api`: "is this dependency usable" is a fact about
the system, and both the HTTP readiness endpoint and `AdminService.GetSystemHealth`
report it. Only the rendering is a transport concern.

Liveness and readiness answer different questions and must not be merged:

- Liveness: is this process still functioning? A failing liveness probe means
  "restart me". It must never depend on an external system, otherwise a brief
  database outage triggers a restart storm that makes recovery slower.
- Readiness: can this process serve traffic right now? A failing readiness
  probe means "stop routing to me, but leave me alone". This one does check
  dependencies.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum


class ServingStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass(frozen=True, slots=True)
class DependencyHealth:
    name: str
    status: ServingStatus
    latency_ms: int
    detail: str = ""


# A probe returns a short detail string on success and raises on failure.
Probe = Callable[[], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class RegisteredProbe:
    name: str
    probe: Probe

    # A non-critical dependency degrades the service instead of failing it.
    # Reranking, for example, can be skipped while retrieval still works.
    critical: bool = True

    timeout_seconds: float = 2.0


class HealthRegistry:
    """Collects dependency probes and evaluates them concurrently.

    Probes run in parallel and each has its own timeout, so total readiness
    latency is bounded by the slowest single probe rather than their sum.
    """

    def __init__(self) -> None:
        self._probes: list[RegisteredProbe] = []
        self._started_at = time.time()

    @property
    def started_at(self) -> float:
        return self._started_at

    def register(
        self,
        name: str,
        probe: Probe,
        *,
        critical: bool = True,
        timeout_seconds: float = 2.0,
    ) -> None:
        self._probes.append(
            RegisteredProbe(
                name=name, probe=probe, critical=critical, timeout_seconds=timeout_seconds
            )
        )

    async def check_all(self) -> tuple[ServingStatus, list[DependencyHealth]]:
        if not self._probes:
            return ServingStatus.HEALTHY, []

        results = await asyncio.gather(
            *(self._run(p) for p in self._probes), return_exceptions=False
        )

        overall = ServingStatus.HEALTHY
        for registered, health in zip(self._probes, results, strict=True):
            if health.status is ServingStatus.HEALTHY:
                continue
            if registered.critical:
                overall = ServingStatus.UNHEALTHY
            elif overall is ServingStatus.HEALTHY:
                overall = ServingStatus.DEGRADED
        return overall, list(results)

    async def _run(self, registered: RegisteredProbe) -> DependencyHealth:
        started = time.perf_counter()
        try:
            async with asyncio.timeout(registered.timeout_seconds):
                detail = await registered.probe()
            status, message = ServingStatus.HEALTHY, detail
        except TimeoutError:
            status = ServingStatus.UNHEALTHY
            message = f"probe exceeded {registered.timeout_seconds}s"
        except Exception as exc:  # a probe failure is a status, not a crash
            status = ServingStatus.UNHEALTHY
            # Only the exception type is reported. Its message may embed a DSN
            # or a hostname, which a probe endpoint must not disclose.
            message = type(exc).__name__

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return DependencyHealth(
            name=registered.name, status=status, latency_ms=elapsed_ms, detail=message
        )
