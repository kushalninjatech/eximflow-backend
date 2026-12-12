"""Trade flow on orders and shipments over HTTP (#38, ADR 0301): default and explicit values, the
country rule per flow, the lock once a customs declaration exists, the home-country declaration
requirement, tenant isolation and permissions, and the audit history."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import code, declaration, ok, sb_body
from tests.integration.orders_support import (
    PO,
    QT,
    SO,
    Master,
    if_match,
    line,
    master,
    sent_quotation,
)
from tests.integration.shipments.conftest import URL, make_party, shipment_body

pytestmark = pytest.mark.asyncio
DECLARATIONS = "/api/v1/customs-declarations"
COUNTRIES = "For this trade flow the origin and destination must be outside your home country."
LOCKED = "The trade flow can't change once a customs declaration exists."


@pytest.fixture
async def hk(make_workspace: WorkspaceFactory) -> Workspace:
    """A Hong Kong trading house (the merchant-trade example in the ticket)."""
    return await make_workspace(country="HK", currency="HKD", fiscal_year_start_month=4)


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


async def _shipment(client: httpx.AsyncClient, ws: Workspace, **overrides: Any) -> httpx.Response:
    customer = await make_party(client, ws)
    return await client.post(URL, json=shipment_body(customer, **overrides), headers=ws.headers())


async def _ok_shipment(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    return await ok(await _shipment(client, ws, **kw), 201)


def _so_body(m: Master, **kw: Any) -> dict[str, Any]:
    return {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [line(m.acetone, "100", "10")],
        **kw,
    }


def _po_body(m: Master, **kw: Any) -> dict[str, Any]:
    return {"supplier_id": m.supplier, "currency": "USD", "lines": [line(m.acetone)], **kw}


async def _required(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> set[str]:
    r = await client.get(f"{URL}/{shipment_id}/requirements", headers=ws.headers())
    return {d["document_type_code"] for d in (await ok(r))["documents"]}


async def _audit_changes(
    client: httpx.AsyncClient, ws: Workspace, subject_type: str, subject_id: str
) -> dict[str, Any]:
    r = await client.get(
        "/api/v1/audit",
        params={"subject_type": subject_type, "subject_id": subject_id},
        headers=ws.headers(),
    )
    latest: dict[str, Any] = (await ok(r))["items"][0]
    return dict(latest["changes"] or {})


# ---------------------------------------------------------------- AC2


async def test_ac2_default_and_explicit(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    # Without a flow: direct, stored and returned on create and read.
    so = await ok(await client.post(SO, json=_so_body(m), headers=ws.headers()), 201)
    assert so["trade_flow"] == "direct"
    po = await ok(await client.post(PO, json=_po_body(m), headers=ws.headers()), 201)
    assert po["trade_flow"] == "direct"
    s = await _ok_shipment(client, ws)
    assert s["trade_flow"] == "direct"
    for url in (f"{SO}/{so['id']}", f"{PO}/{po['id']}", f"{URL}/{s['id']}"):
        assert (await ok(await client.get(url, headers=ws.headers())))["trade_flow"] == "direct"

    # With a valid flow: stored and returned.
    so = await ok(
        await client.post(SO, json=_so_body(m, trade_flow="merchant"), headers=ws.headers()), 201
    )
    assert so["trade_flow"] == "merchant"
    po = await ok(
        await client.post(PO, json=_po_body(m, trade_flow="re_export"), headers=ws.headers()), 201
    )
    assert po["trade_flow"] == "re_export"
    # Home IN: Chinese goods through India to Germany on a through bill of lading.
    s = await _ok_shipment(client, ws, trade_flow="transshipment", origin_country="CN")
    assert s["trade_flow"] == "transshipment"
    assert (await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers())))[
        "trade_flow"
    ] == "merchant"
    assert (await ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers())))[
        "trade_flow"
    ] == "re_export"
    assert (await ok(await client.get(f"{URL}/{s['id']}", headers=ws.headers())))[
        "trade_flow"
    ] == "transshipment"
    # The list carries it too.
    listed = await ok(await client.get(SO, headers=ws.headers()))
    assert {i["id"]: i["trade_flow"] for i in listed["items"]}[so["id"]] == "merchant"


async def test_ac2_update_changes_the_flow_only_when_sent(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await ok(await client.post(SO, json=_so_body(m), headers=ws.headers()), 201)
    url = f"{SO}/{so['id']}"
    r = await client.patch(url, json={"trade_flow": "re_export"}, headers=if_match(ws, 1))
    assert (await ok(r))["trade_flow"] == "re_export"
    r = await client.patch(url, json={"notes": "Synthetic note"}, headers=if_match(ws, 2))
    assert (await ok(r))["trade_flow"] == "re_export"  # not reset to the default

    po = await ok(await client.post(PO, json=_po_body(m), headers=ws.headers()), 201)
    r = await client.patch(
        f"{PO}/{po['id']}", json={"trade_flow": "merchant"}, headers=if_match(ws, 1)
    )
    assert (await ok(r))["trade_flow"] == "merchant"

    s = await _ok_shipment(client, ws, origin_country="CN")
    r = await client.patch(
        f"{URL}/{s['id']}", json={"trade_flow": "re_export"}, headers=if_match(ws, 1)
    )
    assert (await ok(r))["trade_flow"] == "re_export"
    r = await client.patch(f"{URL}/{s['id']}", json={"notes": "n"}, headers=if_match(ws, 2))
    assert (await ok(r))["trade_flow"] == "re_export"


async def test_ac2_an_update_cannot_empty_the_flow(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await ok(await client.post(SO, json=_so_body(m), headers=ws.headers()), 201)
    po = await ok(await client.post(PO, json=_po_body(m), headers=ws.headers()), 201)
    s = await _ok_shipment(client, ws)
    for url in (f"{SO}/{so['id']}", f"{PO}/{po['id']}", f"{URL}/{s['id']}"):
        r = await client.patch(url, json={"trade_flow": None}, headers=if_match(ws, 1))
        assert r.status_code == 422, (url, r.text)
        assert (await ok(await client.get(url, headers=ws.headers())))["trade_flow"] == "direct"


async def _confirmed_order(client: httpx.AsyncClient, ws: Workspace, flow: str) -> str:
    """A confirmed sales order with this flow (accepted quotation, flow set while a draft)."""
    m = await master(client, ws)
    q = await sent_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, qty="100", price="10")],
        incoterm="FOB",
        incoterm_place="Shanghai",
    )
    r = await client.post(
        f"{QT}/{q['id']}/accept", json={"payment_method": "lc_sight"}, headers=ws.headers()
    )
    so = (await ok(r, 201))["sales_order"]
    url = f"{SO}/{so['id']}"
    r = await client.patch(url, json={"trade_flow": flow}, headers=if_match(ws, so["version"]))
    assert (await ok(r))["trade_flow"] == flow
    await ok(
        await client.post(f"{url}/transitions", json={"to": "confirmed"}, headers=ws.headers())
    )
    return str(so["id"])


async def test_ac2_a_shipment_from_a_sales_order_takes_its_flow(
    client: httpx.AsyncClient, hk: Workspace
) -> None:
    so_id = await _confirmed_order(client, hk, "merchant")
    url = f"{SO}/{so_id}/shipments"
    # Leaving from home doesn't suit merchant trade: refused like any merchant shipment.
    r = await client.post(
        url, json={"origin_country": "HK", "destination_country": "US"}, headers=hk.headers()
    )
    assert r.status_code == 422, r.text
    assert code(r) == "trade_flow_countries"
    r = await client.post(
        url, json={"origin_country": "CN", "destination_country": "US"}, headers=hk.headers()
    )
    s = await ok(r, 201)
    assert (s["trade_flow"], s["sales_order_id"]) == ("merchant", so_id)
    assert "EXPORT_DECL" not in await _required(client, hk, s["id"])


@pytest.mark.parametrize("bad", ["", "Merchant", "triangular", None])
async def test_ac2_unknown_flows_are_rejected(
    client: httpx.AsyncClient, ws: Workspace, m: Master, bad: str | None
) -> None:
    r = await client.post(SO, json=_so_body(m, trade_flow=bad), headers=ws.headers())
    assert r.status_code == 422, r.text
    r = await client.post(PO, json=_po_body(m, trade_flow=bad), headers=ws.headers())
    assert r.status_code == 422, r.text
    r = await _shipment(client, ws, trade_flow=bad)
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------- AC3


@pytest.mark.parametrize(
    ("flow", "origin", "destination", "status"),
    [
        ("merchant", "CN", "US", 201),
        ("merchant", "HK", "US", 422),
        ("merchant", "CN", "HK", 422),
        ("merchant", None, "US", 422),
        ("transshipment", "CN", "US", 201),
        ("transshipment", "HK", "US", 422),
        ("transshipment", "CN", "HK", 422),
        ("re_export", "CN", "US", 201),
        ("re_export", "HK", "US", 422),
        ("re_export", None, "US", 422),
        ("direct", "HK", "US", 201),
        ("direct", None, "US", 201),
    ],
)
async def test_ac3_country_rules(
    client: httpx.AsyncClient,
    hk: Workspace,
    flow: str,
    origin: str | None,
    destination: str,
    status: int,
) -> None:
    r = await _shipment(
        client,
        hk,
        trade_flow=flow,
        origin_country=origin,
        destination_country=destination,
        pol=None,
        pod=None,
        incoterm="FOB",
        incoterm_place="Shanghai",
    )
    assert r.status_code == status, r.text
    if status == 422:
        assert code(r) == "trade_flow_countries"
        assert r.json()["detail"] == COUNTRIES


async def test_ac3_update_rechecks_the_countries(client: httpx.AsyncClient, hk: Workspace) -> None:
    body = {"pol": None, "pod": None, "incoterm": "FOB", "incoterm_place": "Shanghai"}
    s = await _ok_shipment(client, hk, origin_country="HK", destination_country="US", **body)
    url = f"{URL}/{s['id']}"
    # Becoming merchant trade while leaving from home: refused, nothing changes.
    r = await client.patch(url, json={"trade_flow": "merchant"}, headers=if_match(hk, 1))
    assert r.status_code == 422, r.text
    assert code(r) == "trade_flow_countries"
    # With a foreign origin in the same request: accepted.
    r = await client.patch(
        url, json={"trade_flow": "merchant", "origin_country": "CN"}, headers=if_match(hk, 1)
    )
    assert (await ok(r))["trade_flow"] == "merchant"
    # A merchant shipment can't later be routed to or from home.
    for change in ({"destination_country": "HK"}, {"origin_country": "HK"}):
        r = await client.patch(url, json=change, headers=if_match(hk, 2))
        assert r.status_code == 422, r.text
        assert code(r) == "trade_flow_countries"
    # Back to direct: the countries are free again.
    r = await client.patch(
        url, json={"trade_flow": "direct", "origin_country": "HK"}, headers=if_match(hk, 2)
    )
    assert (await ok(r))["trade_flow"] == "direct"


# ---------------------------------------------------------------- AC4


async def test_ac4_locked_after_declaration(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await _ok_shipment(client, ws, origin_country="IN")
    url = f"{URL}/{s['id']}"
    await declaration(client, ws, s["id"], country="IN")
    version = (await ok(await client.get(url, headers=ws.headers())))["version"]
    r = await client.patch(
        url,
        json={"trade_flow": "re_export", "origin_country": "CN"},
        headers=if_match(ws, version),
    )
    assert r.status_code == 409, r.text
    assert code(r) == "trade_flow_locked"
    assert r.json()["detail"] == LOCKED
    after = await ok(await client.get(url, headers=ws.headers()))
    assert (after["trade_flow"], after["origin_country"], after["version"]) == (
        "direct",
        "IN",
        version,
    )
    # Repeating the change with an old ETag still gets the meaningful 409, not 412.
    r = await client.patch(
        url, json={"trade_flow": "re_export"}, headers=if_match(ws, max(version - 1, 0))
    )
    assert r.status_code == 409, r.text
    assert code(r) == "trade_flow_locked"
    # Sending the flow it already has is not a change; other fields still edit.
    r = await client.patch(
        url, json={"trade_flow": "direct", "notes": "Synthetic"}, headers=if_match(ws, version)
    )
    assert (await ok(r))["trade_flow"] == "direct"


async def test_ac4_a_draft_declaration_locks_and_a_cancelled_one_frees(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await _ok_shipment(client, ws, origin_country="CN")
    url = f"{URL}/{s['id']}"
    r = await client.post(
        DECLARATIONS,
        json=sb_body(s["id"], country="IN", number=None, declaration_date=None),
        headers=ws.headers(),
    )
    draft = await ok(r, 201)
    assert draft["status"] == "draft"
    version = (await ok(await client.get(url, headers=ws.headers())))["version"]
    r = await client.patch(url, json={"trade_flow": "re_export"}, headers=if_match(ws, version))
    assert r.status_code == 409, r.text
    assert code(r) == "trade_flow_locked"

    r = await client.post(
        f"{DECLARATIONS}/{draft['id']}/transitions",
        json={"to": "cancelled", "reason": "Typed against the wrong shipment"},
        headers={**ws.headers(), "If-Match": f'W/"{draft["version"]}"'},
    )
    await ok(r)
    version = (await ok(await client.get(url, headers=ws.headers())))["version"]
    r = await client.patch(url, json={"trade_flow": "re_export"}, headers=if_match(ws, version))
    assert (await ok(r))["trade_flow"] == "re_export"


# ---------------------------------------------------------------- AC5


async def test_ac5_merchant_needs_no_home_declaration(
    client: httpx.AsyncClient, hk: Workspace
) -> None:
    body = {"pol": None, "pod": None, "incoterm": "FOB", "incoterm_place": "Shanghai"}
    merchant = await _ok_shipment(
        client, hk, trade_flow="merchant", origin_country="CN", destination_country="US", **body
    )
    direct = await _ok_shipment(client, hk, origin_country="CN", destination_country="US", **body)
    merchant_docs = await _required(client, hk, merchant["id"])
    direct_docs = await _required(client, hk, direct["id"])
    assert "EXPORT_DECL" in direct_docs
    assert "EXPORT_DECL" not in merchant_docs
    assert direct_docs - merchant_docs == {"EXPORT_DECL"}

    # Turning a direct shipment into merchant trade drops the requirement; back again adds it.
    url = f"{URL}/{direct['id']}"
    r = await client.patch(url, json={"trade_flow": "merchant"}, headers=if_match(hk, 1))
    await ok(r)
    assert "EXPORT_DECL" not in await _required(client, hk, direct["id"])
    r = await client.patch(url, json={"trade_flow": "direct"}, headers=if_match(hk, 2))
    await ok(r)
    assert "EXPORT_DECL" in await _required(client, hk, direct["id"])


async def test_ac5_re_export_keeps_the_home_declaration(
    client: httpx.AsyncClient, hk: Workspace
) -> None:
    s = await _ok_shipment(
        client,
        hk,
        trade_flow="re_export",
        origin_country="CN",
        destination_country="US",
        pol=None,
        pod=None,
        incoterm="FOB",
        incoterm_place="Hong Kong",
    )
    assert "EXPORT_DECL" in await _required(client, hk, s["id"])


async def test_ac5_transshipment_import_needs_no_home_declaration(
    client: httpx.AsyncClient, hk: Workspace
) -> None:
    body = {"pol": None, "pod": None, "incoterm": "FOB", "incoterm_place": "Shanghai"}
    through = await _ok_shipment(
        client,
        hk,
        trade_direction="import",
        trade_flow="transshipment",
        origin_country="CN",
        destination_country="US",
        **body,
    )
    imported = await _ok_shipment(
        client, hk, trade_direction="import", origin_country="CN", destination_country="HK", **body
    )
    assert "IMPORT_DECL" in await _required(client, hk, imported["id"])
    assert "IMPORT_DECL" not in await _required(client, hk, through["id"])


# ---------------------------------------------------------------- AC7


async def test_ac7_other_tenant_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    so = await ok(
        await client.post(SO, json=_so_body(m, trade_flow="merchant"), headers=ws.headers()), 201
    )
    po = await ok(
        await client.post(PO, json=_po_body(m, trade_flow="merchant"), headers=ws.headers()), 201
    )
    s = await _ok_shipment(client, ws, trade_flow="re_export", origin_country="CN")
    for url in (f"{SO}/{so['id']}", f"{PO}/{po['id']}", f"{URL}/{s['id']}"):
        r = await client.get(url, headers=other_ws.headers())
        assert r.status_code == 404, (url, r.text)
        r = await client.patch(url, json={"trade_flow": "direct"}, headers=if_match(other_ws, 1))
        assert r.status_code == 404, (url, r.text)
    # Nothing changed for the owner, and the other workspace's lists don't show them.
    assert (await ok(await client.get(f"{URL}/{s['id']}", headers=ws.headers())))[
        "trade_flow"
    ] == "re_export"
    listed = await ok(await client.get(SO, headers=other_ws.headers()))
    assert so["id"] not in {i["id"] for i in listed["items"]}


async def test_ac7_roles_without_write_get_403(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    so = await ok(await client.post(SO, json=_so_body(m), headers=ws.headers()), 201)
    po = await ok(await client.post(PO, json=_po_body(m), headers=ws.headers()), 201)
    s = await _ok_shipment(client, ws, origin_country="CN")
    for url in (f"{SO}/{so['id']}", f"{PO}/{po['id']}", f"{URL}/{s['id']}"):
        r = await client.patch(
            url, json={"trade_flow": "re_export"}, headers={**viewer, "If-Match": 'W/"1"'}
        )
        assert r.status_code == 403, (url, r.text)
        # Reading it stays allowed for the viewer.
        assert (await ok(await client.get(url, headers=viewer)))["trade_flow"] == "direct"
    r = await client.post(SO, json=_so_body(m, trade_flow="merchant"), headers=viewer)
    assert r.status_code == 403
    r = await _shipment(client, ws, trade_flow="re_export", origin_country="CN")
    assert r.status_code == 201  # the owner still can


# ---------------------------------------------------------------- AC8


async def test_ac8_audit_lists_change(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    so = await ok(await client.post(SO, json=_so_body(m), headers=ws.headers()), 201)
    await ok(
        await client.patch(
            f"{SO}/{so['id']}", json={"trade_flow": "merchant"}, headers=if_match(ws, 1)
        )
    )
    changes = await _audit_changes(client, ws, "sales_order", so["id"])
    assert changes["trade_flow"] == {"from": "direct", "to": "merchant"}

    po = await ok(await client.post(PO, json=_po_body(m), headers=ws.headers()), 201)
    await ok(
        await client.patch(
            f"{PO}/{po['id']}", json={"trade_flow": "re_export"}, headers=if_match(ws, 1)
        )
    )
    changes = await _audit_changes(client, ws, "purchase_order", po["id"])
    assert changes["trade_flow"] == {"from": "direct", "to": "re_export"}

    s = await _ok_shipment(client, ws, origin_country="CN")
    await ok(
        await client.patch(
            f"{URL}/{s['id']}", json={"trade_flow": "re_export"}, headers=if_match(ws, 1)
        )
    )
    changes = await _audit_changes(client, ws, "shipment", s["id"])
    assert changes["trade_flow"] == {"from": "direct", "to": "re_export"}
