"""Residency notes API (#74): the workspace's entities with their pack's suggested cells and
rules, and a country's notes for the sign-up screen. Asserts presence of the facts it relies on."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import text

from app.core.constants import Role
from tests.integration.conftest import Workspace, WorkspaceFactory

API = "/api/v1"


async def _entity(client: httpx.AsyncClient, ws: Workspace, code: str, country: str) -> str:
    r = await client.post(
        f"{API}/entities",
        json={
            "code": code,
            "legal_name": f"Synthetic {country} Ltd",
            "country": country,
            "base_currency": "CAD" if country == "CA" else "INR",
            "registered_address": {"line1": "1 Test Street", "city": "Town", "country": country},
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _get(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    r = await client.get(f"{API}/workspace/residency", headers=ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _set_cell(ws: Workspace, cell: str) -> None:
    async with ws.sessions() as s, s.begin():
        await s.execute(
            text("UPDATE tenants SET home_cell = :c WHERE id = :i"),
            {"c": cell, "i": ws.tenant_id},
        )


async def test_ac1_lists_in_and_ca_entities_with_cells_rules_and_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ca_id = await _entity(client, ws, "CAN", "CA")
    await _set_cell(ws, "in-1")
    body = await _get(client, ws)
    assert body["home_cell"] == "in-1"
    by_country = {e["country"]: e for e in body["entities"]}
    assert {"IN", "CA"} <= set(by_country)
    india, canada = by_country["IN"], by_country["CA"]
    assert "in-1" in india["suggested_cells"]
    assert india["matches_suggestion"] is True
    assert canada["entity_id"] == ca_id
    assert {"ca-1", "us-1"} <= set(canada["suggested_cells"])
    assert canada["matches_suggestion"] is False
    assert {"CBSA_RECORDS_IN_CANADA", "CRA_RECORDS_IN_CANADA"} <= {
        r["code"] for r in canada["rules"]
    }
    await _set_cell(ws, "ca-1")
    after = {e["country"]: e for e in (await _get(client, ws))["entities"]}
    assert after["CA"]["matches_suggestion"] is True


async def test_ac2_pack_without_residency_returns_empty_lists(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(f"{API}/country-packs/_global/residency", headers=ws.headers())
    assert r.status_code == 200
    assert (r.json()["suggested_cells"], r.json()["rules"]) == ([], [])


async def test_ac3_country_notes_for_any_signed_in_caller_and_404(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.get(f"{API}/country-packs/CA/residency", headers=viewer)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["country"] == "CA"
    assert {"ca-1", "us-1"} <= set(body["suggested_cells"])
    assert (
        await client.get(f"{API}/country-packs/ZZ/residency", headers=viewer)
    ).status_code == 404
    assert (await client.get(f"{API}/country-packs/CA/residency")).status_code == 401


async def test_ac4_every_rule_carries_status_sources_and_verify(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = (await client.get(f"{API}/country-packs/CA/residency", headers=ws.headers())).json()
    assert body["rules"]
    for rule in body["rules"]:
        assert {"status", "sources", "verify"} <= set(rule)
        assert rule["status"] == "verified"
        assert rule["sources"]
        assert all(src.startswith("https://") for src in rule["sources"])
        assert rule["verify"] is None
    cbsa = next(r for r in body["rules"] if r["code"] == "CBSA_RECORDS_IN_CANADA")
    assert cbsa["records_in_country"] is True
    assert "D17-1-21" in cbsa["legal_basis"]
    assert cbsa["summary"]
    assert cbsa["authorisation"]


async def test_ac5_other_tenants_entities_never_appear(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    other = await make_workspace(country="DE", currency="EUR")
    other_id = await _entity(client, other, "CAN", "CA")
    mine = await _get(client, ws)
    assert other_id not in {e["entity_id"] for e in mine["entities"]}
    assert "CA" not in {e["country"] for e in mine["entities"]}
