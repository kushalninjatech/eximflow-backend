"""Walk through the prototype's screens on the demo workspace, printing a transcript (ADR 0064).

    uv run python scripts/demo_walkthrough.py                 # in-process: seeds (idempotent),
                                                              # AI steps on the scripted fake model
    uv run python scripts/demo_walkthrough.py --base-url http://localhost:8000
                                                              # against a running dev server
                                                              # (AUTH_PROVIDER=fake); AI steps skipped

Development only: the demo users sign in with fake tokens (`fake:<org>:demo_<role>`).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.db.session import create_engine
from app.seed.__main__ import seed_reference
from app.seed.demo import DemoClient, DemoWorld, seed_demo
from app.seed.demo_data import DEMO_ORG
from app.seed.walkthrough import Transcript, Walkthrough


async def in_process() -> Transcript:
    settings = get_settings()
    await seed_reference(settings)
    engine = create_engine(settings)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        world = DemoWorld(sessions)
        await seed_demo(sessions, world=world)
        client = world.client(DEMO_ORG)
        try:
            return await Walkthrough(client, world.ai).run()
        finally:
            await client.http.aclose()
    finally:
        await engine.dispose()


async def remote(base_url: str, org: str) -> Transcript:
    async with httpx.AsyncClient(base_url=base_url, timeout=60) as http:
        return await Walkthrough(DemoClient(http, org), None).run()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", help="a running server; default: in-process")
    parser.add_argument("--org", default=DEMO_ORG, help="the demo workspace's org id")
    args = parser.parse_args(argv)
    if args.base_url:
        transcript = asyncio.run(remote(args.base_url, args.org))
    else:
        transcript = asyncio.run(in_process())
    return 0 if transcript.lines else 1


if __name__ == "__main__":
    sys.exit(main())
