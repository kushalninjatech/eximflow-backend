"""Country packs on the settings screen (SET-11, ADR 0105): the list, a pack's effective-dated
parameters, enabling destination packs, roles and workspaces."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import PACKS, get, rows
from tests.integration.payments.support import API, NOW, ok

WORKSPACE_PACKS = f"{API}/workspace/country-packs"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_list_puts_the_home_pack_first(client: httpx.AsyncClient, ws: Workspace) -> None:
    packs = await get(client, PACKS, ws.headers())
    assert (packs["home"], packs["enabled"]) == ("IN", [])
    first = packs["items"][0]
    assert (first["code"], first["home"], first["enabled"], first["realises_proceeds"]) == (
        "IN",
        True,
        True,
        True,
    )
    assert first["parameters"] >= 5
    assert not any(p["code"] == "_global" for p in packs["items"])
    assert sum(1 for p in packs["items"] if p["enabled"]) == 1


async def test_india_detail_has_dated_parameters(client: httpx.AsyncClient, ws: Workspace) -> None:
    pack = await get(client, f"{PACKS}/in", ws.headers())
    assert (pack["code"], pack["default_currency"], pack["fiscal_year_start_month"]) == (
        "IN",
        "INR",
        4,
    )
    periods = [p for p in pack["parameters_list"] if p["key"].startswith("realisation_period")]
    current = {p["key"]: p["value"] for p in periods if p["current"]}
    assert current == {"realisation_period": "9", "realisation_period_inr": "12"}
    assert all(p["unit"] == "months" and p["sources"] for p in periods)
    assert any(p["verify"] for p in periods)
    window = next(p for p in periods if p["value"] == "15")
    assert (window["effective_from"], window["effective_to"]) == ("2025-11-14", "2026-06-04")
    codes = next(p for p in pack["parameters_list"] if p["key"] == "ebrc_goods_purpose_codes")
    assert codes["value"] == "P0102, P0103, P0104, P0109"
    assert pack["realisation"]["certificate"]["name"] == "e-BRC"
    assert pack["realisation"]["certificate"]["completes_stage"] == "ebrc_issued"
    assert [s["code"] for s in pack["realisation"]["stages"]][-1] == "ebrc_issued"
    assert pack["remittance"]["short_name"] == "IRM"
    assert {p["code"] for p in pack["programmes"]} >= {"RODTEP", "DRAWBACK", "IGST_REFUND"}
    assert any(r["code"] == "IEC" for r in pack["registrations"])


async def test_other_packs_and_unknown_codes(client: httpx.AsyncClient, ws: Workspace) -> None:
    us = await get(client, f"{PACKS}/US", ws.headers())
    assert (us["realisation"], us["remittance"], us["home"]) == (None, None, False)
    de = await get(client, f"{PACKS}/DE", ws.headers())
    assert de["code"] == "EU"
    assert (await get(client, f"{PACKS}/EU", ws.headers()))["code"] == "EU"
    assert (await get(client, f"{PACKS}/_global", ws.headers()))["code"] == "_global"
    assert (await client.get(f"{PACKS}/ZZ", headers=ws.headers())).status_code == 404
    assert (await client.get(f"{PACKS}/USA", headers=ws.headers())).status_code == 422


async def test_enable_destination_packs(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(WORKSPACE_PACKS, json={"codes": ["ae", "DE", "AE"]}, headers=ws.headers())
    packs = ok(r)
    assert packs["enabled"] == ["AE", "DE"]
    enabled = {p["code"] for p in packs["items"] if p["enabled"]}
    assert enabled == {"IN", "AE", "EU"}
    assert (await get(client, f"{PACKS}/AE", ws.headers()))["enabled"] is True
    replaced = ok(await client.put(WORKSPACE_PACKS, json={"codes": ["US"]}, headers=ws.headers()))
    assert replaced["enabled"] == ["US"]
    same = ok(await client.put(WORKSPACE_PACKS, json={"codes": ["US"]}, headers=ws.headers()))
    assert same["enabled"] == ["US"]
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_type = 'tenant' AND summary LIKE"
        " 'Destination country packs%' ORDER BY id",
    )
    assert len(audit) == 2  # an unchanged list writes nothing
    assert audit[-1][0]["country_packs"] == {"from": ["AE", "DE"], "to": ["US"]}
    cleared = ok(await client.put(WORKSPACE_PACKS, json={"codes": []}, headers=ws.headers()))
    assert cleared["enabled"] == []


@pytest.mark.parametrize(("codes", "code"), [(["IN"], "pack_is_home"), (["ZZ"], "pack_not_found")])
async def test_refused_codes(
    client: httpx.AsyncClient, ws: Workspace, codes: list[str], code: str
) -> None:
    r = await client.put(WORKSPACE_PACKS, json={"codes": codes}, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"]["code"] == code


@pytest.mark.parametrize("role", [Role.OPS, Role.FINANCE, Role.VIEWER])
async def test_members_read_admins_choose(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    headers = await ws.add_member(role)
    assert (await client.get(PACKS, headers=headers)).status_code == 200
    assert (await client.get(f"{PACKS}/IN", headers=headers)).status_code == 200
    r = await client.put(WORKSPACE_PACKS, json={"codes": ["AE"]}, headers=headers)
    assert r.status_code == 403
    admin = await ws.add_member(Role.ADMIN)
    assert (
        await client.put(WORKSPACE_PACKS, json={"codes": ["AE"]}, headers=admin)
    ).status_code == 200


async def test_each_workspace_has_its_own_packs(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    ok(await client.put(WORKSPACE_PACKS, json={"codes": ["AE"]}, headers=ws.headers()))
    theirs = await get(client, PACKS, other_ws.headers())
    assert (theirs["home"], theirs["enabled"]) == ("DE", [])
    assert theirs["items"][0]["code"] == "EU"
    r = await client.put(WORKSPACE_PACKS, json={"codes": ["DE"]}, headers=other_ws.headers())
    assert r.json()["details"]["code"] == "pack_is_home"
