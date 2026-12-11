"""#944 over HTTP: the agreements list carries each agreement's de minimis excluded chapters, and a
worksheet on an excluded chapter fails without a value tolerance; permissions and tenant isolation.
The agreement is a variant of the synthetic one, installed with a dependency override (the
synthetic file never changes). Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.core import clock
from app.core.constants import Role
from app.rules.origin.model import Agreement
from tests.integration.conftest import Workspace
from tests.integration.origin.conftest import API, SYNTHETIC, make_product, ok
from tests.integration.origin.test_origin_trading_parties_api import install, variant
from tests.integration.origin.test_origin_worksheets_api import (
    AGREEMENTS,
    WORKSHEETS,
    create,
    methanol,
    row,
)

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
TEXTILES = [str(c) for c in range(50, 64)]


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def textile() -> Agreement:
    """The synthetic agreement (10 % de minimis) with chapters 50-63 excluded and a 6203 CTH line."""
    synthetic = SYNTHETIC.get("SYNTH-FTA")
    assert synthetic is not None
    psr = [r.model_dump() for r in synthetic.psr]
    return variant(
        psr=[*psr, {"hs_prefix": "6203", "rule": "CTH"}],
        de_minimis_excluded_chapters=["50-63"],
    )


def trousers() -> dict[str, Any]:
    """Cotton trousers priced 100,000; a same-heading input from CN worth 5,000 (5 %)."""
    return methanol(
        inputs=[
            {
                "description": "Synthetic trouser panels",
                "hs_code": "6203.49",
                "origin": "CN",
                "value": "5000",
                "currency": "USD",
            }
        ]
    )


async def textile_product(app: FastAPI, client: httpx.AsyncClient, ws: Workspace) -> str:
    install(app, textile())
    return await make_product(client, ws, hs_code="62034200")


async def textile_sheet(app: FastAPI, client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    product_id = await textile_product(app, client, ws)
    return ok(await create(client, ws, product_id, trousers()), 201)


async def test_agreements_list_excluded_chapters(client: httpx.AsyncClient, ws: Workspace) -> None:
    items = {a["code"]: a for a in ok(await client.get(AGREEMENTS, headers=ws.headers()))}
    assert items["EU-KR-FTA"]["de_minimis_excluded_chapters"] == TEXTILES
    assert items["IN-EFTA-TEPA"]["de_minimis_excluded_chapters"] == []
    assert items["SYNTH-FTA"]["de_minimis_excluded_chapters"] == []


async def test_worksheet_on_an_excluded_chapter_fails_without_tolerance(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await textile_sheet(app, client, ws)
    assert sheet["result_status"] == "fail"
    result = sheet["result"]
    assert result["status"] == "fail"
    assert result["rule"] == "CTH"
    assert result["hs_prefix"] == "6203"
    assert result["de_minimis_used"] is False
    assert result["de_minimis_pct"] == "0"
    assert "gives chapter 62 products no value tolerance" in result["explanation"]
    stored = await row(ws, sheet["id"])
    assert stored.result_status == "fail"
    assert stored.result["de_minimis_pct"] == "0"
    # The installed agreement keeps its 10 % for other chapters and lists the exclusion.
    listed = {a["code"]: a for a in ok(await client.get(AGREEMENTS, headers=ws.headers()))}
    assert listed["SYNTH-FTA"]["de_minimis_excluded_chapters"] == TEXTILES
    assert listed["SYNTH-FTA"]["de_minimis_pct"] == "10"


async def test_viewer_cannot_create_a_textile_worksheet(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await textile_product(app, client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    await create(client, ws, product_id, trousers(), headers=viewer, code=403)
    url = f"{API}/products/{product_id}/origin-worksheets"
    assert ok(await client.get(url, headers=ws.headers()))["items"] == []


async def test_other_workspace_cannot_read_a_textile_worksheet(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sheet = await textile_sheet(app, client, ws)
    theirs = other_ws.headers()
    assert (await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=theirs)).status_code == 404
    mine = await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=ws.headers())
    assert ok(mine)["result"]["de_minimis_pct"] == "0"
