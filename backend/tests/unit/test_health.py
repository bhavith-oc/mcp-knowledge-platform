from __future__ import annotations

import asyncio

from knowledge_platform.domain.health import HealthRegistry, ServingStatus


async def test_empty_registry_is_healthy() -> None:
    status, deps = await HealthRegistry().check_all()
    assert status is ServingStatus.HEALTHY
    assert deps == []


async def test_failing_critical_probe_makes_service_unhealthy() -> None:
    registry = HealthRegistry()

    async def ok() -> str:
        return "connected"

    async def broken() -> str:
        raise ConnectionRefusedError("postgres://user:secret@db:5432 refused")

    registry.register("qdrant", ok)
    registry.register("postgres", broken)

    status, deps = await registry.check_all()
    assert status is ServingStatus.UNHEALTHY

    failed = next(d for d in deps if d.name == "postgres")
    # Only the exception type is surfaced; the DSN in the message must not leak.
    assert failed.detail == "ConnectionRefusedError"
    assert "secret" not in failed.detail


async def test_failing_optional_probe_only_degrades() -> None:
    registry = HealthRegistry()

    async def broken() -> str:
        raise RuntimeError("model not loaded")

    registry.register("reranker", broken, critical=False)

    status, _ = await registry.check_all()
    assert status is ServingStatus.DEGRADED


async def test_slow_probe_is_bounded_by_its_timeout() -> None:
    registry = HealthRegistry()

    async def slow() -> str:
        await asyncio.sleep(5)
        return "never"

    registry.register("slow", slow, timeout_seconds=0.05)

    status, deps = await registry.check_all()
    assert status is ServingStatus.UNHEALTHY
    assert "exceeded" in deps[0].detail


async def test_probes_run_concurrently_not_sequentially() -> None:
    registry = HealthRegistry()

    async def slow() -> str:
        await asyncio.sleep(0.1)
        return "ok"

    for i in range(5):
        registry.register(f"dep{i}", slow, timeout_seconds=1.0)

    started = asyncio.get_running_loop().time()
    await registry.check_all()
    elapsed = asyncio.get_running_loop().time() - started

    # Sequential execution would take ~0.5s.
    assert elapsed < 0.3
