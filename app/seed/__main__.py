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


async def seed_demo_workspaces(
    settings: Settings, only: set[str] | None = None
) -> list[DemoReport]:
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
        return await seed_demo(factory, only=only)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    parser.add_argument("dataset", choices=["reference", "demo"], help="what to load")
    parser.add_argument(
        "--only",
        metavar="KEYS",
        help="demo only: comma-separated seed modules to run (the core workspaces still seed first)",
    )
    args = parser.parse_args(argv)
    only = {k.strip() for k in args.only.split(",") if k.strip()} if args.only is not None else None
    if only is not None and not only:
        parser.error("--only needs at least one module key")
    if only is not None and args.dataset != "demo":
        parser.error("--only applies to the demo dataset")
    if only:
        from app.seed.modules.runner import UnknownModuleError, check_only

        try:
            check_only(only)
        except UnknownModuleError as exc:
            parser.error(str(exc))  # exits with code 2
    configure_logging()
    if args.dataset == "demo":
        # Without --only the call is unchanged (the settings-only signature).
        seeded = (
            seed_demo_workspaces(get_settings(), only)
            if only
            else seed_demo_workspaces(get_settings())
        )
        for demo in asyncio.run(seeded):
            log.info(
                "demo_workspace",
                slug=demo.slug,
                tenant_id=str(demo.tenant_id),
                already_seeded=demo.already_seeded,
                **demo.counts,
            )
            for module, created in demo.modules.items():
                log.info(
                    "demo_module",
                    slug=demo.slug,
                    module=module,
                    created=created if created >= 0 else "skipped (already seeded)",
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
