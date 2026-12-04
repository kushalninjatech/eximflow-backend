"""Saved views and view preferences accept every list page of the web app (ticket #19)."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from app.core.shipment_constants import ViewPage
from tests.integration.conftest import Workspace

SAVED = "/api/v1/saved-views"
ME = "/api/v1/me/view-preferences"
TEAM = "/api/v1/view-preferences"

NEW_PAGES = [
    "activity", "bank-submissions", "certificates", "claims", "customs-declarations",
    "documents", "forwards", "goods-receipts", "incentives", "invoices", "letters-of-credit",
    "licences", "price-lists", "products", "purchase-orders", "realisation-requests",
    "realisations", "receipts", "reminders", "remittances", "rfqs", "sales-enquiries",
    "sales-orders", "sales-pipeline", "sales-quotations", "screening", "scrips", "share-links",
    "stock", "tasks", "vendor-bills", "voice-notes",
]  # fmt: skip
OLD_PAGES = [
    "shipments", "orders", "payments", "parties", "inbox", "approvals", "report:order-book",
    "report:shipment-register", "report:pending-documents", "report:receivables-ageing",
    "report:realisation-pending", "report:incentives-pending", "report:export-register",
]  # fmt: skip


def test_the_ticket_list_is_exactly_the_new_members() -> None:
    assert len(NEW_PAGES) == 32
    # Later tickets add pages (a P1 report's `report:<key>`), so this is a lower bound.
    assert {p.value for p in ViewPage} >= set(OLD_PAGES) | set(NEW_PAGES)


async def test_ac1_create_and_list_on_new_page(client: httpx.AsyncClient, ws: Workspace) -> None:
    ops = await ws.add_member(Role.OPS)
    body = {
        "page": "vendor-bills",
        "name": "Unmatched this month",
        "scope": "user",
        "filters": {"f": ["match_status:unmatched"]},
        "layout": "list",
        "group_by": None,
        "show_empty": False,
    }
    r = await client.post(SAVED, json=body, headers=ops)
    assert r.status_code == 201, r.text
    assert r.json()["page"] == "vendor-bills"
    listed = await client.get(SAVED, params={"page": "vendor-bills"}, headers=ops)
    assert listed.status_code == 200, listed.text
    assert [v["id"] for v in listed.json()] == [r.json()["id"]]
    other_page = await client.get(SAVED, params={"page": "stock"}, headers=ops)
    assert other_page.json() == []


@pytest.mark.parametrize("page", NEW_PAGES)
async def test_ac2_preferences_every_new_page(
    client: httpx.AsyncClient, ws: Workspace, page: str
) -> None:
    ops = await ws.add_member(Role.OPS)
    mine = {"filters": {}, "layout": "list", "group_by": None, "show_empty": False}
    r = await client.put(f"{ME}/{page}", json=mine, headers=ops)
    assert r.status_code == 200, r.text
    assert (r.json()["page"], r.json()["source"]) == (page, "user")
    assert (await client.get(f"{ME}/{page}", headers=ops)).json()["page"] == page

    team = {"filters": {}, "layout": "board", "group_by": "status", "show_empty": True}
    r = await client.put(f"{TEAM}/{page}/team", json=team, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert (r.json()["page"], r.json()["layout"], r.json()["source"]) == (page, "board", "team")
    got = await client.get(f"{TEAM}/{page}/team", headers=ops)
    assert (got.json()["page"], got.json()["layout"]) == (page, "board")


def _bad_page(r: httpx.Response) -> bool:
    return r.status_code == 422 and any(e["loc"][-1] == "page" for e in r.json()["errors"])


async def test_ac3_unknown_page_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = {"filters": {}, "layout": "list", "group_by": None, "show_empty": False}
    r = await client.put(f"{ME}/nope", json=body, headers=ws.headers())
    assert _bad_page(r), r.text
    r = await client.put(f"{TEAM}/nope/team", json=body, headers=ws.headers())
    assert _bad_page(r), r.text
    r = await client.post(SAVED, json={"page": "nope", "name": "x"}, headers=ws.headers())
    assert _bad_page(r), r.text
    r = await client.get(SAVED, params={"page": "nope"}, headers=ws.headers())
    assert _bad_page(r), r.text


async def test_non_manager_cannot_write_team_default_on_new_page(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    team = {"filters": {}, "layout": "board", "group_by": "status", "show_empty": True}
    r = await client.put(f"{TEAM}/vendor-bills/team", json=team, headers=ops)
    assert r.status_code == 403, r.text


async def test_ac5_team_view_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    r = await client.post(
        SAVED,
        json={"page": "invoices", "name": "Team overdue", "scope": "team"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    mine = await client.get(SAVED, params={"page": "invoices"}, headers=ws.headers())
    assert [v["name"] for v in mine.json()] == ["Team overdue"]
    theirs = await client.get(SAVED, params={"page": "invoices"}, headers=other_ws.headers())
    assert theirs.status_code == 200
    assert theirs.json() == []


async def test_ac6_openapi_enum(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    enum = spec["components"]["schemas"]["ViewPage"]["enum"]
    assert set(enum) >= set(OLD_PAGES) | set(NEW_PAGES)
