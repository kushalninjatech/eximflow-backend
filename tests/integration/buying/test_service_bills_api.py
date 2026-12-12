"""Service bills through the API (ADR 0370): forwarder, broker, transport and bank bills recorded
as vendor bills without a purchase order, their cost lines charged to shipments and sales orders,
the allocations PUT, the list filters, goods bills unchanged, payables fields, tenant isolation and
cost visibility. One test per acceptance criterion of #196 (`test_acN_*`), plus edge cases."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.buying import VendorBill, VendorBillAllocation
from app.models.shipment import Shipment
from app.repositories.buying import VendorBillAllocationRepository
from tests.integration.buying.support import (
    API,
    BILLS,
    NOW,
    SHIP,
    TODAY,
    Masters,
    ctx,
    if_match,
    import_po,
    masters,
    ok,
    party,
    post,
    problem,
    receipt_line,
    receive,
    sales_order,
)
from tests.integration.conftest import Workspace


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def shipment(client: httpx.AsyncClient, ws: Workspace, customer: str) -> dict[str, Any]:
    body = {
        "customer_id": customer,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "payment_method": "advance",
    }
    return dict(await post(client, SHIP, body, ws.headers()))


class World:
    """A forwarder, a buyer-only party and two export shipments of `ws`."""

    def __init__(self, forwarder: str, buyer: str, s1: dict[str, Any], s2: dict[str, Any]):
        self.forwarder = forwarder
        self.buyer = buyer
        self.s1 = s1
        self.s2 = s2


@pytest.fixture
async def w(client: httpx.AsyncClient, ws: Workspace) -> World:
    forwarder = await party(client, ws, "Seaways Forwarding Synthetic", ["freight_forwarder"], "IN")
    buyer = await party(client, ws, "Hamburg Foods Synthetic GmbH", ["customer"], "DE")
    return World(
        forwarder, buyer, await shipment(client, ws, buyer), await shipment(client, ws, buyer)
    )


def freight_line(*allocations: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {
        "cost_category": "freight",
        "description": "Ocean freight NSA-HAM 2x40HC",
        "amount": "3400.00",
        "tax_amount": "0",
        "allocations": list(allocations),
        **kw,
    }


def to(shipment: dict[str, Any], amount: str, **kw: Any) -> dict[str, Any]:
    return {"shipment_id": shipment["id"], "amount": amount, **kw}


def service_body(w: World, *lines: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {
        "kind": "service",
        "supplier_id": w.forwarder,
        "supplier_bill_number": kw.pop("number", f"SW-{uuid.uuid4().hex[:6]}"),
        "bill_date": "2026-11-28",
        "due_date": "2026-12-28",
        "currency": "USD",
        "lines": list(lines) or [freight_line(to(w.s1, "1700.00"), to(w.s2, "1700.00"))],
        **kw,
    }


def example_body(w: World) -> dict[str, Any]:
    """The ticket's example: ocean freight split over two shipments, THC with tax on one."""
    return service_body(
        w,
        freight_line(to(w.s1, "1700.00"), to(w.s2, "1700.00")),
        {
            "cost_category": "port",
            "description": "THC origin",
            "amount": "280.00",
            "tax_amount": "50.40",
            "allocations": [to(w.s1, "280.00")],
        },
        number="SW-26-1187",
    )


async def service_bill(
    client: httpx.AsyncClient, ws: Workspace, w: World, *lines: dict[str, Any], **kw: Any
) -> dict[str, Any]:
    return dict(await post(client, BILLS, service_body(w, *lines, **kw), ws.headers()))


async def goods_bill(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> dict[str, Any]:
    po = await import_po(client, ws, m)
    await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "400")])
    body = {
        "purchase_order_id": po["id"],
        "supplier_bill_number": f"INV-{uuid.uuid4().hex[:6]}",
        "bill_date": TODAY.isoformat(),
        "lines": [
            {"purchase_order_line_id": po["lines"][0]["id"], "quantity": "400", "unit_price": "2.5"}
        ],
    }
    return dict(await post(client, BILLS, body, ws.headers()))


def put_url(bill: dict[str, Any], line_no: int = 1) -> str:
    return f"{BILLS}/{bill['id']}/lines/{bill['lines'][line_no - 1]['id']}/allocations"


async def put_allocations(
    client: httpx.AsyncClient,
    ws: Workspace,
    bill: dict[str, Any],
    allocations: list[dict[str, Any]],
    *,
    version: int | None = None,
    line_no: int = 1,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.put(
        put_url(bill, line_no),
        json={"allocations": allocations},
        headers=if_match(headers or ws.headers(), bill["version"] if version is None else version),
    )


async def move(
    client: httpx.AsyncClient, ws: Workspace, bill: dict[str, Any], to: str, reason: str | None
) -> httpx.Response:
    body: dict[str, Any] = {"to": to}
    if reason is not None:
        body["reason"] = reason
    return await client.post(f"{BILLS}/{bill['id']}/transitions", json=body, headers=ws.headers())


async def count(ws: Workspace, model: Any, *where: Any) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return int(
            (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()
        )


async def events(ws: Workspace, subject: str, type_: str) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(DomainEvent).where(
                DomainEvent.subject_id == uuid.UUID(subject), DomainEvent.type == type_
            )
        )
        return list(rows.scalars())


def ids(page: dict[str, Any]) -> list[str]:
    return [b["id"] for b in page["items"]]


# ---------------------------------------------------------------- AC1


async def test_ac1_create_service_bill(client: httpx.AsyncClient, ws: Workspace, w: World) -> None:
    r = await client.post(
        BILLS, json=example_body(w), headers={**ws.headers(), "Idempotency-Key": "svc-bill-1"}
    )
    made = ok(r, 201)
    assert r.headers["ETag"] == f'W/"{made["version"]}"'
    assert made["kind"] == "service"
    assert made["ref"].startswith("VB/")
    assert (made["purchase_order_id"], made["purchase_order_ref"]) == (None, None)
    assert (made["match_type"], made["match_status"]) == ("none", "not_applicable")
    assert made["match_status_label"] == "No match needed"
    assert (made["status"], made["supplier_id"], made["currency"]) == ("draft", w.forwarder, "USD")
    # total = sum(line amount + line tax), exactly.
    assert (made["subtotal_amount"], made["tax_amount"], made["total_amount"]) == (
        "3680.0000",
        "50.4000",
        "3730.4000",
    )
    assert (made["freight_amount"], made["other_charges_amount"]) == ("0.0000", "0.0000")
    assert (made["settled_amount"], made["outstanding_amount"]) == ("0.0000", "3730.4000")
    assert (made["allocated_amount"], made["unallocated_amount"]) == ("3680.0000", "50.4000")
    freight, port = made["lines"]
    assert (freight["cost_category"], freight["cost_category_label"]) == ("freight", "Freight")
    assert (freight["purchase_order_line_id"], freight["product_id"]) == (None, None)
    assert (freight["quantity"], freight["unit"], freight["unit_price"]) == (
        "1.0000",
        "C62",
        "3400.0000",
    )
    assert (freight["line_amount"], freight["tax_amount"]) == ("3400.0000", "0.0000")
    assert freight["match_status"] == "not_applicable"
    assert [(a["shipment_id"], a["shipment_ref"], a["amount"]) for a in freight["allocations"]] == [
        (w.s1["id"], w.s1["ref"], "1700.0000"),
        (w.s2["id"], w.s2["ref"], "1700.0000"),
    ]
    assert {a["subject_type"] for a in freight["allocations"]} == {"shipment"}
    assert (port["cost_category_label"], port["tax_amount"]) == ("Port charges", "50.4000")
    assert [a["amount"] for a in port["allocations"]] == ["280.0000"]

    # The same request again returns the same bill (Idempotency-Key).
    again = ok(
        await client.post(
            BILLS,
            json=example_body(w),
            headers={**ws.headers(), "Idempotency-Key": "svc-bill-1"},
        ),
        201,
    )
    assert again["id"] == made["id"]
    read = ok(await client.get(f"{BILLS}/{made['id']}", headers=ws.headers()))
    assert read == made
    [created] = await events(ws, made["id"], "vendor_bill.created")
    assert created.payload == {
        "ref": made["ref"],
        "kind": "service",
        "purchase_order_id": None,
        "match_status": "not_applicable",
    }


async def test_a_priced_line_and_a_line_without_allocations(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    made = await service_bill(
        client,
        ws,
        w,
        {
            "cost_category": "transport",
            "description": "Trucking factory to port",
            "quantity": "3",
            "unit": "XCN",
            "unit_price": "133.335",
            "allocations": [to(w.s1, "200")],
        },
        {"cost_category": "bank_charges", "description": "Remittance fee", "amount": "25"},
    )
    trucking, bank = made["lines"]
    assert (trucking["quantity"], trucking["unit"], trucking["line_amount"]) == (
        "3.0000",
        "XCN",
        "400.0100",
    )
    assert bank["allocations"] == []
    assert (made["total_amount"], made["allocated_amount"], made["unallocated_amount"]) == (
        "425.0100",
        "200.0000",
        "225.0100",
    )


async def test_service_bill_statuses_follow_the_goods_machine(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    made = await service_bill(client, ws, w)
    approved = ok(await move(client, ws, made, "approved", None))
    assert (approved["status"], approved["match_status"]) == ("approved", "not_applicable")
    assert approved["approved_at"] is not None
    problem(await move(client, ws, approved, "draft", None), 422, "reason_required")
    back = ok(await move(client, ws, approved, "draft", "Wrong bill date"))
    assert back["status"] == "draft"
    cancelled = ok(await move(client, ws, back, "cancelled", "Duplicate of SW-1186"))
    assert cancelled["status"] == "cancelled"
    # The supplier's number is free again once the bill is cancelled.
    await service_bill(client, ws, w, number=made["supplier_bill_number"])
    problem(
        await client.post(
            BILLS,
            json=service_body(w, number=made["supplier_bill_number"]),
            headers=ws.headers(),
        ),
        409,
        "duplicate_bill",
    )


async def counted(ws: Workspace, shipment: dict[str, Any]) -> set[uuid.UUID]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await VendorBillAllocationRepository(s).counted(
            shipment_id=uuid.UUID(shipment["id"])
        )
        return {r.vendor_bill_id for r in rows}


async def test_only_live_bills_allocations_count_as_costs(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    """ADR 0370 §5: a cancelled bill or an archived draft keeps its allocations as history, and
    they no longer count toward the shipment's costs."""
    kept = await service_bill(client, ws, w, freight_line(to(w.s1, "100")))
    approved = ok(
        await move(
            client,
            ws,
            await service_bill(client, ws, w, freight_line(to(w.s1, "200"))),
            "approved",
            None,
        )
    )
    draft = await service_bill(client, ws, w, freight_line(to(w.s1, "300")))
    assert await counted(ws, w.s1) == {uuid.UUID(b["id"]) for b in (kept, approved, draft)}

    cancelled = ok(await move(client, ws, approved, "cancelled", "Billed twice"))
    gone = await client.delete(
        f"{BILLS}/{draft['id']}", headers=if_match(ws.headers(), draft["version"])
    )
    assert gone.status_code == 204, gone.text
    assert await counted(ws, w.s1) == {uuid.UUID(kept["id"])}
    # The cancelled bill still shows what it charged; its rows stay live, not archived.
    assert cancelled["allocated_amount"] == "200.0000"
    assert [a["amount"] for a in cancelled["lines"][0]["allocations"]] == ["200.0000"]
    assert (
        await count(
            ws,
            VendorBillAllocation,
            VendorBillAllocation.vendor_bill_id.in_(
                [uuid.UUID(approved["id"]), uuid.UUID(draft["id"])]
            ),
            VendorBillAllocation.archived_at.is_(None),
        )
        == 2
    )
    assert await counted(ws, w.s2) == set()


async def test_a_service_bill_patch_with_service_line_fields_names_no_kind(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    made = await service_bill(client, ws, w)
    r = await client.patch(
        f"{BILLS}/{made['id']}",
        json={"lines": [freight_line(to(w.s1, "1"))]},
        headers=if_match(ws.headers(), made["version"]),
    )
    body = problem(r, 422, "service_bill_fields")
    assert body["details"] == {
        "code": "service_bill_fields",
        "fields": ["allocations", "cost_category"],
    }
    assert "A goods bill doesn't take" not in r.text


# ---------------------------------------------------------------- AC2


async def test_ac2_allocations_over_the_line_are_refused(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    before = await count(ws, VendorBill)
    body = service_body(
        w,
        freight_line(to(w.s1, "1700.00")),
        freight_line(to(w.s1, "1700.00"), to(w.s2, "1700.01")),
    )
    resp = problem(await client.post(BILLS, json=body, headers=ws.headers()), 422)
    assert resp["details"] == {
        "code": "allocation_exceeds_line",
        "line": 2,
        "allocated": "3400.01",
        "line_amount": "3400.00",
    }
    # Tax is never allocated: THC 280 + 50.40 tax takes at most 280.
    port = {
        "cost_category": "port",
        "description": "THC",
        "amount": "280.00",
        "tax_amount": "50.40",
        "allocations": [to(w.s1, "330.40")],
    }
    problem(
        await client.post(BILLS, json=service_body(w, port), headers=ws.headers()),
        422,
        "allocation_exceeds_line",
    )
    # Nothing was written.
    assert await count(ws, VendorBill) == before
    assert await count(ws, VendorBillAllocation) == 0


# ---------------------------------------------------------------- AC3


async def test_ac3_wrong_kind_fields_and_payee_role(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    body = problem(
        await client.post(
            BILLS, json=service_body(w, purchase_order_id=po["id"]), headers=ws.headers()
        ),
        422,
        "service_bill_fields",
    )
    assert body["details"]["fields"] == ["purchase_order_id"]
    problem(
        await client.post(
            BILLS,
            json=service_body(w, freight_line(purchase_order_line_id=po["lines"][0]["id"])),
            headers=ws.headers(),
        ),
        422,
        "service_bill_fields",
    )
    goods = {
        "purchase_order_id": po["id"],
        "supplier_bill_number": "INV-X",
        "bill_date": TODAY.isoformat(),
        "lines": [
            {
                "purchase_order_line_id": po["lines"][0]["id"],
                "quantity": "1",
                "unit_price": "2.5",
                "cost_category": "freight",
                "allocations": [],
            }
        ],
    }
    body = problem(
        await client.post(BILLS, json=goods, headers=ws.headers()), 422, "service_bill_fields"
    )
    assert body["details"]["fields"] == ["allocations", "cost_category"]
    # A buyer-only party isn't paid through a bill.
    problem(
        await client.post(BILLS, json=service_body(w, supplier_id=w.buyer), headers=ws.headers()),
        422,
        "payee_role",
    )
    problem(
        await client.post(
            BILLS, json=service_body(w, supplier_id=str(uuid.uuid4())), headers=ws.headers()
        ),
        422,
        "supplier_not_found",
    )
    # A party that buys and also forwards may bill us.
    both = await party(client, ws, "Both Sides Synthetic", ["customer", "trucker"], "IN")
    assert (await service_bill(client, ws, w, supplier_id=both))["supplier_id"] == both

    # PATCH takes header fields only; there is nothing to match.
    made = await service_bill(client, ws, w)
    headers = if_match(ws.headers(), made["version"])
    for change in (
        {"freight_amount": "10"},
        {"match_type": "two_way"},
        {
            "lines": [
                {"purchase_order_line_id": po["lines"][0]["id"], "quantity": "1", "unit_price": "1"}
            ]
        },
    ):
        problem(
            await client.patch(f"{BILLS}/{made['id']}", json=change, headers=headers),
            422,
            "service_bill_fields",
        )
    edited = ok(
        await client.patch(
            f"{BILLS}/{made['id']}",
            json={"supplier_bill_number": "SW-EDIT-1", "notes": "Paid via forwarder portal"},
            headers=headers,
        )
    )
    assert (edited["supplier_bill_number"], edited["version"]) == ("SW-EDIT-1", made["version"] + 1)
    assert edited["total_amount"] == made["total_amount"]
    problem(
        await client.patch(f"{BILLS}/{made['id']}", json={"notes": "x"}, headers=headers),
        412,
    )
    problem(
        await client.post(f"{BILLS}/{made['id']}/match", headers=ws.headers()),
        422,
        "service_bill_fields",
    )
    assert await events(ws, made["id"], "vendor_bill.matched") == []


# ---------------------------------------------------------------- AC4


async def test_ac4_put_allocations(client: httpx.AsyncClient, ws: Workspace, w: World) -> None:
    made = await service_bill(client, ws, w)
    r = await put_allocations(
        client, ws, made, [to(w.s1, "3000", note="Main lot"), to(w.s2, "400")]
    )
    changed = ok(r)
    assert r.headers["ETag"] == f'W/"{made["version"] + 1}"'
    assert changed["version"] == made["version"] + 1
    assert [
        (a["shipment_id"], a["amount"], a["note"]) for a in changed["lines"][0]["allocations"]
    ] == [
        (w.s1["id"], "3000.0000", "Main lot"),
        (w.s2["id"], "400.0000", None),
    ]
    assert (changed["allocated_amount"], changed["unallocated_amount"]) == ("3400.0000", "0.0000")
    # The replaced allocations are archived, not deleted.
    bill_id = uuid.UUID(made["id"])
    assert (
        await count(ws, VendorBillAllocation, VendorBillAllocation.vendor_bill_id == bill_id) == 4
    )
    assert (
        await count(
            ws,
            VendorBillAllocation,
            VendorBillAllocation.vendor_bill_id == bill_id,
            VendorBillAllocation.archived_at.is_not(None),
        )
        == 2
    )
    [event] = await events(ws, made["id"], "vendor_bill.allocations_changed")
    assert event.payload == {"ref": made["ref"], "line_no": 1, "allocations": 2}
    async with tenant_session(ctx(ws), ws.sessions) as s:
        [audit] = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.subject_id == bill_id,
                    AuditLog.summary.like("%allocations changed%"),
                )
            )
        ).scalars()
    assert audit.action == "update"
    assert audit.changes["allocated_amount"] == {"from": "3400.00", "to": "3400.00"}
    assert audit.changes["line_no"] == 1
    assert audit.changes["allocations"] == {"from": 2, "to": 2}

    # A stale or missing If-Match.
    problem(await put_allocations(client, ws, changed, [], version=made["version"]), 412)
    assert (
        await client.put(put_url(changed), json={"allocations": []}, headers=ws.headers())
    ).status_code == 428
    # Over the line; a line of another bill; a goods bill.
    problem(
        await put_allocations(client, ws, changed, [to(w.s1, "3400.01")]),
        422,
        "allocation_exceeds_line",
    )
    other = await service_bill(client, ws, w)
    problem(
        await client.put(
            f"{BILLS}/{made['id']}/lines/{other['lines'][0]['id']}/allocations",
            json={"allocations": []},
            headers=if_match(ws.headers(), changed["version"]),
        ),
        404,
    )
    m = await masters(client, ws)
    goods = await goods_bill(client, ws, m)
    problem(
        await client.put(
            f"{BILLS}/{goods['id']}/lines/{goods['lines'][0]['id']}/allocations",
            json={"allocations": []},
            headers=if_match(ws.headers(), goods["version"]),
        ),
        422,
        "service_bill_fields",
    )
    # Clearing the allocations leaves the whole line unallocated.
    cleared = ok(await put_allocations(client, ws, changed, []))
    assert (cleared["allocated_amount"], cleared["unallocated_amount"]) == ("0.0000", "3400.0000")

    # A cancelled bill is locked, even with the old ETag (status before version).
    cancelled = ok(await move(client, ws, cleared, "cancelled", "Billed twice"))
    for version in (cancelled["version"], made["version"]):
        problem(
            await put_allocations(client, ws, cancelled, [to(w.s1, "1")], version=version),
            409,
            "vendor_bill_locked",
        )


async def test_allocations_to_an_archived_shipment_are_refused(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(Shipment).where(Shipment.id == uuid.UUID(w.s2["id"])).values(archived_at=NOW)
        )
    body = problem(
        await client.post(
            BILLS, json=service_body(w, freight_line(to(w.s2, "10"))), headers=ws.headers()
        ),
        422,
        "shipment_archived",
    )
    assert w.s2["ref"] in body["detail"]
    made = await service_bill(client, ws, w, freight_line(to(w.s1, "10")))
    problem(await put_allocations(client, ws, made, [to(w.s2, "5")]), 422, "shipment_archived")
    # Charging the same shipment twice on one line is one allocation.
    problem(
        await put_allocations(client, ws, made, [to(w.s1, "5"), to(w.s1, "5")]),
        422,
        "allocation_duplicate",
    )


# ---------------------------------------------------------------- AC5


async def test_ac5_list_filters(client: httpx.AsyncClient, ws: Workspace, w: World) -> None:
    m = await masters(client, ws)
    goods = await goods_bill(client, ws, m)
    before = ok(await client.get(BILLS, headers=ws.headers()))
    assert ids(before) == [goods["id"]]

    so = await sales_order(client, ws, m, m.sorbitol)
    to_s1 = await service_bill(client, ws, w, freight_line(to(w.s1, "100")))
    to_both = await service_bill(
        client,
        ws,
        w,
        freight_line(to(w.s1, "100"), to(w.s2, "100")),
        {
            "cost_category": "inspection",
            "description": "Pre-shipment inspection",
            "amount": "90",
            "allocations": [{"sales_order_id": so["id"], "amount": "90"}],
        },
    )
    to_s2 = await service_bill(client, ws, w, freight_line(to(w.s2, "100")))

    # kind=goods returns exactly what the list returned before for the same data.
    assert ok(await client.get(BILLS, params={"kind": "goods"}, headers=ws.headers())) == before
    every = ok(await client.get(BILLS, headers=ws.headers()))
    assert ids(every) == [to_s2["id"], to_both["id"], to_s1["id"], goods["id"]]
    assert every["items"][-1]["kind"] == "goods"
    assert every["items"][-1]["allocated_amount"] is None

    def listed(**params: str) -> Any:
        return client.get(BILLS, params=params, headers=ws.headers())

    assert ids(ok(await listed(kind="service", shipment_id=w.s1["id"]))) == [
        to_both["id"],
        to_s1["id"],
    ]
    assert ids(ok(await listed(kind="service", shipment_id=w.s2["id"]))) == [
        to_s2["id"],
        to_both["id"],
    ]
    assert ids(ok(await listed(kind="goods", shipment_id=w.s1["id"]))) == []
    assert ids(ok(await listed(sales_order_id=so["id"]))) == [to_both["id"]]
    assert ids(ok(await listed(cost_category="inspection"))) == [to_both["id"]]
    assert ids(ok(await listed(shipment_id=str(uuid.uuid4())))) == []
    page = ok(await listed(kind="service", limit="2"))
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = ok(await listed(kind="service", limit="2", cursor=page["next_cursor"]))
    assert ids(rest) == [to_s1["id"]]
    assert {b["allocated_amount"] for b in ok(await listed(kind="service"))["items"]} == {
        "100.0000",
        "290.0000",
    }
    # Moving an allocation off a shipment takes the bill out of its filter.
    ok(await put_allocations(client, ws, to_s1, [to(w.s2, "100")]))
    assert ids(ok(await listed(shipment_id=w.s1["id"]))) == [to_both["id"]]
    detail = ok(await client.get(f"{BILLS}/{to_both['id']}", headers=ws.headers()))
    [order_alloc] = detail["lines"][1]["allocations"]
    assert (order_alloc["subject_type"], order_alloc["sales_order_ref"]) == (
        "sales_order",
        so["ref"],
    )
    for bad in ({"kind": "other"}, {"cost_category": "fuel"}, {"shipment_id": "nope"}):
        assert (await listed(**bad)).status_code == 422


# ---------------------------------------------------------------- AC6


async def test_ac6_goods_bills_are_unchanged(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    m = await masters(client, ws)
    made = await goods_bill(client, ws, m)
    assert (made["kind"], made["match_type"], made["match_status"]) == (
        "goods",
        "three_way",
        "matched",
    )
    assert made["purchase_order_id"] is not None
    assert (made["allocated_amount"], made["unallocated_amount"]) == (None, None)
    [ln] = made["lines"]
    assert (ln["cost_category"], ln["cost_category_label"], ln["tax_amount"]) == (
        None,
        None,
        "0.0000",
    )
    assert ln["allocations"] == []
    assert ln["po_unit"] == "KGM"
    po = await import_po(client, ws, m)
    explicit = await post(
        client,
        BILLS,
        {
            "kind": "goods",
            "purchase_order_id": po["id"],
            "supplier_bill_number": "INV-KIND",
            "bill_date": TODAY.isoformat(),
            "match_type": "two_way",
            "lines": [
                {
                    "purchase_order_line_id": po["lines"][0]["id"],
                    "quantity": "1",
                    "unit_price": "2.5",
                }
            ],
        },
        ws.headers(),
    )
    assert (explicit["kind"], explicit["match_status"]) == ("goods", "matched")
    # `none` stays a service-bill value: goods bills and the settings refuse it.
    assert (
        await client.patch(
            f"{BILLS}/{explicit['id']}",
            json={"match_type": "none"},
            headers=if_match(ws.headers(), explicit["version"]),
        )
    ).status_code == 422
    settings = ok(await client.get(f"{API}/settings/purchasing", headers=ws.headers()))
    put = {**{k: v for k, v in settings.items() if k != "version"}, "default_match_type": "none"}
    assert (
        await client.put(f"{API}/settings/purchasing", json=put, headers=ws.headers())
    ).status_code == 422
    # The database keeps goods bills strict: no purchase order, or a `none` match, is refused.
    with pytest.raises(IntegrityError):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                update(VendorBill)
                .where(VendorBill.id == uuid.UUID(made["id"]))
                .values(purchase_order_id=None)
            )
    with pytest.raises(IntegrityError):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                update(VendorBill)
                .where(VendorBill.id == uuid.UUID(made["id"]))
                .values(match_type="none", match_status="not_applicable")
            )
    with pytest.raises(IntegrityError):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                text("UPDATE vendor_bill_lines SET tax_amount = 1 WHERE vendor_bill_id = :b"),
                {"b": made["id"]},
            )


# ---------------------------------------------------------------- AC7


async def test_ac7_service_bills_hold_settlement_like_goods_bills(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> None:
    made = await service_bill(client, ws, w)
    approved = ok(await move(client, ws, made, "approved", None))
    bill_id = uuid.UUID(made["id"])

    async def settle(settled: str, outstanding: str, status: str) -> None:
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                update(VendorBill)
                .where(VendorBill.id == bill_id)
                .values(settled_amount=settled, outstanding_amount=outstanding, status=status)
            )

    await settle("1000", "2400", "partially_paid")
    read = ok(await client.get(f"{BILLS}/{made['id']}", headers=ws.headers()))
    assert (read["status"], read["status_label"]) == ("partially_paid", "Partly paid")
    assert (read["settled_amount"], read["outstanding_amount"]) == ("1000.0000", "2400.0000")
    listed = ok(
        await client.get(
            BILLS, params={"kind": "service", "status": "partially_paid"}, headers=ws.headers()
        )
    )
    assert ids(listed) == [made["id"]]
    # The paid statuses are set by payments, not moved out of by hand.
    problem(await move(client, ws, approved, "draft", "Wrong amount"), 409, "illegal_transition")
    # An approved bill with money settled against it can't be reopened or cancelled.
    await settle("1000", "2400", "approved")
    problem(await move(client, ws, approved, "draft", "Wrong amount"), 409, "bill_settled")
    problem(await move(client, ws, approved, "cancelled", "Wrong amount"), 409, "bill_settled")

    # The same CHECKs as goods bills.
    for settled, outstanding, status in (
        ("3400.01", "-0.01", "partially_paid"),  # settled_range
        ("1000", "2000", "partially_paid"),  # outstanding_is_balance
        ("3000", "400", "paid"),  # paid_is_settled
    ):
        with pytest.raises(IntegrityError):
            await settle(settled, outstanding, status)
    await settle("3400", "0", "paid")
    paid = ok(await client.get(BILLS, params={"status": "paid"}, headers=ws.headers()))
    assert [(b["id"], b["outstanding_amount"]) for b in paid["items"]] == [(made["id"], "0.0000")]


# ---------------------------------------------------------------- AC8


async def test_ac8_isolation_and_visibility(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, w: World
) -> None:
    theirs = await party(client, other_ws, "Other Buyer Synthetic", ["customer"], "FR")
    their_shipment = await shipment(client, other_ws, theirs)
    their_m = await masters(client, other_ws)
    their_order = await sales_order(client, other_ws, their_m, their_m.sorbitol)

    problem(
        await client.post(
            BILLS,
            json=service_body(w, freight_line(to(their_shipment, "10"))),
            headers=ws.headers(),
        ),
        404,
    )
    problem(
        await client.post(
            BILLS,
            json=service_body(
                w, freight_line({"sales_order_id": their_order["id"], "amount": "10"})
            ),
            headers=ws.headers(),
        ),
        404,
    )
    made = await service_bill(client, ws, w)
    problem(await put_allocations(client, ws, made, [to(their_shipment, "10")]), 404)
    # Another workspace can't see the bill or charge its lines.
    problem(await client.get(f"{BILLS}/{made['id']}", headers=other_ws.headers()), 404)
    problem(await put_allocations(client, ws, made, [], headers=other_ws.headers()), 404)
    assert ids(ok(await client.get(BILLS, headers=other_ws.headers()))) == []
    # RLS on the allocations table, even with SQL.
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        assert (
            await s.execute(text("SELECT count(*) FROM vendor_bill_allocations"))
        ).scalar_one() == 0
        assert (
            await s.execute(text("UPDATE vendor_bill_allocations SET note = 'x' RETURNING id"))
        ).all() == []
    assert await count(ws, VendorBillAllocation) == 2

    # Cost visibility: as for goods bills.
    viewer = await ws.add_member(Role.VIEWER)
    problem(await client.get(BILLS, headers=viewer), 403, "costs_hidden")
    problem(
        await client.get(BILLS, params={"kind": "service"}, headers=viewer), 403, "costs_hidden"
    )
    problem(await client.get(f"{BILLS}/{made['id']}", headers=viewer), 403, "costs_hidden")
    ops = await ws.add_member(Role.OPS)
    assert ok(await client.get(f"{BILLS}/{made['id']}", headers=ops))["kind"] == "service"
    assert (await client.post(BILLS, json=service_body(w), headers=ops)).status_code == 403
    assert (await put_allocations(client, ws, made, [], headers=ops)).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    assert ok(await put_allocations(client, ws, made, [], headers=finance))["version"] == (
        made["version"] + 1
    )
    assert (await post(client, BILLS, service_body(w), finance))["kind"] == "service"
