"""Scrip sales over HTTP (#868, INC-03): a transfer records buyer, due date and payment status;
money received is matched to bank receipts; the unpaid-sales list and the register report;
permissions, tenant and entity isolation. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.payments import PaymentReceived
from app.models.scrip import Scrip, ScripMovement
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.masters.support import dubai_entity
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import (
    API,
    NOW,
    PAYMENTS,
    if_match,
    ok,
    party,
    payment,
)

SCRIPS = f"{API}/scrips"


def body(**kw: Any) -> dict[str, Any]:
    return {
        "number": f"RODTEP-2026-SYN-{uuid.uuid4().hex[:5].upper()}",
        "programme_code": "RODTEP",
        "currency": "INR",
        "face_value": "125000",
        "issued_on": "2026-11-20",
        **kw,
    }


async def record(
    client: httpx.AsyncClient,
    ws: Workspace,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    return ok(await client.post(SCRIPS, json=body(**kw), headers=headers or ws.headers()), code)


async def utilise(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    amount: str,
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{SCRIPS}/{s['id']}/utilise",
        json={"amount": amount, "reference": "BOE-7654321", **kw},
        headers=if_match(headers or ws.headers(), version or s["version"]),
    )


async def transfer(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    amount: str,
    price: str,
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{SCRIPS}/{s['id']}/transfer",
        json={"amount": amount, "counterparty": "Synthetic Imports LLP", "price": price, **kw},
        headers=if_match(headers or ws.headers(), version or s["version"]),
    )


async def reverse(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    movement_id: str,
    reason: str | None = "Entered against the wrong scrip",
    *,
    version: int | None = None,
) -> httpx.Response:
    params = {"reason": reason} if reason is not None else None
    return await client.delete(
        f"{SCRIPS}/{s['id']}/movements/{movement_id}",
        params=params,
        headers=if_match(ws.headers(), version or s["version"]),
    )


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def _events(ws: Workspace, scrip_id: str, type_: str | None = None) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(scrip_id))
        if type_ is not None:
            stmt = stmt.where(DomainEvent.type == type_)
        return list((await s.execute(stmt.order_by(DomainEvent.created_at))).scalars().all())


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def buyer(client: httpx.AsyncClient, ws: Workspace) -> str:
    return await party(client, ws, "Synthetic Imports LLP", ["customer"], contact=False)


async def sell(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    amount: str = "125000",
    price: str = "122500",
    **kw: Any,
) -> dict[str, Any]:
    return ok(await transfer(client, ws, s, amount, price, **kw))


async def receive(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    amount: str,
    *,
    movement: int = 0,
    version: int | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    mid = s["movements"][movement]["id"]
    return await client.post(
        f"{SCRIPS}/{s['id']}/movements/{mid}/receipts",
        json={"amount": amount, **kw},
        headers=if_match(headers or ws.headers(), version or s["version"]),
    )


async def unreceive(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    receipt_id: str,
    reason: str | None = "Wrong sale",
) -> httpx.Response:
    mid = s["movements"][0]["id"]
    return await client.delete(
        f"{SCRIPS}/{s['id']}/movements/{mid}/receipts/{receipt_id}",
        params={"reason": reason} if reason else None,
        headers=if_match(ws.headers(), s["version"]),
    )


async def get_payment(client: httpx.AsyncClient, ws: Workspace, pid: str) -> dict[str, Any]:
    return ok(await client.get(f"{PAYMENTS}/{pid}", headers=ws.headers()))


async def test_ac1_sale_records_buyer_price_discount_and_due_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws)
    buyer_id = await buyer(client, ws)
    sold = await sell(client, ws, made, buyer_party_id=buyer_id, payment_due_on="2026-12-10")
    m = sold["movements"][0]
    assert (m["discount"], m["discount_pct"]) == ("2500.0000", "2.00")
    assert m["buyer_party_id"] == buyer_id
    assert m["payment_due_on"] == "2026-12-10"
    assert (m["payment_status"], m["payment_status_label"]) == ("unpaid", "Not paid")
    assert (m["received_amount"], m["outstanding_amount"]) == ("0.0000", "122500.0000")
    assert m["receipts"] == []
    assert sold["sale_outstanding"] == "122500.0000"

    # Defaults: due on the sale date; a price of 0 is paid at once; old calls still work.
    other = await record(client, ws)
    plain = await sell(client, ws, other, "1000", "900")
    assert plain["movements"][0]["payment_due_on"] == "2026-12-01"
    assert plain["movements"][0]["buyer_party_id"] is None
    kinds = [e.type for e in await _events(ws, other["id"])]
    assert kinds == ["scrip.created", "scrip.transferred"]
    free = await record(client, ws)
    gift = await sell(client, ws, free, "1000", "0")
    assert gift["movements"][0]["payment_status"] == "paid"
    assert gift["sale_outstanding"] == "0.0000"

    third = await record(client, ws)
    r = await transfer(client, ws, third, "1", "1", payment_due_on="2026-11-30")
    assert (r.status_code, code(r)) == (422, "payment_due_before_sale")
    r = await transfer(client, ws, third, "1", "1", buyer_party_id=str(uuid.uuid4()))
    assert (r.status_code, code(r)) == (422, "party_not_found")
    used = ok(await utilise(client, ws, third, "10"))
    assert used["movements"][0]["payment_status"] is None
    assert used["movements"][0]["receipts"] == []


async def test_ac2_receipts_match_bank_receipts_and_close_the_sale(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws)
    sold = await sell(client, ws, made, payment_due_on="2026-12-10")
    bank = await payment(client, ws, "100000", currency="INR")
    r = await receive(client, ws, sold, "60000", payment_id=bank["id"], reference="UTR-SYN-0001")
    part = ok(r)
    m = part["movements"][0]
    assert (m["payment_status"], m["received_amount"], m["outstanding_amount"]) == (
        "part_paid",
        "60000.0000",
        "62500.0000",
    )
    assert part["version"] == sold["version"] + 1
    assert part["sale_outstanding"] == "62500.0000"
    assert m["receipts"][0]["reference"] == "UTR-SYN-0001"
    got = await get_payment(client, ws, bank["id"])
    assert (got["allocated_amount"], got["status"]) == ("60000.0000", "partially_allocated")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.subject_id.in_([uuid.UUID(made["id"]), uuid.UUID(bank["id"])]),
                        AuditLog.summary.ilike("%scrip%"),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert sorted(
        a.subject_type for a in rows if "received" in a.summary or "used" in a.summary
    ) == [
        "payment",
        "scrip",
    ]
    events = await _events(ws, made["id"], "scrip.sale_payment_recorded")
    assert len(events) == 1
    assert not any(k in events[0].payload for k in ("amount", "price", "received_amount"))

    done = ok(await receive(client, ws, part, "62500"))
    assert done["movements"][0]["payment_status"] == "paid"
    assert done["movements"][0]["outstanding_amount"] == "0.0000"

    # Errors, on a fresh sale.
    s2 = await sell(client, ws, await record(client, ws), "1000", "1000")
    r = await receive(client, ws, s2, "1001")
    assert (r.status_code, code(r)) == (422, "exceeds_sale_outstanding")
    small = await payment(client, ws, "100", currency="INR")
    r = await receive(client, ws, s2, "200", payment_id=small["id"])
    assert (r.status_code, code(r)) == (422, "exceeds_payment_available")
    usd = await payment(client, ws, "5000", currency="USD")
    r = await receive(client, ws, s2, "10", payment_id=usd["id"])
    assert (r.status_code, code(r)) == (422, "payment_currency_mismatch")
    r = await receive(client, ws, s2, "10", payment_id=str(uuid.uuid4()))
    assert (r.status_code, code(r)) == (422, "payment_not_found")
    r = await receive(client, ws, s2, "10", received_on="2026-12-02")
    assert (r.status_code, code(r)) == (422, "receipt_date_future")
    used = await record(client, ws)
    used = ok(await utilise(client, ws, used, "10"))
    r = await receive(client, ws, used, "1")
    assert (r.status_code, code(r)) == (422, "not_a_sale")
    r = await receive(client, ws, s2, "10", version=s2["version"] + 5)
    assert r.status_code == 412
    mid = s2["movements"][0]["id"]
    r = await client.post(
        f"{SCRIPS}/{s2['id']}/movements/{mid}/receipts",
        json={"amount": "10"},
        headers=ws.headers(),
    )
    assert r.status_code == 428


async def test_ac3_reversals_restore_the_sale_and_the_bank_receipt(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws)
    sold = await sell(client, ws, made, payment_due_on="2026-12-10")
    bank = await payment(client, ws, "100000", currency="INR")
    first = ok(await receive(client, ws, sold, "60000", payment_id=bank["id"]))
    second = ok(await receive(client, ws, first, "62500"))
    first_id = second["movements"][0]["receipts"][0]["id"]
    # A sale with live receipts can't be reversed.
    r = await reverse(client, ws, second, second["movements"][0]["id"])
    assert (r.status_code, code(r)) == (409, "scrip_sale_has_receipts")
    back = ok(await unreceive(client, ws, second, first_id))
    m = back["movements"][0]
    assert (m["payment_status"], m["received_amount"]) == ("part_paid", "62500.0000")
    assert m["receipts"][0]["reversed_at"] is not None
    assert m["receipts"][0]["reversal_reason"] == "Wrong sale"
    got = await get_payment(client, ws, bank["id"])
    assert (got["allocated_amount"], got["status"]) == ("0.0000", "unallocated")
    assert len(await _events(ws, made["id"], "scrip.sale_payment_reversed")) == 1
    r = await unreceive(client, ws, back, first_id)
    assert (r.status_code, code(r)) == (409, "receipt_reversed")
    live_id = m["receipts"][1]["id"]
    empty = ok(await unreceive(client, ws, back, live_id))
    assert empty["movements"][0]["payment_status"] == "unpaid"
    ok(await reverse(client, ws, empty, empty["movements"][0]["id"]))


async def test_ac4_unpaid_sales_and_the_register_report(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await record(client, ws, issued_on="2026-11-01")
    b = await record(client, ws, issued_on="2026-11-02")
    c = await record(client, ws, programme_code="ROSCTL", issued_on="2026-11-03")
    # Expired with its whole balance: lapsed, and no sales.
    lapsed = await record(client, ws, issued_on="2026-11-04", expires_on="2026-11-30")
    assert lapsed["status"] == "expired"
    a = await sell(client, ws, a, "50000", "49000", on="2026-11-20", payment_due_on="2026-11-25")
    a = ok(await utilise(client, ws, a, "25000"))
    b = await sell(client, ws, b, "50000", "48000", payment_due_on="2026-12-20")
    b = ok(await receive(client, ws, b, "20000"))
    c = await sell(client, ws, c, "125000", "125000")
    c = ok(await receive(client, ws, c, "125000"))
    listed = ok(
        await client.get(
            f"{SCRIPS}/sales",
            params=[("payment_status", "unpaid"), ("payment_status", "part_paid")],
            headers=ws.headers(),
        )
    )
    items = listed["items"]
    assert [i["payment_status"] for i in items] == ["unpaid", "part_paid"]
    assert [i["days_overdue"] for i in items] == [6, None]
    assert items[0]["outstanding_amount"] == "49000.0000"
    paged = ok(await client.get(f"{SCRIPS}/sales", params={"limit": 1}, headers=ws.headers()))
    assert len(paged["items"]) == 1
    assert paged["next_cursor"]
    rest = ok(
        await client.get(
            f"{SCRIPS}/sales",
            params={"limit": 5, "cursor": paged["next_cursor"]},
            headers=ws.headers(),
        )
    )
    assert len(rest["items"]) == 2

    summary = ok(await client.get(f"{SCRIPS}/summary", headers=ws.headers()))
    lines = {x["programme_code"]: x for x in summary["lines"]}
    assert list(lines) == ["RODTEP", "ROSCTL"]
    rod = lines["RODTEP"]
    assert (rod["scrip_count"], rod["issued"], rod["used"], rod["sold"]) == (
        3,
        "375000.0000",
        "25000.0000",
        "100000.0000",
    )
    assert (rod["lapsed"], rod["balance"]) == ("125000.0000", "125000.0000")
    assert (rod["sale_price"], rod["discount"], rod["average_discount_pct"]) == (
        "97000.0000",
        "3000.0000",
        "3.00",
    )
    assert (rod["received"], rod["outstanding"], rod["open_sales_count"]) == (
        "20000.0000",
        "77000.0000",
        2,
    )
    for line in summary["lines"]:
        total = sum(float(line[k]) for k in ("used", "sold", "lapsed", "balance"))
        assert float(line["issued"]) == total
    assert lines["ROSCTL"]["average_discount_pct"] == "0.00"
    # A programme with no sales: the average is null, and the whole scrip lapsed.
    window = ok(
        await client.get(
            f"{SCRIPS}/summary",
            params={"issued_from": "2026-11-04", "issued_to": "2026-11-04"},
            headers=ws.headers(),
        )
    )
    (nosale,) = window["lines"]
    assert nosale["average_discount_pct"] is None
    assert (nosale["sales_count"], nosale["lapsed"], nosale["issued"]) == (
        0,
        "125000.0000",
        "125000.0000",
    )
    only = ok(
        await client.get(
            f"{SCRIPS}/summary",
            params={"programme_code": "rosctl", "issued_from": "2026-11-03"},
            headers=ws.headers(),
        )
    )
    assert [x["programme_code"] for x in only["lines"]] == ["ROSCTL"]
    none = ok(
        await client.get(
            f"{SCRIPS}/summary", params={"issued_to": "2026-10-01"}, headers=ws.headers()
        )
    )
    assert none["lines"] == []


async def test_ac5_permissions_tenant_and_entity_scope(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    make_workspace: WorkspaceFactory,
) -> None:
    made = await record(client, ws)
    sold = await sell(client, ws, made)
    bank = await payment(client, ws, "1000", currency="INR")
    ops = await ws.add_member(Role.OPERATIONS)
    for path in ("sales", "summary"):
        assert (await client.get(f"{SCRIPS}/{path}", headers=ops)).status_code == 403
    viewer = await ws.add_member(Role.VIEWER)
    r = await receive(client, ws, sold, "10", headers=viewer)
    assert r.status_code == 403
    mine = ok(await receive(client, ws, sold, "10"))
    rid = mine["movements"][0]["receipts"][0]["id"]
    r = await client.delete(
        f"{SCRIPS}/{made['id']}/movements/{mine['movements'][0]['id']}/receipts/{rid}",
        params={"reason": "x"},
        headers=if_match(viewer, mine["version"]),
    )
    assert r.status_code == 403
    # Tenant B sees nothing and can't write.
    theirs = other_ws.headers()
    assert ok(await client.get(f"{SCRIPS}/sales", headers=theirs))["items"] == []
    assert ok(await client.get(f"{SCRIPS}/summary", headers=theirs))["lines"] == []
    r = await receive(client, other_ws, mine, "10")
    assert r.status_code == 404
    # Tenant B (also IN) names tenant A's payment on its own sale.
    india = await make_workspace(country="IN", currency="INR")
    b_sale = await sell(client, india, await record(client, india), "1000", "1000")
    r = await receive(client, india, b_sale, "10", payment_id=bank["id"])
    assert (r.status_code, code(r)) == (422, "payment_not_found")
    # A finance member limited to another entity names an entity-scoped receipt: 403.
    dxb = await dubai_entity(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    me = ok(await client.get(f"{API}/me", headers=finance))
    members = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    member = next(m for m in members if m["user_id"] == me["user_id"])
    ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    fresh = await sell(client, ws, await record(client, ws), "1000", "1000")
    r = await receive(client, ws, fresh, "10", payment_id=bank["id"], headers=finance)
    assert (r.status_code, code(r)) == (403, "entity_forbidden")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = (await s.execute(select(ScripMovement.id, ScripMovement.received_amount))).all()
        by_id = {str(r[0]): r[1] for r in rows}
        assert by_id[fresh["movements"][0]["id"]] == 0
        assert by_id[mine["movements"][0]["id"]] == 10
        assert len(by_id) == 2
        stored = (
            await s.execute(select(Scrip.version).where(Scrip.id == uuid.UUID(fresh["id"])))
        ).scalar_one()
        assert stored == fresh["version"]
        assert (await s.execute(select(PaymentReceived.allocated_amount))).scalar_one() == 10
