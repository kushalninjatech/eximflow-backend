"""Real dependencies in containers. Skipped without Docker unless EXIMFLOW_REQUIRE_DOCKER=1 (CI)."""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

# The Ryuk reaper container fails to start on Docker Desktop for macOS (it can't mount the per-user
# socket). Every container here is stopped by its context manager, so the reaper isn't needed.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.core.container import DockerContainer
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from app.core.config import Settings
from app.core.constants import AppEnv
from app.db.session import create_engine

ROOT = Path(__file__).resolve().parents[2]
PG_IMAGE = "postgres:16.16-alpine"
REDIS_IMAGE = "redis:7.4.12-alpine"
QDRANT_IMAGE = "qdrant/qdrant:v1.20.2"
RUSTFS_IMAGE = "rustfs/rustfs:1.0.7"


def _docker_available() -> bool:
    try:
        import docker

        docker.from_env(timeout=5).ping()
    except Exception:  # noqa: BLE001 - any failure means "no Docker"
        return False
    return True


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    here = Path(__file__).parent
    integration = [i for i in items if Path(str(i.fspath)).is_relative_to(here)]
    for item in integration:
        item.add_marker(pytest.mark.integration)
    if integration and not _docker_available():
        if os.environ.get("EXIMFLOW_REQUIRE_DOCKER") == "1":
            raise pytest.UsageError(
                "Docker is required (EXIMFLOW_REQUIRE_DOCKER=1) but unreachable"
            )
        skip = pytest.mark.skip(reason="Docker daemon unreachable")
        for item in integration:
            item.add_marker(skip)


def _wait_http(url: str, timeout_s: float = 60) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            httpx.get(url, timeout=2)
        except httpx.HTTPError:
            time.sleep(0.5)
            continue
        return
    raise TimeoutError(f"{url} did not answer within {timeout_s}s")


def _dsn(container_url: str, user: str, password: str) -> SecretStr:
    # testcontainers returns a psycopg-style superuser URL; rebuild it per role for asyncpg.
    host_port_db = container_url.split("@", 1)[1]
    return SecretStr(f"postgresql+asyncpg://{user}:{password}@{host_port_db}")


def _apply_roles(pg: PostgresContainer) -> None:
    sql = (ROOT / "infra/postgres/init.sql").read_text()
    # psql meta-commands (\connect) don't apply: we're already in the eximflow database.
    statements = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith(("\\", "--"))
    )
    cmd = ["psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "eximflow", "-c", statements]
    exit_code, output = pg.exec(cmd)
    if exit_code != 0:
        raise RuntimeError(output.decode())


@pytest.fixture(scope="session")
def stack_settings() -> Iterator[Settings]:
    with (
        PostgresContainer(
            PG_IMAGE, username="postgres", password="postgres", dbname="eximflow"
        ) as pg,
        RedisContainer(REDIS_IMAGE) as redis,
        DockerContainer(QDRANT_IMAGE).with_exposed_ports(6333) as qdrant,
        DockerContainer(RUSTFS_IMAGE).with_exposed_ports(9000) as rustfs,
    ):
        _apply_roles(pg)
        pg_url = pg.get_connection_url()
        qdrant_url = f"http://{qdrant.get_container_host_ip()}:{qdrant.get_exposed_port(6333)}"
        s3_url = f"http://{rustfs.get_container_host_ip()}:{rustfs.get_exposed_port(9000)}"
        redis_url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"
        _wait_http(f"{qdrant_url}/readyz")
        _wait_http(s3_url)

        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env=AppEnv.TEST,
            cell_id="it-1",
            postgres_dsn=_dsn(pg_url, "eximflow_app", "eximflow_app"),
            postgres_migrate_dsn=_dsn(pg_url, "eximflow_owner", "eximflow_owner"),
            db_pool_size=1,
            db_max_overflow=0,
            redis_url=SecretStr(redis_url),
            celery_broker_url=SecretStr(redis_url),
            vector_provider="qdrant",
            qdrant_url=qdrant_url,
            storage_provider="s3",
            s3_endpoint_url=s3_url,
            s3_bucket="eximflow-it",
        )

        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.attributes["dsn"] = settings.postgres_migrate_dsn
        command.upgrade(cfg, "head")
        yield settings


@pytest.fixture(scope="session")
async def app_engine(stack_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(stack_settings)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def owner_engine(stack_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(stack_settings, migrate=True)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
def app_sessions(app_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(app_engine, expire_on_commit=False, autoflush=False)
