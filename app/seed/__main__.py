"""`uv run python -m app.seed reference` — idempotently load the global reference data.
`uv run python -m app.seed demo` — the synthetic Meridian Exports demo workspace (and the smaller EU
importer), idempotently (ADR 0064). Development and test only.

Reference data connects with the owner role (POSTGRES_MIGRATE_DSN): the app role can only read
those tables. The demo runs as the app role, through the API, like any request.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import create_engine
from app.repositories.reference import UpsertResult
from app.seed.reference import load_reference

if TYPE_CHECKING:
    from app.seed.demo import DemoReport

log = get_logger("seed")


async def seed_reference(settings: Settings) -> dict[str, UpsertResult]:
    engine = create_engine(settings, migrate=True)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with factory() as session, session.begin():
            return await load_reference(session)
    finally:
        await engine.dispose()


async def seed_demo_workspaces(settings: Settings) -> list[DemoReport]:
    from app.seed.demo import seed_demo

    await seed_reference(settings)  # shipments check their ports against reference data
    if settings.allows_fakes:
        # The demo stores files; locally the bucket only exists once the app has started
        # (lifespan). Cells provision it with infra, as in `app.main.lifespan`.
        from app.clients.storage.factory import get_storage

        await get_storage().ensure_bucket()
    engine = create_engine(settings)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        return await seed_demo(factory)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    parser.add_argument("dataset", choices=["reference", "demo"], help="what to load")
    args = parser.parse_args(argv)
    configure_logging()
    if args.dataset == "demo":
        for demo in asyncio.run(seed_demo_workspaces(get_settings())):
            log.info(
                "demo_workspace",
                slug=demo.slug,
                tenant_id=str(demo.tenant_id),
                already_seeded=demo.already_seeded,
                **demo.counts,
            )
        return 0
    report = asyncio.run(seed_reference(get_settings()))
    for table, result in report.items():
        log.info(
            "reference_table_loaded",
            table=table,
            inserted=result.inserted,
            updated=result.updated,
            unchanged=result.unchanged,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
