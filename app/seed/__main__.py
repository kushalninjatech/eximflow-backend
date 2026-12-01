"""`uv run python -m app.seed reference` — idempotently load the global reference data.

Connects with the owner role (POSTGRES_MIGRATE_DSN): the app role can only read these tables.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import create_engine
from app.repositories.reference import UpsertResult
from app.seed.reference import load_reference

log = get_logger("seed")


async def seed_reference(settings: Settings) -> dict[str, UpsertResult]:
    engine = create_engine(settings, migrate=True)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with factory() as session, session.begin():
            return await load_reference(session)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    parser.add_argument("dataset", choices=["reference"], help="what to load")
    parser.parse_args(argv)
    configure_logging()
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
