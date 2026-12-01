"""No N+1 queries on the product-quality lists: the statements a list request runs don't grow with
the rows it returns (measured with a few rows, then many more)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    INSPECTIONS,
    PRODUCTS,
    inspection,
    ok,
    party,
    passing,
    product,
    spec,
)
from tests.integration.test_query_counts import counting

pytestmark = pytest.mark.asyncio


async def _rows(client: httpx.AsyncClient, ws: Workspace, ctx: dict[str, Any], n: int) -> None:
    pid, s = ctx["product"], ctx["spec"]
    for _ in range(n):
        await inspection(client, ws, pid, results=passing(s))
        ok(
            await client.post(
                f"{PRODUCTS}/{pid}/certificates",
                json={"certificate_type": "iso", "valid_to": "2027-12-31"},
                headers=ws.headers(),
            ),
            201,
        )
        supplier = await party(client, ws, ["supplier"])
        ok(
            await client.post(
                f"{PRODUCTS}/{pid}/suppliers",
                json={"supplier_id": supplier["id"]},
                headers=ws.headers(),
            ),
            201,
        )
        ok(
            await client.post(
                f"{PRODUCTS}/{pid}/specs",
                json={"parameters": [{"name": "Water"}]},
                headers=ws.headers(),
            ),
            201,
        )


@pytest.mark.parametrize("which", ["inspections", "specs", "certificates", "suppliers"])
async def test_list_queries_do_not_grow_with_rows(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine, which: str
) -> None:
    p = await product(client, ws)
    ctx = {"product": p["id"], "spec": await spec(client, ws, p["id"])}
    url = (
        f"{INSPECTIONS}?limit=100"
        if which == "inspections"
        else f"{PRODUCTS}/{p['id']}/{which}?limit=100"
    )
    await _rows(client, ws, ctx, 2)
    with counting(api_engine) as few:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    await _rows(client, ws, ctx, 6)
    with counting(api_engine) as many:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) >= 8
    assert len(many) == len(few), "\n".join(many)
