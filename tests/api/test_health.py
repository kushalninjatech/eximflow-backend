from __future__ import annotations

import httpx
from fastapi import FastAPI

from app.api.deps import get_health_service
from app.core.constants import DependencyName
from app.services.health_service import HealthService

PREFIX = "/api/v1"


async def _ok() -> None:
    return None


async def _down() -> None:
    raise ConnectionError("refused")


async def test_healthz(client: httpx.AsyncClient) -> None:
    r = await client.get(f"{PREFIX}/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert r.headers["x-request-id"]


async def test_readyz_names_failing_dependencies(app: FastAPI, client: httpx.AsyncClient) -> None:
    app.dependency_overrides[get_health_service] = lambda: HealthService(
        {
            DependencyName.POSTGRES: _down,
            DependencyName.REDIS: _ok,
            DependencyName.VECTORS: _ok,
            DependencyName.STORAGE: _ok,
        },
        cell_id="test-1",
        timeout_s=1,
    )
    r = await client.get(f"{PREFIX}/readyz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["cell_id"] == "test-1"
    assert body["dependencies"]["postgres"] == {
        "status": "error",
        "latency_ms": body["dependencies"]["postgres"]["latency_ms"],
        "error": "ConnectionError",
    }
    assert body["dependencies"]["redis"]["status"] == "ok"


async def test_readyz_with_real_wiring_reports_unreachable_services(
    client: httpx.AsyncClient,
) -> None:
    # conftest points Postgres and Redis at a closed port; storage and vectors are fakes.
    body = (await client.get(f"{PREFIX}/readyz")).json()
    deps = body["dependencies"]
    assert deps["postgres"]["status"] == "error"
    assert deps["redis"]["status"] == "error"
    assert deps["vectors"]["status"] == "ok"
    assert deps["storage"]["status"] == "ok"


async def test_readyz_times_out_slow_dependencies(app: FastAPI, client: httpx.AsyncClient) -> None:
    import asyncio

    async def _hang() -> None:
        await asyncio.sleep(5)

    app.dependency_overrides[get_health_service] = lambda: HealthService(
        {DependencyName.VECTORS: _hang}, cell_id="test-1", timeout_s=0.05
    )
    body = (await client.get(f"{PREFIX}/readyz")).json()
    assert body["dependencies"]["vectors"]["error"] == "TimeoutError"
