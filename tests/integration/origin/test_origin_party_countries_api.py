"""#942: `GET /origin/agreements` lists each agreement's party countries, regions expanded."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI

from app.api.deps import get_origin_agreements
from app.core.constants import Role
from app.packs.registry import EU_MEMBER_STATES
from tests.integration.conftest import Workspace
from tests.integration.origin.conftest import make_product, ok
from tests.integration.origin.test_origin_trading_parties_api import (
    install,
    refused,
    variant,
)
from tests.integration.origin.test_origin_worksheets_api import AGREEMENTS, create, methanol


async def listed(client: httpx.AsyncClient, ws: Workspace) -> dict[str, dict[str, Any]]:
    items: list[dict[str, Any]] = ok(await client.get(AGREEMENTS, headers=ws.headers()))
    return {a["code"]: a for a in items}


async def test_party_countries_expand_regions_and_sort(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    # `IN` is listed twice on purpose: a country named twice appears once.
    install(app, variant(parties=["IN", "EU", "JP", "IN"], cumulation=["LK"]))
    countries = (await listed(client, ws))["SYNTH-FTA"]["party_countries"]
    assert countries == sorted({*EU_MEMBER_STATES, "IN", "JP"})
    assert len(countries) == 29
    assert "EU" not in countries
    assert "LK" not in countries


async def test_production_agreements_list_their_party_countries(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    app.dependency_overrides.pop(get_origin_agreements)
    items = await listed(client, ws)
    eu_kr = items["EU-KR-FTA"]["party_countries"]
    assert len(eu_kr) == 28
    assert {"DE", "KR"} <= set(eu_kr)
    assert items["IN-EFTA-TEPA"]["party_countries"] == ["CH", "IN", "IS", "LI", "NO"]


async def test_every_listed_country_is_accepted_and_others_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    synthetic = (await listed(client, ws))["SYNTH-FTA"]
    assert "FR" in synthetic["party_countries"]
    assert "US" not in synthetic["party_countries"]
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, methanol(exporting_country="FR"))
    assert r.json()["exporting_country"] == "FR"
    r = await create(client, ws, product_id, methanol(exporting_country="US"), code=422)
    assert refused(r, "origin_country_not_party")["field"] == "exporting_country"


async def test_viewer_sees_party_countries(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.get(AGREEMENTS, headers=viewer)
    assert r.status_code == 200, r.text
    synthetic = {a["code"]: a for a in r.json()}["SYNTH-FTA"]
    assert {"IN", "FR", "DE"} <= set(synthetic["party_countries"])
