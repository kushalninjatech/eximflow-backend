"""Forward contract utilisation, rollover and undo over HTTP (ADR 0373, #240): the gain or loss
against spot and the receipt's detail, the 422/409 answers that change nothing, closing, a
rollover that replaces the maturity wake-up, an undo that restores balance and status, the
realised-FX report's separate `forward_gain_loss` (existing figures unchanged), tenant isolation
and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.fx_contract import FxContractUtilisation
from app.models.outbox import Timer
from app.models.task import Task
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.money.support import REALISED_FX, fx_rate
from tests.integration.payments.money_support import allocate, ctx
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    sales_order,
)

FWD = f"{API}/fx-contracts"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def book(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body = {
        "bank_name": "Synthetic Bank",
        "base": "USD",
        "quote": "INR",
        "amount": "100000",
        "rate": "84.25",
        "booked_on": "2026-12-01",
        "maturity_date": "2027-03-31",
        **kw,
    }
    return ok(await client.post(FWD, json=body, headers=ws.headers()), 201)


async def utilise(
    client: httpx.AsyncClient,
    ws: Workspace,
    c: dict[str, Any],
    amount: str,
    spot: str = "83.90",
    *,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{FWD}/{c['id']}/utilise",
        json={"amount": amount, "spot_rate": spot, **kw},
        headers=if_match(headers or ws.headers(), c["version"]),
    )


async def get(client: httpx.AsyncClient, ws: Workspace, c: dict[str, Any]) -> dict[str, Any]:
    return ok(await client.get(f"{FWD}/{c['id']}", headers=ws.headers()))


async def rollover(
    client: httpx.AsyncClient,
    ws: Workspace,
    c: dict[str, Any],
    to_maturity: str = "2027-06-30",
    to_rate: str = "85.10",
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{FWD}/{c['id']}/rollover",
        json={"to_maturity": to_maturity, "to_rate": to_rate},
        headers=if_match(headers or ws.headers(), c["version"]),
    )


async def undo(
    client: httpx.AsyncClient,
    ws: Workspace,
    c: dict[str, Any],
    utilisation_id: str,
    reason: str | None = "Entered twice",
) -> httpx.Response:
    params = {"reason": reason} if reason else None
    return await client.delete(
        f"{FWD}/{c['id']}/utilisations/{utilisation_id}",
        params=params,
        headers=if_match(ws.headers(), c["version"]),
    )


async def count_rows(ws: Workspace, contract_id: str) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(func.count()).where(
            FxContractUtilisation.fx_contract_id == uuid.UUID(contract_id)
        )
        return int((await s.execute(stmt)).scalar_one())


# ---------------------------------------------------------------- AC1


async def test_ac1_utilise_part_against_a_receipt(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await book(client, ws)
    p = await payment(client, ws, "50000")
    r = await utilise(client, ws, c, "40000", payment_id=p["id"], utilised_on="2027-01-15")
    made = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert made["status"] == "partly_utilised"
    assert made["utilised_amount"] == "40000.0000"
    assert made["balance_amount"] == "60000.0000"
    assert made["gain_loss"] == "14000.0000"
    (u,) = made["utilisations"]
    assert (u["amount"], u["spot_rate"], u["gain_loss"], u["payment_id"]) == (
        "40000.0000",
        "83.900000",
        "14000.0000",
        p["id"],
    )
    assert u["utilised_on"] == "2027-01-15"

    detail = ok(await client.get(f"{PAYMENTS}/{p['id']}", headers=ws.headers()))
    assert detail["forward_utilisations"] == [
        {
            "fx_contract_id": c["id"],
            "ref": c["ref"],
            "amount": "40000.0000",
            "rate": "83.900000",
            "quote": c["quote"],
            "gain_loss": "14000.0000",
        }
    ]
    assert c["quote"] == "INR"
    other = await payment(client, ws, "10")
    plain = ok(await client.get(f"{PAYMENTS}/{other['id']}", headers=ws.headers()))
    assert plain["forward_utilisations"] == []

    async with tenant_session(ctx(ws), ws.sessions) as s:
        audit = (
            (await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(c["id"]))))
            .scalars()
            .all()
        )
        events = (
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == uuid.UUID(c["id"]),
                        DomainEvent.type == "fx_contract.utilised",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert any("utilised" in (a.summary or "") for a in audit)
    (event,) = events
    assert "40000" not in str(event.payload)


async def test_a_loss_is_negative(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await book(client, ws)
    made = ok(await utilise(client, ws, c, "10000", "84.60"))
    assert made["gain_loss"] == "-3500.0000"


# ---------------------------------------------------------------- AC2


async def test_ac2_refusals_change_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await book(client, ws)
    p = await payment(client, ws, "50000")
    eur = await payment(client, ws, "50000", currency="EUR")

    r = await utilise(client, ws, c, "100000.01")
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "exceeds_forward_balance"
    r = await utilise(client, ws, c, "100", payment_id=eur["id"])
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "payment_currency_mismatch"
    ok(await utilise(client, ws, c, "30000", payment_id=p["id"]))
    c = await get(client, ws, c)
    r = await utilise(client, ws, c, "20000.01", payment_id=p["id"])
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "exceeds_payment"
    r = await utilise(client, ws, c, "1", payment_id=str(uuid.uuid4()))
    assert r.status_code == 404
    r = await utilise(client, ws, c, "1", utilised_on="2026-11-30")
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "fx_contract_utilise_date"
    # A stale version is refused too.
    r = await client.post(
        f"{FWD}/{c['id']}/utilise",
        json={"amount": "1", "spot_rate": "84"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 412

    after = await get(client, ws, c)
    assert (after["version"], after["balance_amount"]) == (c["version"], "70000.0000")
    assert await count_rows(ws, c["id"]) == 1


# ---------------------------------------------------------------- AC3


async def test_ac3_the_rest_closes_it(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await book(client, ws)
    first = ok(await utilise(client, ws, c, "40000"))
    last = ok(await utilise(client, ws, first, "60000", "84.00"))
    assert last["status"] == "utilised"
    assert last["balance_amount"] == "0.0000"
    assert last["gain_loss"] == "29000.0000"  # 14,000 + 0.25 x 60,000
    r = await utilise(client, ws, last, "1")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "fx_contract_closed"
    assert await count_rows(ws, c["id"]) == 2


# ---------------------------------------------------------------- AC4


async def test_ac4_rollover_replaces_the_maturity_wake_up(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await book(client, ws)
    c = ok(await utilise(client, ws, c, "40000"))
    r = await rollover(client, ws, c)
    rolled = ok(r)
    assert rolled["status"] == "rolled_over"
    assert (rolled["maturity_date"], rolled["rate"]) == ("2027-06-30", "85.100000")
    assert rolled["balance_amount"] == "60000.0000"
    (ro,) = rolled["rollovers"]
    assert (ro["from_maturity"], ro["to_maturity"], ro["from_rate"], ro["to_rate"]) == (
        "2027-03-31",
        "2027-06-30",
        "84.250000",
        "85.100000",
    )
    assert (ro["amount"], ro["rolled_on"]) == ("60000.0000", "2026-12-01")

    async with tenant_session(ctx(ws), ws.sessions) as s:
        timers = (
            (await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(c["id"]))))
            .scalars()
            .all()
        )
    (timer,) = timers
    assert timer.payload == {"maturity_date": "2027-06-30"}
    assert timer.due_at == datetime(2027, 7, 1, tzinfo=UTC)

    # The old date passes: nothing expires. Only the new one can.
    service = TimerDispatchService(ws.sessions)
    old = datetime(2027, 4, 1, 0, 5, tzinfo=UTC)
    with clock.frozen_at(old):
        assert (await service.fire_due(ctx(ws), now=old)).fired == 0
    assert (await get(client, ws, c))["status"] == "rolled_over"
    new = datetime(2027, 7, 1, 0, 5, tzinfo=UTC)
    with clock.frozen_at(new):
        assert (await service.fire_due(ctx(ws), now=new)).fired == 1
    assert (await get(client, ws, c))["status"] == "expired"

    # An expired contract can be rolled again: the fired timer is re-armed.
    expired = await get(client, ws, c)
    again = ok(await rollover(client, ws, expired, "2027-09-30", "86"))
    assert again["status"] == "rolled_over"
    async with tenant_session(ctx(ws), ws.sessions) as s:
        (timer,) = (
            (await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(c["id"]))))
            .scalars()
            .all()
        )
    assert (timer.status, timer.payload) == ("pending", {"maturity_date": "2027-09-30"})


async def test_rollover_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await book(client, ws)
    r = await rollover(client, ws, c, "2027-03-31")
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "rollover_date"
    used = ok(await utilise(client, ws, c, "100000"))
    r = await rollover(client, ws, used)
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "fx_contract_closed"
    assert (await get(client, ws, c))["rollovers"] == []


# ---------------------------------------------------------------- AC5


async def test_ac5_undo_restores_balance_and_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await book(client, ws)
    first = ok(await utilise(client, ws, c, "40000"))
    second = ok(await utilise(client, ws, first, "60000", "84.00"))
    assert second["status"] == "utilised"
    uid = second["utilisations"][1]["id"]

    assert (await undo(client, ws, second, uid, reason=None)).status_code == 422
    r = await undo(client, ws, second, str(uuid.uuid4()))
    assert r.status_code == 404
    back = ok(await undo(client, ws, second, uid, "Entered twice"))
    assert back["status"] == "partly_utilised"
    assert (back["balance_amount"], back["utilised_amount"]) == ("60000.0000", "40000.0000")
    assert back["gain_loss"] == first["gain_loss"]
    assert [u["id"] for u in back["utilisations"]] == [first["utilisations"][0]["id"]]

    done = ok(await undo(client, ws, back, first["utilisations"][0]["id"], "Wrong receipt"))
    assert done["status"] == "booked"
    assert (done["balance_amount"], done["gain_loss"]) == ("100000.0000", "0.0000")
    assert done["utilisations"] == []
    assert await count_rows(ws, c["id"]) == 0

    async with tenant_session(ctx(ws), ws.sessions) as s:
        audits = (
            (await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(c["id"]))))
            .scalars()
            .all()
        )
        types = (
            (
                await s.execute(
                    select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(c["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert sum("Entered twice" in (a.summary or "") for a in audits) == 1
    assert types.count("fx_contract.utilisation_undone") == 2


async def test_undo_is_refused_on_a_cancelled_contract(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = ok(await utilise(client, ws, await book(client, ws), "1000"))
    cancelled = ok(
        await client.post(
            f"{FWD}/{c['id']}/cancel",
            json={"reason": "Order cancelled", "spot_rate": "85"},
            headers=if_match(ws.headers(), c["version"]),
        )
    )
    r = await undo(client, ws, cancelled, c["utilisations"][0]["id"])
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "fx_contract_closed"


# ---------------------------------------------------------------- AC6


async def test_ac6_forward_gain_loss_sits_beside_the_realised_figures(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "83.10", "2026-12-01", source="bank")
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="10000.00", issue_date="2026-12-01")
    p1 = await payment(client, ws, "6000.00", value_date="2026-12-01")
    p2 = await payment(client, ws, "4000.00", value_date="2026-12-01")
    await allocate(client, ws, p1["id"], inv["id"], "6000.00")
    await allocate(client, ws, p2["id"], inv["id"], "4000.00")
    window = {"date_from": "2026-12-01", "date_to": "2026-12-01"}

    async def report(group_by: str | None) -> dict[str, Any]:
        params = {**window, **({"group_by": group_by} if group_by else {})}
        return ok(await client.get(REALISED_FX, params=params, headers=ws.headers()))

    before = await report("payment")
    assert before["forward_gain_loss"] == "0.0000"
    assert all(g["forward_gain_loss"] == "0.0000" for g in before["groups"])

    c = await book(client, ws)
    c = ok(await utilise(client, ws, c, "5000", "83.90", payment_id=p1["id"]))  # +1,750
    c = ok(await utilise(client, ws, c, "4000", "84.60", payment_id=p2["id"]))  # -1,400
    # No receipt: counted in the total by its date, in no group.
    ok(await utilise(client, ws, c, "1000", "84.00", utilised_on="2026-12-01"))  # +250
    # A contract quoted in another currency is never added to the workspace's base figure.
    c2 = await book(client, ws, quote="EUR")
    ok(await utilise(client, ws, c2, "1000", "0.90", payment_id=p1["id"]))

    by_payment = await report("payment")
    gains = {g["key"]: g["forward_gain_loss"] for g in by_payment["groups"]}
    assert gains == {p1["id"]: "1750.0000", p2["id"]: "-1400.0000"}
    # The total is every forward gain in the window; the groups are allocation-based.
    assert by_payment["forward_gain_loss"] == "600.0000"
    by_invoice = await report("invoice")
    assert [g["forward_gain_loss"] for g in by_invoice["groups"]] == ["350.0000"]
    by_month = await report("month")
    assert [g["forward_gain_loss"] for g in by_month["groups"]] == ["350.0000"]
    plain = await report(None)
    assert plain["forward_gain_loss"] == "600.0000"
    outside = ok(
        await client.get(
            REALISED_FX,
            params={"date_from": "2026-11-01", "date_to": "2026-11-30"},
            headers=ws.headers(),
        )
    )
    assert outside["forward_gain_loss"] == "0.0000"

    # The realised figures are exactly what they were.
    assert by_payment["totals"] == before["totals"]
    assert [(g["key"], g["totals"]) for g in by_payment["groups"]] == [
        (g["key"], g["totals"]) for g in before["groups"]
    ]
    inv_detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    assert inv_detail["realised_fx"]["totals"]["count"] == 2


async def test_a_receipt_split_over_two_customers_shares_its_forward_gain(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "83.10", "2026-12-01", source="bank")
    cust_a, cust_b = await customer(client, ws), await customer(client, ws)
    inv_a = await invoice(
        client,
        ws,
        (await sales_order(client, ws, cust_a))["id"],
        amount="6000.00",
        issue_date="2026-12-01",
    )
    inv_b = await invoice(
        client,
        ws,
        (await sales_order(client, ws, cust_b))["id"],
        amount="4000.00",
        issue_date="2026-12-01",
    )
    p = await payment(client, ws, "10000.00", value_date="2026-12-01")
    lines = [
        {"invoice_id": inv_a["id"], "amount": "6000.00", "bank_charges": "0"},
        {"invoice_id": inv_b["id"], "amount": "4000.00", "bank_charges": "0"},
    ]
    ok(
        await client.post(
            f"{PAYMENTS}/{p['id']}/allocate", json={"lines": lines}, headers=ws.headers()
        )
    )
    c = await book(client, ws)
    ok(await utilise(client, ws, c, "10000", "83.90", payment_id=p["id"]))  # +3,500
    window = {"date_from": "2026-12-01", "date_to": "2026-12-01", "group_by": "customer"}
    both = ok(await client.get(REALISED_FX, params=window, headers=ws.headers()))
    assert {g["key"]: g["forward_gain_loss"] for g in both["groups"]} == {
        cust_a: "2100.0000",
        cust_b: "1400.0000",
    }
    only_a = ok(
        await client.get(
            REALISED_FX, params={**window, "customer_id": cust_a}, headers=ws.headers()
        )
    )
    assert {g["key"]: g["forward_gain_loss"] for g in only_a["groups"]} == {cust_a: "2100.0000"}
    # The total does not depend on the filter.
    assert only_a["forward_gain_loss"] == "3500.0000"


# ---------------------------------------------------------------- expiry after a rollover


async def test_a_second_expiry_after_a_rollover_opens_a_new_task(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await book(client, ws)
    service = TimerDispatchService(ws.sessions)

    async def tasks() -> list[Task]:
        async with tenant_session(ctx(ws), ws.sessions) as s:
            rows = await s.execute(select(Task).where(Task.record_id == uuid.UUID(c["id"])))
            return list(rows.scalars().all())

    first = datetime(2027, 4, 1, 0, 5, tzinfo=UTC)
    with clock.frozen_at(first):
        assert (await service.fire_due(ctx(ws), now=first)).fired == 1
    (task,) = await tasks()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = await s.get(Task, task.id)
        assert row is not None
        row.status = "done"
    expired = await get(client, ws, c)
    assert expired["status"] == "expired"
    ok(await rollover(client, ws, expired, "2027-06-30", "85"))
    second = datetime(2027, 7, 1, 0, 5, tzinfo=UTC)
    with clock.frozen_at(second):
        assert (await service.fire_due(ctx(ws), now=second)).fired == 1
    assert (await get(client, ws, c))["status"] == "expired"
    rows = await tasks()
    assert sorted(t.status for t in rows) == ["done", "open"]
    assert len({t.dedupe_key for t in rows}) == 2


async def test_undo_works_on_an_expired_contract_and_keeps_it_expired(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = ok(await utilise(client, ws, await book(client, ws), "40000"))
    at = datetime(2027, 4, 1, 0, 5, tzinfo=UTC)
    with clock.frozen_at(at):
        assert (await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)).fired == 1
    expired = await get(client, ws, c)
    assert expired["status"] == "expired"
    back = ok(await undo(client, ws, expired, c["utilisations"][0]["id"]))
    assert back["status"] == "expired"
    assert (back["balance_amount"], back["gain_loss"]) == ("100000.0000", "0.0000")


# ---------------------------------------------------------------- AC7


async def test_ac7_other_tenants_get_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    c = await book(client, ws)
    r = await utilise(client, other_ws, c, "1")
    assert r.status_code == 404
    assert (await rollover(client, other_ws, c)).status_code == 404
    assert (await undo(client, other_ws, c, str(uuid.uuid4()))).status_code == 404
    foreign = await payment(client, other_ws, "5000", headers=other_ws.headers())
    r = await utilise(client, ws, c, "1", payment_id=foreign["id"])
    assert r.status_code == 404
    assert await count_rows(ws, c["id"]) == 0


async def test_ac7_writing_needs_finance_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = ok(await utilise(client, ws, await book(client, ws), "1000"))
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await utilise(client, ws, c, "1", headers=ops)).status_code == 403
    assert (await rollover(client, ws, c, headers=ops)).status_code == 403
    r = await client.delete(
        f"{FWD}/{c['id']}/utilisations/{c['utilisations'][0]['id']}",
        params={"reason": "x"},
        headers=if_match(ops, c["version"]),
    )
    assert r.status_code == 403
    assert (await get(client, ws, c))["utilised_amount"] == "1000.0000"
