"""Returns and re-imports over HTTP (#294, RET-01/RET-02, ADR 0413): opening a return for part of a
shipment line with reasons and the RET numbering, the shipped-minus-returned bound, agreeing a
credit-note return through the invoice-note flow (finance only), the re-import shipment with its
`reimport_of` block and the pack hook, the status table, and isolation, permissions, audit and
events. Synthetic data."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.api.deps import get_numbering_service
from app.core import clock, copy
from app.core.constants import Role
from app.core.exceptions import UnprocessableError
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.buying import Lot
from app.models.customs import CustomsDeclaration
from app.models.shipment import Shipment
from app.packs.base import CountryPack, ReimportFacts, ReimportRelief
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.shipment import ShipmentRepositories
from app.repositories.trade_return import TradeReturnRepository
from app.schemas.payments import InvoiceNoteCreate, InvoiceNoteRead
from app.schemas.trade_return import ReturnCreate, ReturnRead, ReturnUpdate
from app.services.return_service import ReturnRepositories, ReturnService
from app.services.shipments.coordinator import ShipmentCoordinator
from tests.integration.conftest import Workspace
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import (
    API,
    INVOICES,
    customer,
    if_match,
    invoice,
    ok,
    sales_order,
    shipment,
)

RETURNS = f"{API}/returns"
SHIPMENTS = f"{API}/shipments"
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@dataclass(frozen=True)
class Trade:
    customer_id: str
    shipment: dict[str, Any]
    line: dict[str, Any]
    invoice: dict[str, Any]


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert (body.get("details") or {}).get("code") == code, body
    return body


async def trade(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    finalized: bool = True,
    **so_kw: Any,
) -> Trade:
    """A confirmed EUR order, its export shipment with one line of 10 drums (1,600 KGM,
    EUR 4,800) and the commercial invoice for that shipment."""
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, currency="EUR", **so_kw)
    shp = await shipment(client, ws, cust, so["id"])
    line = ok(
        await client.post(
            f"{SHIPMENTS}/{shp['id']}/lines",
            json={
                "product_id": so["lines"][0]["product_id"],
                "description": "Polyol blend, 160 kg drums",
                "hs_code": "390720",
                "quantity": "1600",
                "quantity_unit": "KGM",
                "packages_count": 10,
                "package_type": "DR",
                "value_amount": "4800",
                "value_currency": "EUR",
                "origin_country": "IN",
            },
            headers=ws.headers(),
        ),
        201,
    )
    # Created issued by default; `finalized=False` keeps a draft.
    inv = await invoice(client, ws, so["id"], shipment_id=shp["id"], draft=not finalized)
    return Trade(cust, shp, line, inv)


def body_for(t: Trade, *, quantity: str = "2", unit: str = "DR", **kw: Any) -> dict[str, Any]:
    return {
        "buyer_id": t.customer_id,
        "shipment_id": t.shipment["id"],
        "invoice_id": t.invoice["id"],
        "lines": [
            {
                "shipment_line_id": t.line["id"],
                "quantity": quantity,
                "unit": unit,
                "reason": "damage",
                "note": "Drums dented on arrival",
            }
        ],
        "resolution": "credit_note",
        "physical_return": True,
        **kw,
    }


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    body: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    return ok(await client.post(RETURNS, json=body, headers=headers or ws.headers()), 201)


async def agree(
    client: httpx.AsyncClient, ret: dict[str, Any], headers: dict[str, str], status: int = 200
) -> httpx.Response:
    r = await client.post(f"{RETURNS}/{ret['id']}/agree", headers=if_match(headers, ret["version"]))
    assert r.status_code == status, r.text
    return r


async def move(
    client: httpx.AsyncClient,
    ret: dict[str, Any],
    headers: dict[str, str],
    to: str,
    reason: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"to": to}
    if reason is not None:
        body["reason"] = reason
    return await client.post(
        f"{RETURNS}/{ret['id']}/transitions", json=body, headers=if_match(headers, ret["version"])
    )


async def count(ws: Workspace, model: Any, *where: Any) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return int(
            (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()
        )


async def event_types(ws: Workspace, subject_id: str) -> list[str]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(subject_id))
        )
        return [str(r[0]) for r in rows]


# ================================================================ AC1


async def test_ac1_create_and_quantity_limits(client: httpx.AsyncClient, ws: Workspace) -> None:
    t = await trade(client, ws)
    key = {**ws.headers(), "Idempotency-Key": f"ret-{uuid.uuid4()}"}
    r = await client.post(RETURNS, json=body_for(t), headers=key)
    ret = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert ret["ref"] == "RET-26-0001"
    assert ret["status"] == "open"
    assert ret["buyer_id"] == t.customer_id
    assert ret["buyer_name"]
    assert ret["shipment_ref"] == t.shipment["ref"]
    assert ret["invoice_number"] == t.invoice["ref"]
    assert ret["totals"] == {"value": "960.0000", "currency": "EUR"}
    [line] = ret["lines"]
    assert line["shipment_line_id"] == t.line["id"]
    assert (line["quantity"], line["unit"], line["reason"]) == ("2.0000", "DR", "damage")
    assert line["note"] == "Drums dented on arrival"
    assert (line["value"], line["currency"], line["line_no"]) == ("960.0000", "EUR", 1)
    # The same Idempotency-Key gives the same return, not a second one.
    again = ok(await client.post(RETURNS, json=body_for(t), headers=key), 201)
    assert again["id"] == ret["id"]
    assert ok(await client.get(f"{RETURNS}/{ret['id']}", headers=ws.headers()))["ref"] == (
        "RET-26-0001"
    )

    # 8 more drums is exactly what is left; a ninth is refused with what can still come back.
    second = await create(client, ws, body_for(t, quantity="8"))
    assert second["ref"] == "RET-26-0002"
    refused = problem(
        await client.post(RETURNS, json=body_for(t, quantity="1"), headers=ws.headers()),
        422,
        "quantity_exceeds_shipped",
    )
    assert refused["details"]["available"] == "0.0000"
    # The other unit of the same line counts against the same goods.
    problem(
        await client.post(
            RETURNS, json=body_for(t, quantity="0.5", unit="KGM"), headers=ws.headers()
        ),
        422,
        "quantity_exceeds_shipped",
    )

    # Lines must be on the shipment, in one of its units; invoices carry no lines yet.
    other = await trade(client, ws)
    foreign = body_for(t)
    foreign["lines"][0]["shipment_line_id"] = other.line["id"]
    problem(
        await client.post(RETURNS, json=foreign, headers=ws.headers()), 422, "line_not_on_shipment"
    )
    by_invoice = body_for(t)
    by_invoice["lines"][0] = {
        "invoice_line_id": str(uuid.uuid4()),
        "quantity": "1",
        "unit": "DR",
        "reason": "quality",
    }
    problem(
        await client.post(RETURNS, json=by_invoice, headers=ws.headers()),
        422,
        "line_not_on_shipment",
    )
    problem(
        await client.post(RETURNS, json=body_for(other, unit="BG"), headers=ws.headers()),
        422,
        "unit_not_on_line",
    )
    problem(
        await client.post(
            RETURNS, json=body_for(other, buyer_id=t.customer_id), headers=ws.headers()
        ),
        422,
        "buyer_not_on_shipment",
    )
    problem(
        await client.post(
            RETURNS, json=body_for(other, invoice_id=t.invoice["id"]), headers=ws.headers()
        ),
        422,
        "invoice_not_for_shipment",
    )
    problem(
        await client.post(
            RETURNS, json=body_for(other, shipment_id=str(uuid.uuid4())), headers=ws.headers()
        ),
        404,
        "shipment_not_found",
    )
    two = body_for(other)
    two["lines"].append(dict(two["lines"][0]))
    problem(await client.post(RETURNS, json=two, headers=ws.headers()), 422, "duplicate_line")
    # A refused return took no number: the next one is 0003.
    assert (await create(client, ws, body_for(other, quantity="160", unit="KGM")))["ref"] == (
        "RET-26-0003"
    )


async def test_ac1_an_open_return_can_be_edited_within_the_same_bound(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t, quantity="2"))
    await create(client, ws, body_for(t, quantity="5"))
    # Its own 2 drums don't count against it: 2 + 3 left = 5 drums at most.
    edited = ok(
        await client.patch(
            f"{RETURNS}/{ret['id']}",
            json={
                "resolution": "write_off",
                "physical_return": False,
                "lines": [
                    {
                        "shipment_line_id": t.line["id"],
                        "quantity": "5",
                        "unit": "DR",
                        "reason": "quality",
                    }
                ],
            },
            headers=if_match(ws.headers(), ret["version"]),
        )
    )
    assert edited["version"] == 2
    assert (edited["resolution"], edited["physical_return"]) == ("write_off", False)
    assert edited["lines"][0]["quantity"] == "5.0000"
    assert edited["totals"]["value"] == "2400.0000"
    problem(
        await client.patch(
            f"{RETURNS}/{ret['id']}",
            json={
                "lines": [
                    {
                        "shipment_line_id": t.line["id"],
                        "quantity": "6",
                        "unit": "DR",
                        "reason": "quality",
                    }
                ]
            },
            headers=if_match(ws.headers(), edited["version"]),
        ),
        422,
        "quantity_exceeds_shipped",
    )
    # A stale ETag is 412; no ETag is 428.
    stale = await client.patch(
        f"{RETURNS}/{ret['id']}", json={"resolution": "repair"}, headers=if_match(ws.headers(), 1)
    )
    assert stale.status_code == 412
    assert (
        await client.patch(
            f"{RETURNS}/{ret['id']}", json={"resolution": "repair"}, headers=ws.headers()
        )
    ).status_code == 428
    async with tenant_session(ctx(ws), ws.sessions) as s:
        changes = (
            await s.execute(
                select(AuditLog.changes).where(
                    AuditLog.subject_id == uuid.UUID(ret["id"]), AuditLog.action == "update"
                )
            )
        ).scalar_one()
    assert changes["resolution"] == {"from": "credit_note", "to": "write_off"}
    assert "lines" in changes


# ================================================================ AC2


async def test_ac2_agree_credit_note(client: httpx.AsyncClient, ws: Workspace) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t))
    # Operations may open returns but not book a credit note.
    ops = await ws.add_member(Role.OPERATIONS)
    await agree(client, ret, ops, 403)
    assert ok(await client.get(f"{RETURNS}/{ret['id']}", headers=ws.headers()))["status"] == "open"
    notes_before = ok(await client.get(f"{INVOICES}/{t.invoice['id']}/notes", headers=ws.headers()))
    assert notes_before["items"] == []

    finance = await ws.add_member(Role.FINANCE)
    agreed = (await agree(client, ret, finance)).json()
    assert agreed["status"] == "agreed"
    assert agreed["version"] == 2
    assert agreed["invoice_note_id"]
    assert agreed["credit_note_number"].startswith("CN/")
    notes = ok(await client.get(f"{INVOICES}/{t.invoice['id']}/notes", headers=ws.headers()))
    [note] = notes["items"]
    assert note["id"] == agreed["invoice_note_id"]
    assert note["ref"] == agreed["credit_note_number"]
    assert (note["kind"], note["amount"], note["currency"]) == ("credit", "960.0000", "EUR")
    assert agreed["ref"] in note["reason"]
    inv = ok(await client.get(f"{INVOICES}/{t.invoice['id']}", headers=ws.headers()))
    assert inv["credited_amount"] == "960.0000"
    # Agreeing again, even with the old ETag, is the meaningful 409, and books nothing more.
    await agree(client, ret, finance, 409)
    await agree(client, agreed, finance, 409)
    again = ok(await client.get(f"{INVOICES}/{t.invoice['id']}/notes", headers=ws.headers()))
    assert len(again["items"]) == 1
    assert "invoice_note.issued" in await event_types(ws, note["id"])
    assert "return.agreed" in await event_types(ws, ret["id"])


async def test_ac2_other_resolutions_need_trade_write_and_book_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    kept = await create(client, ws, body_for(t, resolution="replacement", physical_return=False))
    finance = await ws.add_member(Role.FINANCE)
    await agree(client, kept, finance, 403)
    ops = await ws.add_member(Role.OPERATIONS)
    agreed = (await agree(client, kept, ops)).json()
    assert agreed["status"] == "agreed"
    assert agreed["invoice_note_id"] is None
    assert agreed["next_step"]
    notes = ok(await client.get(f"{INVOICES}/{t.invoice['id']}/notes", headers=ws.headers()))
    assert notes["items"] == []


async def test_ac2_a_credit_note_needs_an_issued_invoice_through_the_existing_flow(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws, finalized=False)
    ret = await create(client, ws, body_for(t))
    # The invoice-note flow refuses a draft invoice; the return stays open.
    problem(
        await client.post(f"{RETURNS}/{ret['id']}/agree", headers=if_match(ws.headers(), 1)),
        409,
        "invoice_is_draft",
    )
    assert ok(await client.get(f"{RETURNS}/{ret['id']}", headers=ws.headers()))["status"] == "open"
    no_invoice = await create(client, ws, body_for(t, quantity="1", invoice_id=None))
    problem(
        await client.post(f"{RETURNS}/{no_invoice['id']}/agree", headers=if_match(ws.headers(), 1)),
        409,
        "credit_note_not_possible",
    )


# ================================================================ AC3


async def test_ac3_reimport_shipment(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, ReimportFacts]] = []
    original = CountryPack.reimport_relief

    def spy(self: CountryPack, facts: ReimportFacts) -> ReimportRelief | None:
        calls.append((self.code, facts))
        return original(self, facts)

    monkeypatch.setattr(CountryPack, "reimport_relief", spy)
    t = await trade(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(
            CustomsDeclaration(
                tenant_id=ws.tenant_id,
                shipment_id=uuid.UUID(t.shipment["id"]),
                country="IN",
                type_code="SB",
                trade_direction="export",
                status="filed",
                status_since=NOW,
                number="7654321",
                declaration_date=date(2026, 11, 20),
                base_currency="INR",
            )
        )
    ret = await create(client, ws, body_for(t))
    url = f"{RETURNS}/{ret['id']}/reimport-shipment"
    problem(await client.post(url, headers=if_match(ws.headers(), 1)), 409, "reimport_not_agreed")
    agreed = (await agree(client, ret, ws.headers())).json()

    r = await client.post(url, headers=if_match(ws.headers(), agreed["version"]))
    made = ok(r, 201)
    assert made["ref"].startswith("IMP-")
    shp = ok(await client.get(f"{SHIPMENTS}/{made['shipment_id']}", headers=ws.headers()))
    assert shp["trade_direction"] == "import"
    assert shp["customer_id"] == t.customer_id
    assert (shp["origin_country"], shp["destination_country"]) == ("DE", "IN")
    of = shp["reimport_of"]
    assert of["return_id"] == ret["id"]
    assert of["return_ref"] == ret["ref"]
    assert (of["shipment_id"], of["shipment_ref"]) == (t.shipment["id"], t.shipment["ref"])
    assert (of["export_declaration_number"], of["export_declaration_date"]) == (
        "7654321",
        "2026-11-20",
    )
    assert (of["invoice_id"], of["invoice_number"]) == (t.invoice["id"], t.invoice["ref"])
    assert of["relief"] is None
    [line] = ok(await client.get(f"{SHIPMENTS}/{made['shipment_id']}/lines", headers=ws.headers()))
    assert (line["quantity"], line["quantity_unit"]) == ("320.0000", "KGM")
    assert (line["packages_count"], line["package_type"]) == (2, "DR")
    assert (line["value_amount"], line["value_currency"]) == ("960.0000", "EUR")
    # The importing country's pack was asked (IN states no relief yet: None).
    [(code, facts)] = calls
    assert code == "IN"
    assert facts.importing_country == "IN"
    assert facts.export_declaration_number == "7654321"
    assert facts.reasons == ("damage",)

    linked = ok(await client.get(f"{RETURNS}/{ret['id']}", headers=ws.headers()))
    assert (linked["reimport_shipment_id"], linked["reimport_shipment_ref"]) == (
        made["shipment_id"],
        made["ref"],
    )
    problem(
        await client.post(url, headers=if_match(ws.headers(), linked["version"])),
        409,
        "reimport_exists",
    )
    assert "return.reimport_created" in await event_types(ws, ret["id"])
    assert "shipment.created" in await event_types(ws, made["shipment_id"])
    # An ordinary shipment has no reimport_of.
    assert (
        ok(await client.get(f"{SHIPMENTS}/{t.shipment['id']}", headers=ws.headers()))["reimport_of"]
        is None
    )


async def test_ac3_reimport_needs_goods_coming_back_and_stores_a_pack_relief(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = await trade(client, ws)
    stays = await create(client, ws, body_for(t, physical_return=False, resolution="discount_kept"))
    problem(
        await client.post(
            f"{RETURNS}/{stays['id']}/reimport-shipment", headers=if_match(ws.headers(), 1)
        ),
        409,
        "reimport_not_applicable",
    )
    relief = ReimportRelief(
        code="RGR-SYN",
        name="Returned goods relief (synthetic)",
        declaration_type="IMPORT",
        sources=("https://example.test/returned-goods",),
    )
    monkeypatch.setattr(CountryPack, "reimport_relief", lambda self, facts: relief)
    ret = await create(client, ws, body_for(t, quantity="1", resolution="repair"))
    agreed = (await agree(client, ret, ws.headers())).json()
    made = ok(
        await client.post(
            f"{RETURNS}/{ret['id']}/reimport-shipment",
            headers=if_match(ws.headers(), agreed["version"]),
        ),
        201,
    )
    shp = ok(await client.get(f"{SHIPMENTS}/{made['shipment_id']}", headers=ws.headers()))
    assert shp["reimport_of"]["relief"]["code"] == "RGR-SYN"
    assert shp["reimport_of"]["export_declaration_number"] is None


# ================================================================ AC4


async def test_ac4_transitions_and_stock(client: httpx.AsyncClient, ws: Workspace) -> None:
    t = await trade(client, ws)
    ops = await ws.add_member(Role.OPERATIONS)
    ret = await create(client, ws, body_for(t, resolution="write_off"))
    problem(await move(client, ret, ops, "in_transit"), 409, "transition_not_allowed")
    ret = (await agree(client, ret, ops)).json()
    # The goods come back: closing straight from agreed is refused.
    problem(await move(client, ret, ops, "closed"), 409, "transition_not_allowed")
    problem(await move(client, ret, ops, "received"), 409, "transition_not_allowed")
    ret = ok(await move(client, ret, ops, "in_transit"))
    assert ret["status"] == "in_transit"
    problem(
        await move(client, ret, ops, "cancelled", "Changed our mind"), 409, "transition_not_allowed"
    )
    lots_before = await count(ws, Lot)
    ret = ok(await move(client, ret, ops, "received"))
    assert ret["status"] == "received"
    # Stock from a return isn't booked yet (ADR 0413 §7): no lot, and the event says so.
    assert await count(ws, Lot) == lots_before
    async with tenant_session(ctx(ws), ws.sessions) as s:
        payload = (
            await s.execute(
                select(DomainEvent.payload).where(
                    DomainEvent.subject_id == uuid.UUID(ret["id"]),
                    DomainEvent.type == "return.received",
                )
            )
        ).scalar_one()
    assert payload["stock"] == "not_tracked"
    ret = ok(await move(client, ret, ops, "closed"))
    assert ret["status"] == "closed"
    problem(await move(client, ret, ops, "cancelled", "Too late"), 409, "transition_not_allowed")
    problem(
        await client.patch(
            f"{RETURNS}/{ret['id']}",
            json={"resolution": "repair"},
            headers=if_match(ops, ret["version"]),
        ),
        409,
        "not_editable",
    )
    events = await event_types(ws, ret["id"])
    assert {
        "return.created",
        "return.agreed",
        "return.in_transit",
        "return.received",
        "return.closed",
    } <= set(events)

    # Nothing comes back: no transit, straight to closed.
    kept = await create(
        client, ws, body_for(t, quantity="1", physical_return=False, resolution="discount_kept")
    )
    kept = (await agree(client, kept, ops)).json()
    problem(await move(client, kept, ops, "in_transit"), 409, "transition_not_allowed")
    assert ok(await move(client, kept, ops, "closed"))["status"] == "closed"


async def test_ac4_cancelling_needs_a_reason_and_frees_the_quantity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t, quantity="10"))
    problem(
        await client.post(RETURNS, json=body_for(t, quantity="1"), headers=ws.headers()),
        422,
        "quantity_exceeds_shipped",
    )
    problem(await move(client, ret, ws.headers(), "cancelled"), 422, "reason_required")
    stale = await client.post(
        f"{RETURNS}/{ret['id']}/transitions",
        json={"to": "cancelled", "reason": "Buyer withdrew"},
        headers=if_match(ws.headers(), 7),
    )
    assert stale.status_code == 412
    cancelled = ok(await move(client, ret, ws.headers(), "cancelled", "Buyer withdrew the claim"))
    assert (cancelled["status"], cancelled["status_reason"]) == (
        "cancelled",
        "Buyer withdrew the claim",
    )
    # A cancelled return doesn't hold the goods any more.
    again = await create(client, ws, body_for(t, quantity="10"))
    # A return with its credit note can't be cancelled.
    agreed = (await agree(client, again, ws.headers())).json()
    problem(
        await move(client, agreed, ws.headers(), "cancelled", "No"), 409, "transition_not_allowed"
    )


# ================================================================ AC5


async def test_ac5_isolation_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t))
    second = await create(client, ws, body_for(t, quantity="1", resolution="write_off"))

    # Another workspace sees nothing and changes nothing.
    assert (
        await client.get(f"{RETURNS}/{ret['id']}", headers=other_ws.headers())
    ).status_code == 404
    assert ok(await client.get(RETURNS, headers=other_ws.headers()))["items"] == []
    r = await client.patch(
        f"{RETURNS}/{ret['id']}",
        json={"resolution": "repair"},
        headers=if_match(other_ws.headers(), 1),
    )
    assert r.status_code == 404
    r = await client.post(f"{RETURNS}/{ret['id']}/agree", headers=if_match(other_ws.headers(), 1))
    assert r.status_code == 404
    r = await client.post(RETURNS, json=body_for(t), headers=other_ws.headers())
    assert r.status_code == 404
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        from app.models.trade_return import TradeReturn, TradeReturnLine

        assert (await s.execute(select(func.count()).select_from(TradeReturn))).scalar_one() == 0
        assert (
            await s.execute(select(func.count()).select_from(TradeReturnLine))
        ).scalar_one() == 0

    # A viewer reads; writes need trade:write.
    viewer = await ws.add_member(Role.VIEWER)
    assert ok(await client.get(f"{RETURNS}/{ret['id']}", headers=viewer))["id"] == ret["id"]
    assert (await client.post(RETURNS, json=body_for(t), headers=viewer)).status_code == 403
    assert (
        await client.post(f"{RETURNS}/{ret['id']}/agree", headers=if_match(viewer, 1))
    ).status_code == 403
    assert (await move(client, ret, viewer, "cancelled", "No")).status_code == 403
    assert (
        await client.post(f"{RETURNS}/{ret['id']}/reimport-shipment", headers=if_match(viewer, 1))
    ).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.post(RETURNS, json=body_for(t), headers=finance)).status_code == 403

    # List: newest first, filters, pagination.
    page = ok(await client.get(f"{RETURNS}?limit=1", headers=ws.headers()))
    assert [x["id"] for x in page["items"]] == [second["id"]]
    assert page["next_cursor"]
    rest = ok(
        await client.get(f"{RETURNS}?limit=1&cursor={page['next_cursor']}", headers=ws.headers())
    )
    assert [x["id"] for x in rest["items"]] == [ret["id"]]
    other = await trade(client, ws)
    third = await create(client, ws, body_for(other))
    by_shipment = ok(
        await client.get(f"{RETURNS}?shipment_id={other.shipment['id']}", headers=ws.headers())
    )
    assert [x["id"] for x in by_shipment["items"]] == [third["id"]]
    by_buyer = ok(await client.get(f"{RETURNS}?buyer_id={t.customer_id}", headers=ws.headers()))
    assert {x["id"] for x in by_buyer["items"]} == {ret["id"], second["id"]}
    await agree(client, second, ws.headers())
    agreed = ok(await client.get(f"{RETURNS}?status=agreed", headers=ws.headers()))
    assert [x["id"] for x in agreed["items"]] == [second["id"]]
    assert (await client.get(f"{RETURNS}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404

    # Audit and events on every write.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        audits = (
            (
                await s.execute(
                    select(AuditLog.action).where(
                        AuditLog.subject_type == "return",
                        AuditLog.subject_id == uuid.UUID(second["id"]),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert {"create", "update"} <= set(audits)
    assert {"return.created", "return.agreed"} <= set(await event_types(ws, second["id"]))


async def test_ac5_a_member_limited_to_an_entity_sees_only_its_returns(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    home = await trade(client, ws)
    dubai = await trade(client, ws, entity_id=dxb["id"])
    mine = await create(client, ws, body_for(home))
    theirs = await create(client, ws, body_for(dubai))
    assert theirs["entity_id"] == dxb["id"]
    assert mine["entity_id"] != dxb["id"]
    ops, member_id = await member_headers(client, ws, Role.OPERATIONS)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    listed = ok(await client.get(RETURNS, headers=ops))
    assert [x["id"] for x in listed["items"]] == [theirs["id"]]
    assert (await client.get(f"{RETURNS}/{mine['id']}", headers=ops)).status_code == 404
    r = await client.post(RETURNS, json=body_for(home, quantity="1"), headers=ops)
    assert r.status_code == 404


async def test_returns_are_record_subjects(client: httpx.AsyncClient, ws: Workspace) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t))
    made = await client.post(
        f"{API}/comments",
        json={"subject_type": "return", "subject_id": ret["id"], "body": "Photos from the buyer"},
        headers=ws.headers(),
    )
    assert made.status_code == 201, made.text
    listed = ok(
        await client.get(
            f"{API}/comments",
            params={"subject_type": "return", "subject_id": ret["id"]},
            headers=ws.headers(),
        )
    )
    assert len(listed["items"]) == 1


# ================================================================ review round: concurrency,
# edited shipment lines, frozen values, the re-import ETag


class _NoCreditNotes:
    """Opening or editing a return books no credit note."""

    async def create_note(self, invoice_id: uuid.UUID, data: InvoiceNoteCreate) -> InvoiceNoteRead:
        raise AssertionError("no credit note is booked here")


def _service(s: Any, c: TenantContext, numbering: Any) -> ReturnService:
    return ReturnService(
        c,
        ReturnRepositories(
            returns=TradeReturnRepository(s), audit=AuditRepository(s), events=EventRepository(s)
        ),
        numbering,
        _NoCreditNotes(),
        ShipmentCoordinator(c, ShipmentRepositories.from_session(s), numbering),
        permissions=frozenset({Permission.TRADE_WRITE}),
    )


async def test_ac1_concurrent_returns_on_one_line_serialise_on_the_shipment_lock(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Two returns of 6 of 10 drums at once: the second waits on the shipment's row lock, then
    sees the first and is refused; together they never pass what was shipped."""
    t = await trade(client, ws)
    c = ctx(ws)
    six = ReturnCreate.model_validate(body_for(t, quantity="6"))
    first_holds_lock = asyncio.Event()
    release_first = asyncio.Event()

    async def first() -> None:
        async with tenant_session(c, ws.sessions) as s:
            await _service(s, c, await get_numbering_service(s, c)).create(six)
            first_holds_lock.set()
            await release_first.wait()  # commit only once the second is waiting

    async def second() -> None:
        await first_holds_lock.wait()
        async with tenant_session(c, ws.sessions) as s:
            await _service(s, c, await get_numbering_service(s, c)).create(six)

    t1 = asyncio.create_task(first())
    t2 = asyncio.create_task(second())
    await asyncio.wait_for(first_holds_lock.wait(), timeout=30)
    await asyncio.sleep(1.0)
    assert not t2.done()
    release_first.set()
    await asyncio.wait_for(t1, timeout=30)
    with pytest.raises(UnprocessableError) as raised:
        await asyncio.wait_for(t2, timeout=30)
    assert raised.value.details is not None
    assert raised.value.details["code"] == "quantity_exceeds_shipped"
    assert raised.value.details["available"] == "4.0000"
    listed = ok(
        await client.get(RETURNS, params={"shipment_id": t.shipment["id"]}, headers=ws.headers())
    )
    assert [x["lines"][0]["quantity"] for x in listed["items"]] == ["6.0000"]


async def test_ac1_editing_a_returns_lines_waits_on_the_shipment_lock(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t))
    c = ctx(ws)
    holds_lock = asyncio.Event()
    release = asyncio.Event()

    async def holder() -> None:
        async with tenant_session(c, ws.sessions) as s:
            await s.execute(
                select(Shipment.id)
                .where(Shipment.id == uuid.UUID(t.shipment["id"]))
                .with_for_update()
            )
            holds_lock.set()
            await release.wait()

    async def edit() -> ReturnRead:
        await holds_lock.wait()
        async with tenant_session(c, ws.sessions) as s:
            return await _service(s, c, await get_numbering_service(s, c)).update(
                uuid.UUID(ret["id"]),
                ReturnUpdate.model_validate({"lines": body_for(t, quantity="3")["lines"]}),
                expected_version=ret["version"],
            )

    h = asyncio.create_task(holder())
    e = asyncio.create_task(edit())
    await asyncio.wait_for(holds_lock.wait(), timeout=30)
    await asyncio.sleep(1.0)
    assert not e.done()
    release.set()
    await asyncio.wait_for(h, timeout=30)
    edited = await asyncio.wait_for(e, timeout=30)
    assert edited.lines[0].quantity == Decimal("3")


async def test_a_line_whose_unit_changed_is_refused_not_guessed_and_values_stay_agreed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t))
    agreed = (await agree(client, ret, ws.headers())).json()
    assert agreed["totals"] == {"value": "960.0000", "currency": "EUR"}
    line_url = f"{SHIPMENTS}/{t.shipment['id']}/lines/{t.line['id']}"
    # The shipment line is re-counted in bags and revalued after the return was agreed.
    ok(
        await client.patch(
            line_url,
            json={"package_type": "BG", "value_amount": "9600"},
            headers=ws.headers(),
        )
    )
    # The return still shows what was agreed (what the credit note booked).
    read = ok(await client.get(f"{RETURNS}/{ret['id']}", headers=ws.headers()))
    assert read["totals"] == {"value": "960.0000", "currency": "EUR"}
    assert (read["lines"][0]["value"], read["lines"][0]["currency"]) == ("960.0000", "EUR")
    # A new return on the line can't count the earlier 2 DR: refused, never left out.
    body = problem(
        await client.post(
            RETURNS, json=body_for(t, quantity="100", unit="KGM"), headers=ws.headers()
        ),
        409,
        "line_unit_changed",
    )
    assert body["details"]["return_ref"] == ret["ref"]
    # The re-import shipment can't carry 2 DR of a line in bags: refused, nothing created.
    url = f"{RETURNS}/{ret['id']}/reimport-shipment"
    shipments_before = len(ok(await client.get(SHIPMENTS, headers=ws.headers()))["items"])
    problem(
        await client.post(url, headers=if_match(ws.headers(), agreed["version"])),
        409,
        "line_unit_changed",
    )
    assert len(ok(await client.get(SHIPMENTS, headers=ws.headers()))["items"]) == shipments_before
    # With the unit set back it goes through, at the agreed value, and answers the new ETag.
    ok(await client.patch(line_url, json={"package_type": "DR"}, headers=ws.headers()))
    r = await client.post(url, headers=if_match(ws.headers(), agreed["version"]))
    made = ok(r, 201)
    after = ok(await client.get(f"{RETURNS}/{ret['id']}", headers=ws.headers()))
    assert r.headers["ETag"] == f'W/"{after["version"]}"'
    [line] = ok(await client.get(f"{SHIPMENTS}/{made['shipment_id']}/lines", headers=ws.headers()))
    assert (line["value_amount"], line["value_currency"]) == ("960.0000", "EUR")
    # The new ETag is enough for the next move.
    assert ok(await move(client, after, ws.headers(), "in_transit"))["status"] == "in_transit"


async def test_a_credit_note_is_never_booked_short_for_a_changed_or_removed_line(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t))
    line_url = f"{SHIPMENTS}/{t.shipment['id']}/lines/{t.line['id']}"
    ok(await client.patch(line_url, json={"package_type": "BG"}, headers=ws.headers()))
    problem(await agree(client, ret, ws.headers(), 409), 409, "line_unit_changed")
    ok(await client.patch(line_url, json={"package_type": "DR"}, headers=ws.headers()))
    # The shipment line is removed: the return line keeps its quantity but has no source.
    r = await client.delete(line_url, headers=ws.headers())
    assert r.status_code == 204, r.text
    problem(await agree(client, ret, ws.headers(), 409), 409, "line_removed")
    notes = ok(await client.get(f"{INVOICES}/{t.invoice['id']}/notes", headers=ws.headers()))
    assert notes["items"] == []


async def test_a_received_physical_return_says_stock_is_recorded_by_hand(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await trade(client, ws)
    ret = await create(client, ws, body_for(t, resolution="write_off"))
    ret = (await agree(client, ret, ws.headers())).json()
    ret = ok(await move(client, ret, ws.headers(), "in_transit"))
    assert ret["next_step"] is None
    ret = ok(await move(client, ret, ws.headers(), "received"))
    assert ret["next_step"] == copy.RETURNS["stock_not_tracked"]
