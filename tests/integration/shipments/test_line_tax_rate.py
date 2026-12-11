"""The per-line tax rate on shipment lines (#640, ADR 0745): written and read through the API,
copied from order lines and to duplicated shipments, tenant-isolated and permission-checked, and
carried into government-file inputs with the invoice's booked FX rate. Synthetic data only."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.payments import Invoice
from app.models.shipment import Shipment
from app.repositories.compose import ComposeRepositories
from app.repositories.entity import LegalEntityRepository
from app.repositories.gov_file import GovFileRepository
from app.services.compose.loader import SnapshotLoader
from app.services.gov_files.inputs import InputAssembler
from tests.integration.conftest import Workspace
from tests.integration.orders_support import SO, Master, if_match, master
from tests.integration.payments.support import invoice
from tests.integration.sales.support import confirmed_order, ok
from tests.integration.shipments.conftest import URL, add_line, make_shipment
from tests.integration.shipments.helpers import system_ctx


def _json(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


async def _patch(
    client: httpx.AsyncClient, ws: Workspace, sid: str, line_id: str, body: dict[str, Any]
) -> httpx.Response:
    return await client.patch(f"{URL}/{sid}/lines/{line_id}", json=body, headers=ws.headers())


async def _version(client: httpx.AsyncClient, ws: Workspace, sid: str) -> int:
    r = await client.get(f"{URL}/{sid}", headers=ws.headers())
    assert r.status_code == 200, r.text
    return int(r.json()["version"])


async def _line_updated_fields(ws: Workspace, line_id: str) -> list[list[str]]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT payload FROM domain_events WHERE type = 'shipment.line_updated'"
                    " AND payload->>'line_id' = :id ORDER BY created_at, id"
                ),
                {"id": line_id},
            )
        ).scalars()
        return [list(p["fields"]) for p in rows]


# ---------------------------------------------------------------- AC1


async def test_ac1_shipment_line_rate(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    created = await add_line(client, ws, sid, tax_rate_pct="18")
    assert created["tax_rate_pct"] == "18.0000"
    plain = await add_line(client, ws, sid, description="Synthetic line without a rate")
    assert plain["tax_rate_pct"] is None
    got = _json(await client.get(f"{URL}/{sid}/lines/{created['id']}", headers=ws.headers()))
    assert got["tax_rate_pct"] == "18.0000"

    # Zero is a stated rate (zero-rated), not "unknown".
    before = await _version(client, ws, sid)
    r = await _patch(client, ws, sid, plain["id"], {"tax_rate_pct": "0"})
    assert r.status_code == 200, r.text
    assert r.json()["tax_rate_pct"] == "0.0000"
    assert await _version(client, ws, sid) > before
    assert r.headers["ETag"] == f'W/"{await _version(client, ws, sid)}"'
    assert ["tax_rate_pct"] in await _line_updated_fields(ws, plain["id"])

    # A patch that doesn't send the rate leaves it alone.
    r = await _patch(client, ws, sid, created["id"], {"description": "Acetone 99.5% (synthetic)"})
    assert r.status_code == 200, r.text
    assert r.json()["tax_rate_pct"] == "18.0000"

    # Patched to another rate, then cleared with null.
    r = await _patch(client, ws, sid, created["id"], {"tax_rate_pct": "12.5"})
    assert r.status_code == 200, r.text
    assert r.json()["tax_rate_pct"] == "12.5000"
    before = await _version(client, ws, sid)
    r = await _patch(client, ws, sid, created["id"], {"tax_rate_pct": None})
    assert r.status_code == 200, r.text
    assert r.json()["tax_rate_pct"] is None
    assert await _version(client, ws, sid) > before
    assert (await _line_updated_fields(ws, created["id"]))[-1] == ["tax_rate_pct"]
    listed = _json(await client.get(f"{URL}/{sid}/lines", headers=ws.headers()))
    assert {ln["id"]: ln["tax_rate_pct"] for ln in listed} == {
        created["id"]: None,
        plain["id"]: "0.0000",
    }

    # Out of range or more than 4 decimals: 422, nothing stored.
    for bad in ("-1", "100.5", "18.12345"):
        r = await _patch(client, ws, sid, plain["id"], {"tax_rate_pct": bad})
        assert r.status_code == 422, (bad, r.text)
        r = await client.post(
            f"{URL}/{sid}/lines",
            json={
                "description": "Synthetic",
                "quantity": "1",
                "quantity_unit": "KGM",
                "tax_rate_pct": bad,
            },
            headers=ws.headers(),
        )
        assert r.status_code == 422, (bad, r.text)
    got = _json(await client.get(f"{URL}/{sid}/lines/{plain['id']}", headers=ws.headers()))
    assert got["tax_rate_pct"] == "0.0000"


# ---------------------------------------------------------------- AC3


async def _amend_rate(
    client: httpx.AsyncClient, ws: Workspace, so: dict[str, Any], rate: str | None
) -> dict[str, Any]:
    ln = so["lines"][0]
    body = {
        "id": ln["id"],
        "product_id": ln["product_id"],
        "description": ln["description"],
        "quantity": ln["quantity"],
        "unit": ln["unit"],
        "unit_price": ln["unit_price"],
        "unit_cost": ln["unit_cost"],
        "supplier_id": ln["supplier_id"],
        "tax_rate_pct": rate,
    }
    r = await client.post(
        f"{SO}/{so['id']}/amend",
        json={"reason": "Synthetic: state the tax rate", "changes": {"lines": [body]}},
        headers=if_match(ws, so["version"]),
    )
    return await ok(r)


async def test_ac3_rate_copied(client: httpx.AsyncClient, ws: Workspace) -> None:
    m: Master = await master(client, ws)
    so = await confirmed_order(client, ws, m)
    # An order from a quotation has no rate (quotation lines carry none).
    assert [ln["tax_rate_pct"] for ln in so["lines"]] == [None]
    so = await _amend_rate(client, ws, so, "18")
    assert so["lines"][0]["tax_rate_pct"] == "18.0000"

    r = await client.post(
        f"{SO}/{so['id']}/shipments",
        json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN", "copy_lines": True},
        headers=ws.headers(),
    )
    shipment = await ok(r, 201)
    lines = _json(await client.get(f"{URL}/{shipment['id']}/lines", headers=ws.headers()))
    assert [(ln["sales_order_line_id"], ln["tax_rate_pct"]) for ln in lines] == [
        (so["lines"][0]["id"], "18.0000")
    ]
    # A line added without a rate stays without one through the copy.
    await add_line(client, ws, shipment["id"], description="Synthetic extra", value_amount="10.00")

    r = await client.post(
        f"{URL}/{shipment['id']}/duplicate", json={"copy_lines": True}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    nid = r.json()["shipment"]["id"]
    copied = _json(await client.get(f"{URL}/{nid}/lines", headers=ws.headers()))
    assert [(ln["line_no"], ln["tax_rate_pct"]) for ln in copied] == [
        (1, "18.0000"),
        (2, None),
    ]


# ---------------------------------------------------------------- AC4


async def test_ac4_isolation_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    line = await add_line(client, ws, sid, tax_rate_pct="5")

    r = await _patch(client, other_ws, sid, line["id"], {"tax_rate_pct": "18"})
    assert r.status_code == 404, r.text
    r = await client.get(f"{URL}/{sid}/lines/{line['id']}", headers=other_ws.headers())
    assert r.status_code == 404

    viewer = await ws.add_member(Role.VIEWER)
    r = await client.patch(
        f"{URL}/{sid}/lines/{line['id']}", json={"tax_rate_pct": "18"}, headers=viewer
    )
    assert r.status_code == 403, r.text
    r = await client.get(f"{URL}/{sid}/lines/{line['id']}", headers=viewer)
    assert r.status_code == 200
    assert r.json()["tax_rate_pct"] == "5.0000"  # visible to readers: not a cost field
    got = _json(await client.get(f"{URL}/{sid}/lines/{line['id']}", headers=ws.headers()))
    assert got["tax_rate_pct"] == "5.0000"


# ---------------------------------------------------------------- AC5


async def _order(client: httpx.AsyncClient, ws: Workspace, m: Master, rate: str) -> dict[str, Any]:
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "payment_method": "advance",
        "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
        "lines": [
            {
                "product_id": m.acetone,
                "description": "Acetone 99.5% min, 160 kg drums",
                "quantity": "1000",
                "unit": "KGM",
                "unit_price": "12.4500",
                "tax_rate_pct": rate,
            }
        ],
    }
    so = await ok(await client.post(SO, json=body, headers=ws.headers()), 201)
    so = await ok(
        await client.post(f"{SO}/{so['id']}/issue-proforma", json={}, headers=ws.headers())
    )
    return await ok(
        await client.post(
            f"{SO}/{so['id']}/transitions", json={"to": "confirmed"}, headers=ws.headers()
        )
    )


async def test_ac5_inputs_carry_rate(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await master(client, ws)
    # Invoice A: its shipment's lines (rate 18, changed on the shipment from the order's 5).
    so_a = await _order(client, ws, m, "5")
    shipment = await ok(
        await client.post(
            f"{SO}/{so_a['id']}/shipments",
            json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
            headers=ws.headers(),
        ),
        201,
    )
    [ship_line] = _json(await client.get(f"{URL}/{shipment['id']}/lines", headers=ws.headers()))
    assert ship_line["tax_rate_pct"] == "5.0000"
    r = await _patch(client, ws, shipment["id"], ship_line["id"], {"tax_rate_pct": "18"})
    assert r.status_code == 200, r.text
    inv_a = await invoice(client, ws, so_a["id"], shipment_id=shipment["id"])
    # Invoice B: no shipment, so the order's lines (rate 0, zero-rated).
    so_b = await _order(client, ws, m, "0")
    inv_b = await invoice(client, ws, so_b["id"])

    async with tenant_session(system_ctx(ws), ws.sessions) as db:
        # The booked rate as issuing stamps it (ADR 0123): 1 USD = 84.25 INR.
        await db.execute(
            text(
                "UPDATE invoices SET booked_fx_rate = 84.25, booked_fx_rate_date = issue_date,"
                " booked_base_currency = 'INR' WHERE id = :id"
            ),
            {"id": inv_a["id"]},
        )
        await db.flush()
        assembler = InputAssembler(
            GovFileRepository(db),
            LegalEntityRepository(db),
            SnapshotLoader(ComposeRepositories.on(db), ws.tenant_id),
        )
        invoices = [await db.get(Invoice, uuid.UUID(i["id"])) for i in (inv_a, inv_b)]
        assert all(i is not None for i in invoices)
        records = [i for i in invoices if i is not None]
        for record in records:
            await db.refresh(record)
        entities = await assembler.entity_of(r.entity_id for r in records)
        a, b = await assembler.invoices(records, entities)
        ship_row = await db.get(Shipment, uuid.UUID(shipment["id"]))
        assert ship_row is not None
        [shipped] = await assembler.shipments(
            [ship_row], await assembler.entity_of([ship_row.entity_id])
        )

    assert a.lines_problem is None
    assert [ln.tax_rate_pct for ln in a.input.lines] == [Decimal("18.0000")]
    assert (a.input.fx_rate, a.input.fx_base_currency) == (Decimal("84.25"), "INR")
    assert b.lines_problem is None
    assert [ln.tax_rate_pct for ln in b.input.lines] == [Decimal("0.0000")]
    assert (b.input.fx_rate, b.input.fx_base_currency) == (None, None)
    assert [ln.tax_rate_pct for ln in shipped.input.lines] == [Decimal("18.0000")]
    assert (shipped.input.fx_rate, shipped.input.fx_base_currency) == (None, None)
