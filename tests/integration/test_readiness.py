"""`/readyz` through the real adapters (Postgres, Redis, Qdrant, S3) against containers."""

from __future__ import annotations

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.deps import get_health_service
from app.clients.storage.s3 import S3Storage
from app.clients.vectors.qdrant import QdrantStore
from app.core.config import Settings
from app.core.constants import DependencyName
from app.services.health_service import HealthService


async def test_readyz_reports_every_dependency_ok(
    app: FastAPI, client: httpx.AsyncClient, stack_settings: Settings, app_engine: AsyncEngine
) -> None:
    redis = Redis.from_url(stack_settings.redis_url.get_secret_value())
    storage = S3Storage(stack_settings)
    vectors = QdrantStore(stack_settings)
    await storage.ensure_bucket()

    async def ping_postgres() -> None:
        async with app_engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def ping_redis() -> None:
        await redis.ping()

    app.dependency_overrides[get_health_service] = lambda: HealthService(
        {
            DependencyName.POSTGRES: ping_postgres,
            DependencyName.REDIS: ping_redis,
            DependencyName.VECTORS: vectors.ping,
            DependencyName.STORAGE: storage.ping,
        },
        cell_id=stack_settings.cell_id,
        timeout_s=5,
    )
    try:
        r = await client.get("/api/v1/readyz")
    finally:
        await redis.aclose()
        await vectors.close()
    body = r.json()
    assert r.status_code == 200, body
    assert all(d["status"] == "ok" for d in body["dependencies"].values())
