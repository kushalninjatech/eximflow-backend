"""Quotation versions, the margin-floor gate and its approval, and buyer responses (QUO-05/07/08,
ADR 0087), over HTTP with real roles, approval limits and FX rates."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    Master,
    create_quotation,
    if_match,
    line,
    master,
    sent_quotation,
    transition,
)
from tests.integration.sales.support import ok, problem, record_rate, set_limits, thin_quotation


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


async def _margin(
    client: httpx.AsyncClient, headers: dict[str, str], q: dict[str, Any], decision: str, **kw: Any
) -> httpx.Response:
    return await client.post(
        f"{QT}/{q['id']}/margin-approval", json={"decision": decision, **kw}, headers=headers
    )


# ---------------------------------------------------------------- versions (QUO-05)


async def test_versions_list_the_revision_chain(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    v1 = await sent_quotation(
        client, ws, m.customer, [line(m.acetone, unit_cost="0.5", supplier_id=m.supplier)]
    )
    v2 = await ok(
        await client.post(
            f"{QT}/{v1['id']}/revise", json={"reason": "Freight went up"}, headers=ws.headers()
        ),
        201,
    )
    versions = await ok(await client.get(f"{QT}/{v2['id']}/versions", headers=ws.headers()))
    assert versions["ref"] == v1["ref"]
    rows = versions["versions"]
    assert [(r["revision"], r["status"], r["requested"]) for r in rows] == [
        (1, "superseded", False),
        (2, "draft", True),
    ]
    assert rows[1]["revision_reason"] == "Freight went up"
    assert rows[1]["supersedes_id"] == v1["id"]
    assert rows[0]["status_label"] == "Superseded"
    assert rows[0]["line_count"] == 1
    assert rows[0]["margin_pct"] is not None
    viewer = await ws.add_member(Role.VIEWER)
    hidden = await ok(await client.get(f"{QT}/{v1['id']}/versions", headers=viewer))
    assert all(r["margin_pct"] is None and r["costs_visible"] is False for r in hidden["versions"])


async def test_versions_of_another_workspace_are_not_found(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    q = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    problem(await client.get(f"{QT}/{q['id']}/versions", headers=other_ws.headers()), 404)


# ---------------------------------------------------------------- margin approval (QUO-07)


async def test_below_the_floor_needs_an_approver_within_their_limit(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(
        client,
        ws,
        floor="10",
        role_limits=[
            {"role": "finance", "amount": "50000", "currency": "USD"},
            {"role": "sales", "amount": "100", "currency": "USD"},
        ],
    )
    q = await thin_quotation(client, ws, m)
    assert q["margin_approval"]["below_floor"] is True
    assert q["margin_approval"]["required"] is True
    assert q["margin_approval"]["floor_pct"] == "10.0000"
    body = problem(
        await transition(client, ws, f"{QT}/{q['id']}", "sent"), 409, "below_margin_floor"
    )
    assert body["details"]["approval_status"] is None

    seller = await ws.add_member(Role.SALES)
    finance = await ws.add_member(Role.FINANCE)
    requested = await ok(await _margin(client, seller, q, "requested", note="Strategic account"))
    assert requested["margin_approval"]["status"] == "requested"
    assert requested["margin_approval"]["label"] == "Approval requested"
    still = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    problem(still, 409, "below_margin_floor")

    # The requester can't approve their own request; a small limit isn't enough; no limit is no.
    problem(await _margin(client, seller, q, "approved"), 403, "margin_self")
    other_seller = await ws.add_member(Role.SALES)
    problem(await _margin(client, other_seller, q, "approved"), 403, "above_approval_limit")
    buyer = await ws.add_member(Role.PURCHASING)
    problem(await _margin(client, buyer, q, "approved"), 403, "margin_no_limit")
    viewer = await ws.add_member(Role.VIEWER)
    problem(await _margin(client, viewer, q, "approved"), 403)

    notes = await ok(await client.get("/api/v1/notifications", headers=finance))
    assert any(
        n["subject_type"] == "quotation" and n["subject_id"] == q["id"] for n in notes["items"]
    )
    approved = await ok(await _margin(client, finance, q, "approved", note="OK this once"))
    gate = approved["margin_approval"]
    assert (gate["status"], gate["required"], gate["approved_margin_pct"]) == (
        "approved",
        False,
        "2.0000",
    )
    sent = await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    assert sent["status"] == "sent"
    problem(await _margin(client, ws.headers(), q, "approved"), 409, "margin_already")


async def test_an_approval_limit_in_another_currency_needs_a_rate(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(
        client,
        ws,
        floor="10",
        role_limits=[{"role": "finance", "amount": "100000", "currency": "INR"}],
    )
    q = await thin_quotation(client, ws, m)
    finance = await ws.add_member(Role.FINANCE)
    problem(await _margin(client, finance, q, "approved"), 409, "fx_rate_missing")
    await record_rate(client, ws, "USD", "INR", "83.25", clock.now().date().isoformat())
    # USD 1,000.00 = INR 83,250.00 <= INR 100,000.
    approved = await ok(await _margin(client, finance, q, "approved"))
    assert approved["margin_approval"]["status"] == "approved"


async def test_owner_approves_directly_and_rejects_a_request(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(client, ws, floor="10")
    q = await thin_quotation(client, ws, m)
    problem(await _margin(client, ws.headers(), q, "rejected"), 409, "margin_not_requested")
    approved = await ok(await _margin(client, ws.headers(), q, "approved"))
    assert approved["margin_approval"]["status"] == "approved"

    q2 = await thin_quotation(client, ws, m)
    seller = await ws.add_member(Role.SALES)
    await ok(await _margin(client, seller, q2, "requested"))
    rejected = await ok(await _margin(client, ws.headers(), q2, "rejected", note="Too thin"))
    assert rejected["margin_approval"]["status"] == "rejected"
    assert rejected["margin_approval"]["note"] == "Too thin"
    problem(await transition(client, ws, f"{QT}/{q2['id']}", "sent"), 409, "below_margin_floor")


async def test_a_lower_margin_needs_a_new_approval(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(client, ws, floor="10")
    q = await thin_quotation(client, ws, m)
    approved = await ok(await _margin(client, ws.headers(), q, "approved"))
    lower = {
        "lines": [line(m.acetone, "1000", "0.9900", unit_cost="0.9800", supplier_id=m.supplier)]
    }
    edited = await ok(
        await client.patch(f"{QT}/{q['id']}", json=lower, headers=if_match(ws, approved["version"]))
    )
    assert edited["margin_approval_status"] is None
    assert edited["margin_approval"]["required"] is True
    problem(await transition(client, ws, f"{QT}/{q['id']}", "sent"), 409, "below_margin_floor")


async def test_accepting_below_the_floor_needs_the_approval_too(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await thin_quotation(client, ws, m)
    q = await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    await set_limits(client, ws, floor="10")
    problem(
        await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers()), 409, "below_margin_floor"
    )
    await ok(await _margin(client, ws.headers(), q, "approved"))
    accepted = await ok(await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers()), 201)
    assert accepted["quotation"]["status"] == "accepted"


async def test_nothing_to_approve(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    await set_limits(client, ws, floor="1")
    q = await thin_quotation(client, ws, m)
    problem(await _margin(client, ws.headers(), q, "requested"), 409, "margin_not_below_floor")
    no_cost = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    problem(await _margin(client, ws.headers(), no_cost, "approved"), 409, "margin_unknown")
    accepted_q = await sent_quotation(client, ws, m.customer, [line(m.toluene)])
    await ok(await client.post(f"{QT}/{accepted_q['id']}/accept", headers=ws.headers()), 201)
    problem(await _margin(client, ws.headers(), accepted_q, "requested"), 409, "margin_status")


# ---------------------------------------------------------------- buyer responses (QUO-08)


async def test_buyer_response_per_line_and_a_revision_from_the_counter_offer(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "1000", "1.2500"), line(m.toluene, "200", "0.9000")],
    )
    first, second = q["lines"]
    body = {
        "channel": "email",
        "note": "Buyer wants a better price on acetone",
        "lines": [
            {"line_id": first["id"], "decision": "counter", "counter_unit_price": "1.1500",
             "counter_quantity": "1200"},
            {"line_id": second["id"], "decision": "accepted"},
        ],
    }  # fmt: skip
    headers = {**ws.headers(), "Idempotency-Key": "resp-1"}
    response = await ok(
        await client.post(f"{QT}/{q['id']}/responses", json=body, headers=headers), 201
    )
    replay = await ok(
        await client.post(f"{QT}/{q['id']}/responses", json=body, headers=headers), 201
    )
    assert replay["id"] == response["id"]
    assert response["outcome"] == "mixed"
    assert response["outcome_label"] == "Mixed"
    assert [(ln["line_no"], ln["decision"]) for ln in response["lines"]] == [
        (1, "counter"),
        (2, "accepted"),
    ]
    detail = await ok(await client.get(f"{QT}/{q['id']}", headers=ws.headers()))
    assert [r["id"] for r in detail["responses"]] == [response["id"]]
    assert detail["status"] == "sent"  # a fact; no status change

    v2 = await ok(
        await client.post(
            f"{QT}/{q['id']}/revise",
            json={"reason": "Counter-offer", "response_id": response["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert (v2["lines"][0]["unit_price"], v2["lines"][0]["quantity"]) == ("1.1500", "1200.0000")
    assert v2["lines"][0]["price_source"] == "manual"
    assert v2["lines"][1]["unit_price"] == "0.9000"
    assert v2["revision_reason"] == "Counter-offer"


async def test_response_refusals(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    draft = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    one = {"lines": [{"line_id": draft["lines"][0]["id"], "decision": "accepted"}]}
    r = await client.post(f"{QT}/{draft['id']}/responses", json=one, headers=ws.headers())
    problem(r, 409, "response_needs_sent")
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    lid = q["lines"][0]["id"]
    url = f"{QT}/{q['id']}/responses"
    unknown = {"lines": [{"line_id": q["id"], "decision": "accepted"}]}
    problem(
        await client.post(url, json=unknown, headers=ws.headers()), 422, "response_line_unknown"
    )
    twice = {"lines": [{"line_id": lid, "decision": "accepted"}] * 2}
    problem(await client.post(url, json=twice, headers=ws.headers()), 422, "response_lines")
    bare = {"lines": [{"line_id": lid, "decision": "counter"}]}
    problem(await client.post(url, json=bare, headers=ws.headers()), 422)
    extra = {"lines": [{"line_id": lid, "decision": "accepted", "counter_unit_price": "1"}]}
    problem(await client.post(url, json=extra, headers=ws.headers()), 422)
    viewer = await ws.add_member(Role.VIEWER)
    ok_body = {"lines": [{"line_id": lid, "decision": "rejected"}]}
    problem(await client.post(url, json=ok_body, headers=viewer), 403)
    problem(await client.post(url, json=ok_body, headers=other_ws.headers()), 404)
    other = await sent_quotation(client, ws, m.customer, [line(m.toluene)])
    foreign = await ok(
        await client.post(
            f"{QT}/{other['id']}/responses",
            json={"lines": [{"line_id": other["lines"][0]["id"], "decision": "rejected"}]},
            headers=ws.headers(),
        ),
        201,
    )
    assert foreign["outcome"] == "rejected"
    r = await client.post(
        f"{QT}/{q['id']}/revise", json={"response_id": foreign["id"]}, headers=ws.headers()
    )
    problem(r, 404)


async def test_a_price_from_a_price_list_keeps_its_source(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    priced = line(
        m.acetone, price="1.1500", price_source="price_list", price_source_ref="PL-0001 line 1"
    )
    q = await create_quotation(client, ws, m.customer, [priced])
    assert (q["lines"][0]["price_source"], q["lines"][0]["price_source_ref"]) == (
        "price_list",
        "PL-0001 line 1",
    )
    v2_body = {"lines": [line(m.acetone, price="1.2000")]}
    edited = await ok(
        await client.patch(f"{QT}/{q['id']}", json=v2_body, headers=if_match(ws, q["version"]))
    )
    assert edited["lines"][0]["price_source"] == "manual"
    bad = await client.post(
        QT,
        json={
            "customer_id": m.customer,
            "currency": "USD",
            "incoterm": "FOB",
            "lines": [line(m.acetone, price="1", price_source="price_list")],
        },
        headers=ws.headers(),
    )
    problem(bad, 422)
