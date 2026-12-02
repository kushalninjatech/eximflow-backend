"""No N+1 on the C4 registers (CUS-01, LC-01, BNK-01): the statements a list runs don't grow with
its rows."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    bank,
    create_lc,
    create_submission,
    declaration,
    event,
    make_shipment,
    move,
    ok,
    today,
)
from tests.integration.test_query_counts import counting

pytestmark = pytest.mark.asyncio

Seeder = Callable[[httpx.AsyncClient, Workspace, int], Awaitable[None]]


async def _declarations(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    sid = (await make_shipment(client, ws))["id"]
    for _ in range(n):
        d = await declaration(client, ws, sid)
        await ok(await event(client, ws, d["id"], "leo"), 201)


async def _lcs(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    sid = (await make_shipment(client, ws))["id"]
    bank_id = await bank(client, ws)
    for _ in range(n):
        lc = await create_lc(client, ws)
        await ok(
            await client.post(
                f"{API}/letters-of-credit/{lc['id']}/links",
                json={"subject_type": "shipment", "subject_id": sid},
                headers=ws.headers(),
            ),
            201,
        )
        await create_submission(client, ws, bank_id, [sid], route="lc", lc_id=lc["id"])


async def _submissions(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    sid = (await make_shipment(client, ws))["id"]
    bank_id = await bank(client, ws)
    lc = await create_lc(client, ws, amount="10000000")
    for _ in range(n):
        sub = await create_submission(client, ws, bank_id, [sid], route="lc", lc_id=lc["id"])
        sub = await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
        await ok(
            await client.post(
                f"{API}/bank-submissions/{sub['id']}/discrepancies",
                json={"raised_on": today().isoformat(), "description": "Late"},
                headers=ws.headers(),
            ),
            201,
        )


CASES: list[tuple[str, Seeder]] = [
    (f"{API}/customs-declarations?limit=100", _declarations),
    (f"{API}/letters-of-credit?limit=100", _lcs),
    (f"{API}/bank-submissions?limit=100", _submissions),
]


@pytest.mark.parametrize(("url", "seed"), CASES, ids=[c[0].split("?")[0] for c in CASES])
async def test_c4_lists_do_not_grow_with_rows(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine, url: str, seed: Seeder
) -> None:
    await seed(client, ws, 2)
    with counting(api_engine) as few:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    await seed(client, ws, 6)
    with counting(api_engine) as many:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) >= 8
    assert len(many) == len(few), "\n".join(many)
