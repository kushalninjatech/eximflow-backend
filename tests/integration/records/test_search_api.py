"""Open a record by its number and search across records: exact matches, ranking, kinds the role
may read, archived records and workspace isolation."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ok, party, product, quotation, shipment

pytestmark = pytest.mark.asyncio


async def _lookup(client: httpx.AsyncClient, headers: dict[str, str], ref: str) -> httpx.Response:
    return await client.get(f"{API}/lookup", params={"ref": ref}, headers=headers)


async def _search(
    client: httpx.AsyncClient, headers: dict[str, str], q: str, **params: Any
) -> dict[str, Any]:
    return await ok(await client.get(f"{API}/search", params={"q": q, **params}, headers=headers))


async def test_lookup_opens_records_by_their_numbers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws, "Lookup Synthetic GmbH")
    s = await shipment(client, ws, p["id"])
    sku = f"LKP-{s['ref'][-4:]}"
    prod = await product(client, ws, sku)
    q = await quotation(client, ws, p["id"], prod["id"])
    await ok(
        await client.post(
            f"{API}/shipments/{s['id']}/containers",
            json={"container_number": "CSQU3054383"},
            headers=ws.headers(),
        ),
        201,
    )
    for ref, kind, record_id, matched_on in (
        (s["ref"], "shipment", s["id"], "ref"),
        (s["ref"].lower(), "shipment", s["id"], "ref"),
        (f"  {q['ref']} ", "quotation", q["id"], "ref"),
        (sku, "product", prod["id"], "sku"),
        ("csqu3054383", "shipment", s["id"], "container_number"),
    ):
        found = await ok(await _lookup(client, ws.headers(), ref))
        [hit] = found["matches"]
        assert (hit["subject_type"], hit["subject_id"], hit["matched_on"]) == (
            kind,
            record_id,
            matched_on,
        ), ref
        assert hit["subject"]["label"]
    missing = await _lookup(client, ws.headers(), "EXP-NOPE-0000")
    assert missing.status_code == 404


async def test_lookup_and_search_are_isolated_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    s = await shipment(client, other_ws)
    assert (await _lookup(client, ws.headers(), s["ref"])).status_code == 404
    found = await _search(client, ws.headers(), s["ref"])
    assert found["items"] == []


async def test_search_ranks_exact_then_prefix_then_similar(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    exact = await party(client, ws, "Acme Synthetic")
    prefix = await party(client, ws, "Acme Synthetic Trading International")
    similar = await party(client, ws, "Akme Synthetik")
    await party(client, ws, "Completely Different Name")
    found = await _search(client, ws.headers(), "acme synthetic")
    ids = [h["subject_id"] for h in found["items"]]
    assert ids[:2] == [exact["id"], prefix["id"]]
    assert similar["id"] in ids
    assert found["items"][0]["matched_on_label"] == "Name"
    assert found["items"][0]["score"] >= found["items"][1]["score"]


async def test_search_filters_types_and_paginates(client: httpx.AsyncClient, ws: Workspace) -> None:
    for i in range(5):
        await party(client, ws, f"Paged Synthetic {i}")
    await product(client, ws, "PAGED-SYN")
    only_products = await _search(client, ws.headers(), "paged", types=["product"])
    assert {h["subject_type"] for h in only_products["items"]} == {"product"}
    first = await _search(client, ws.headers(), "paged synthetic", types=["party"], limit=2)
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    second = await _search(
        client,
        ws.headers(),
        "paged synthetic",
        types=["party"],
        limit=2,
        cursor=first["next_cursor"],
    )
    assert not {h["subject_id"] for h in first["items"]} & {
        h["subject_id"] for h in second["items"]
    }
    r = await client.get(
        f"{API}/search", params={"q": "paged", "cursor": "garbage"}, headers=ws.headers()
    )
    assert r.status_code == 400
    assert (
        await client.get(f"{API}/search", params={"q": "x"}, headers=ws.headers())
    ).status_code == 422


async def test_search_skips_archived_records_and_kinds_the_role_cannot_read(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    gone = await party(client, ws, "Archived Synthetic Co")
    r = await client.delete(
        f"{API}/parties/{gone['id']}",
        headers={**ws.headers(), "If-Match": f'W/"{gone["version"]}"'},
    )
    assert r.status_code == 204
    assert (await _search(client, ws.headers(), "Archived Synthetic"))["items"] == []
    s = await shipment(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await _lookup(client, viewer, s["ref"])).status_code == 200
    # Finance reads trade records too; nobody sees invoices without finance access.
    found = await _search(client, viewer, s["ref"], types=["invoice"])
    assert found["items"] == []
    assert (await _lookup(client, finance, s["ref"])).status_code == 200
