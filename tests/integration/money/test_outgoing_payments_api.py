"""Payments out over HTTP (ADR 0122): numbered drafts, recording and cancelling, edits of drafts
and of recorded payments, purchase-order guards, cost visibility (403 `costs_hidden`), If-Match,
idempotency, the record framework, and no amounts in events. Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.money.support import OUTGOING, outgoing, purchase_order, supplier
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, customer, if_match, ok


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_a_supplier_advance_is_drafted_recorded_and_numbered(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    po = await purchase_order(client, ws, sup)
    draft = await outgoing(
        client,
        ws,
        sup,
        "2850.00",
        kind="advance",
        purchase_order_id=po["id"],
        bank_reference="UTR1",
    )
    assert draft["ref"].startswith("OP/")
    assert (draft["status"], draft["kind"], draft["purchase_order_ref"], draft["payee_name"]) == (
        "drafted",
        "advance",
        po["ref"],
        draft["payee_name"],
    )
    assert draft["recorded_at"] is None
    url = f"{OUTGOING}/{draft['id']}/transitions"
    assert (
        await client.post(url, json={"to": "recorded"}, headers=ws.headers())
    ).status_code == 428
    recorded = ok(
        await client.post(
            url, json={"to": "recorded"}, headers=if_match(ws.headers(), draft["version"])
        )
    )
    assert (recorded["status"], recorded["version"]) == ("recorded", draft["version"] + 1)
    assert recorded["recorded_at"] is not None
    second = await outgoing(client, ws, sup, "100.00", record=True)
    assert second["status"] == "recorded"
    assert second["ref"] != draft["ref"]
    listed = ok(
        await client.get(OUTGOING, params={"purchase_order_id": po["id"]}, headers=ws.headers())
    )
    assert [p["id"] for p in listed["items"]] == [draft["id"]]
    by_status = ok(await client.get(OUTGOING, params={"status": "recorded"}, headers=ws.headers()))
    assert {p["id"] for p in by_status["items"]} == {draft["id"], second["id"]}
    kinds = ok(await client.get(OUTGOING, params={"kind": "advance"}, headers=ws.headers()))
    assert [p["id"] for p in kinds["items"]] == [draft["id"]]


async def test_transitions_follow_the_record_only_machine(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    p = await outgoing(client, ws, sup, "10.00", record=True)
    url = f"{OUTGOING}/{p['id']}/transitions"
    r = await client.post(
        url, json={"to": "recorded"}, headers=if_match(ws.headers(), p["version"])
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "illegal_transition"
    r = await client.post(
        url, json={"to": "cancelled"}, headers=if_match(ws.headers(), p["version"])
    )
    assert r.status_code == 422  # a reason is required
    cancelled = ok(
        await client.post(
            url,
            json={"to": "cancelled", "reason": "Bank returned the transfer"},
            headers=if_match(ws.headers(), p["version"]),
        )
    )
    assert (cancelled["status"], cancelled["cancel_reason"]) == (
        "cancelled",
        "Bank returned the transfer",
    )
    r = await client.patch(
        f"{OUTGOING}/{p['id']}",
        json={"notes": "late"},
        headers=if_match(ws.headers(), cancelled["version"]),
    )
    assert r.json()["details"]["code"] == "outgoing_payment_cancelled"
    r = await client.post(
        url, json={"to": "recorded"}, headers=if_match(ws.headers(), cancelled["version"])
    )
    assert r.status_code == 409


async def test_a_draft_is_edited_and_a_recorded_one_takes_only_notes_and_references(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    p = await outgoing(client, ws, sup, "10.00")
    url = f"{OUTGOING}/{p['id']}"
    edited = ok(
        await client.patch(
            url,
            json={"amount": "12.50", "method": "cheque"},
            headers=if_match(ws.headers(), p["version"]),
        )
    )
    assert (edited["amount"], edited["method"], edited["version"]) == ("12.5000", "cheque", 2)
    r = await client.patch(url, json={"amount": "1.00"}, headers=if_match(ws.headers(), 1))
    assert r.status_code == 412
    same = ok(await client.patch(url, json={"amount": "12.50"}, headers=if_match(ws.headers(), 2)))
    assert same["version"] == 2  # nothing changed, nothing written
    recorded = ok(
        await client.post(
            f"{url}/transitions", json={"to": "recorded"}, headers=if_match(ws.headers(), 2)
        )
    )
    r = await client.patch(
        url, json={"amount": "13.00"}, headers=if_match(ws.headers(), recorded["version"])
    )
    assert r.json()["details"]["code"] == "outgoing_payment_locked"
    noted = ok(
        await client.patch(
            url,
            json={
                "notes": "Debit advice filed",
                "bank_reference": "UTR-9",
                "bill_reference": "B-1",
            },
            headers=if_match(ws.headers(), recorded["version"]),
        )
    )
    assert (noted["notes"], noted["bank_reference"], noted["bill_reference"]) == (
        "Debit advice filed",
        "UTR-9",
        "B-1",
    )
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "outgoing_payment", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert len(history["items"]) >= 4


async def test_purchase_order_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    sup = await supplier(client, ws)
    other = await supplier(client, ws)
    po = await purchase_order(client, ws, sup)  # USD 9,500.00
    draft_po = await purchase_order(client, ws, sup, status="draft")
    r = await outgoing(client, ws, sup, "1.00", purchase_order_id=draft_po["id"], code=409)
    assert r["details"]["code"] == "purchase_order_not_issued"
    r = await outgoing(client, ws, other, "1.00", purchase_order_id=po["id"], code=409)
    assert r["details"]["code"] == "payee_not_supplier"
    await outgoing(client, ws, sup, "9000.00", purchase_order_id=po["id"])
    r = await outgoing(client, ws, sup, "500.01", purchase_order_id=po["id"], code=409)
    assert r["details"]["code"] == "exceeds_purchase_order"
    assert "500.00" in r["detail"]
    # Another currency isn't capped: no rate is assumed.
    await outgoing(client, ws, sup, "50000.00", currency="INR", purchase_order_id=po["id"])
    r = await outgoing(
        client, ws, sup, "1", purchase_order_id="00000000-0000-7000-8000-000000000000", code=422
    )
    assert r["details"]["code"] == "purchase_order_not_found"


async def test_payee_amount_and_conversion_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    sup = await supplier(client, ws)
    buyer = await customer(client, ws)
    r = await outgoing(client, ws, buyer, "1.00", code=422)
    assert r["details"]["code"] == "payee_role"
    r = await outgoing(client, ws, sup, "1.001", code=422)
    assert r["details"]["code"] == "amount_precision"
    r = await outgoing(client, ws, sup, "1.00", converted_amount="83.00", code=422)
    assert r["details"]["code"] == "fx_incomplete"
    r = await outgoing(
        client,
        ws,
        sup,
        "100.00",
        converted_amount="8400.00",
        converted_currency="INR",
        fx_rate="83.00",
        fx_rate_date="2026-11-28",
        code=422,
    )
    assert r["details"]["code"] == "fx_inconsistent"
    ok_ = await outgoing(
        client,
        ws,
        sup,
        "100.00",
        converted_amount="8300.00",
        converted_currency="INR",
        fx_rate="83.00",
        fx_rate_date="2026-11-28",
    )
    assert (ok_["converted_amount"], ok_["fx_rate"]) == ("8300.0000", "83.00000000")
    r = await client.post(
        OUTGOING,
        json={
            "payee_party_id": sup,
            "amount": 1.5,
            "currency": "USD",
            "payment_date": "2026-11-28",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 422


async def test_idempotent_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    sup = await supplier(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": "synthetic-op-1"}
    first = await outgoing(client, ws, sup, "75.00", headers=headers)
    again = await outgoing(client, ws, sup, "75.00", headers=headers)
    assert again["id"] == first["id"]
    listed = ok(await client.get(OUTGOING, headers=ws.headers()))
    assert len(listed["items"]) == 1


async def test_costs_are_hidden_from_roles_that_may_not_see_them(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    p = await outgoing(client, ws, sup, "75.00")
    viewer = await ws.add_member(Role.VIEWER)
    ops = await ws.add_member(Role.OPERATIONS)
    for url in (OUTGOING, f"{OUTGOING}/{p['id']}"):
        r = await client.get(url, headers=viewer)
        assert r.status_code == 403
        assert r.json()["details"]["code"] == "costs_hidden"
    # Operations run trade (they see costs) but don't record money.
    assert ok(await client.get(f"{OUTGOING}/{p['id']}", headers=ops))["amount"] == "75.0000"
    r = await client.post(
        OUTGOING,
        json={
            "payee_party_id": sup,
            "amount": "1",
            "currency": "USD",
            "payment_date": "2026-11-28",
        },
        headers=ops,
    )
    assert r.status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    await outgoing(client, ws, sup, "1.00", headers=finance)


async def test_events_carry_no_amounts_and_the_record_takes_comments(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    p = await outgoing(client, ws, sup, "4321.00", record=True)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        payloads = (
            (
                await s.execute(
                    text("SELECT payload::text FROM domain_events WHERE subject_id = :id"),
                    {"id": p["id"]},
                )
            )
            .scalars()
            .all()
        )
    assert len(payloads) == 2
    assert all("4321" not in payload for payload in payloads)
    made = ok(
        await client.post(
            f"{API}/comments",
            json={"subject_type": "outgoing_payment", "subject_id": p["id"], "body": "Checked"},
            headers=ws.headers(),
        ),
        201,
    )
    assert made["subject_type"] == "outgoing_payment"


async def test_another_workspace_sees_none_of_it(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    p = await outgoing(client, ws, sup, "5.00")
    oh = other_ws.headers()
    assert (await client.get(f"{OUTGOING}/{p['id']}", headers=oh)).status_code == 404
    assert ok(await client.get(OUTGOING, headers=oh))["items"] == []
    r = await client.patch(f"{OUTGOING}/{p['id']}", json={"notes": "x"}, headers=if_match(oh, 1))
    assert r.status_code == 404
    # A payee of another workspace is not a payee here.
    r = await outgoing(client, other_ws, sup, "5.00", code=422)
    assert r["details"]["code"] == "payee_not_found"
