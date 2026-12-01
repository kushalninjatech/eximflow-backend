"""Archiving commercial drafts (ADR 0089): drafts archive, anything further along is 409
`not_a_draft`, records still in use are 409 `has_dependents`, archived records are read-only and
hidden from lists, `If-Match` comes last, roles and tenants are respected, and a draft revision
gives its predecessor back."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    PO,
    QT,
    REQ,
    SO,
    Master,
    create_quotation,
    if_match,
    line,
    master,
    requirement,
    sent_quotation,
    transition,
)
from tests.integration.sales.support import API, confirmed_order, ok, problem


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


async def _delete(
    client: httpx.AsyncClient, ws: Workspace, url: str, version: int | None
) -> httpx.Response:
    headers = ws.headers() if version is None else if_match(ws, version)
    return await client.delete(url, headers=headers)


async def _hand_order(client: httpx.AsyncClient, ws: Workspace, m: Master) -> dict[str, Any]:
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [line(m.acetone, unit_cost="0.9", supplier_id=m.supplier)],
    }
    return await ok(await client.post(SO, json=body, headers=ws.headers()), 201)


# ---------------------------------------------------------------- requirements


async def test_new_enquiry_is_archived_and_becomes_read_only(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    url = f"{REQ}/{req['id']}"
    r = await _delete(client, ws, url, req["version"])
    assert r.status_code == 204, r.text
    got = await ok(await client.get(url, headers=ws.headers()))
    assert got["archived_at"] is not None
    assert got["version"] == req["version"] + 1
    listed = await ok(await client.get(REQ, headers=ws.headers()))
    assert req["id"] not in {r["id"] for r in listed["items"]}
    patch = await client.patch(url, json={"notes": "x"}, headers=if_match(ws, got["version"]))
    problem(patch, 409, "subject_archived")
    problem(await _delete(client, ws, url, got["version"]), 409, "subject_archived")
    moved = await transition(client, ws, url, "lost", reason="gone")
    problem(moved, 409, "subject_archived")
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "requirement", "subject_id": req["id"]},
            headers=ws.headers(),
        )
    )
    assert any(e["action"] == "archive" for e in history["items"])


async def test_quoted_enquiry_is_cancelled_not_archived(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    url = f"{REQ}/{req['id']}"
    quoted = await ok(await transition(client, ws, url, "quoted"))
    body = problem(await _delete(client, ws, url, quoted["version"]), 409, "not_a_draft")
    assert body["details"]["status"] == "quoted"


async def test_enquiry_with_a_live_quotation_has_dependents(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(
        client,
        ws,
        m.customer,
        lines=[
            {"description": "Acetone", "product_id": m.acetone, "quantity": "100", "unit": "KGM"}
        ],
    )
    draft = await ok(
        await client.post(f"{REQ}/{req['id']}/draft-quotation", headers=ws.headers()), 201
    )
    req = await ok(await client.get(f"{REQ}/{req['id']}", headers=ws.headers()))
    body = problem(
        await _delete(client, ws, f"{REQ}/{req['id']}", req["version"]), 409, "has_dependents"
    )
    deps = body["details"]["dependents"]
    assert deps[0]["subject_type"] == "quotation"
    assert deps[0]["refs"] == [draft["ref"]]
    # Archiving the draft quotation frees the enquiry.
    assert (await _delete(client, ws, f"{QT}/{draft['id']}", draft["version"])).status_code == 204
    r = await _delete(client, ws, f"{REQ}/{req['id']}", req["version"])
    assert r.status_code == 204, r.text


async def test_if_match_is_required_and_checked_last(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    url = f"{REQ}/{req['id']}"
    problem(await _delete(client, ws, url, None), 428)
    problem(await _delete(client, ws, url, req["version"] + 5), 412)
    # A non-draft answers 409 before the version is looked at.
    quoted = await ok(await transition(client, ws, url, "quoted"))
    problem(await _delete(client, ws, url, quoted["version"] + 5), 409, "not_a_draft")


async def test_viewer_cant_archive_and_other_tenants_dont_see_it(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.delete(f"{REQ}/{req['id']}", headers={**viewer, "If-Match": 'W/"1"'})
    problem(r, 403)
    problem(await _delete(client, other_ws, f"{REQ}/{req['id']}", req["version"]), 404)


# ---------------------------------------------------------------- quotations


async def test_draft_quotation_archives_and_leaves_lists_and_boards(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    keep = await create_quotation(client, ws, m.customer, [line(m.toluene)])
    r = await _delete(client, ws, f"{QT}/{q['id']}", q["version"])
    assert r.status_code == 204, r.text
    listed = await ok(await client.get(QT, headers=ws.headers()))
    assert {i["id"] for i in listed["items"]} == {keep["id"]}
    board = await ok(await client.get(QT, params={"group_by": "stage"}, headers=ws.headers()))
    drafts = next(g for g in board["groups"] if g["key"] == "draft")
    assert drafts["count"] == 1
    got = await ok(await client.get(f"{QT}/{q['id']}", headers=ws.headers()))
    assert got["archived_at"] is not None
    comment = await client.post(
        f"{API}/comments",
        json={"subject_type": "quotation", "subject_id": q["id"], "body": "Hello"},
        headers=ws.headers(),
    )
    problem(comment, 409, "subject_archived")


async def test_sent_quotation_is_not_a_draft(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    problem(await _delete(client, ws, f"{QT}/{q['id']}", q["version"]), 409, "not_a_draft")


async def test_archiving_a_draft_revision_brings_back_the_sent_one(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    v1 = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    v2 = await ok(
        await client.post(
            f"{QT}/{v1['id']}/revise", json={"reason": "New freight"}, headers=ws.headers()
        ),
        201,
    )
    assert v2["revision"] == 2
    assert v2["revision_reason"] == "New freight"
    assert (await ok(await client.get(f"{QT}/{v1['id']}", headers=ws.headers())))[
        "status"
    ] == "superseded"
    assert (await _delete(client, ws, f"{QT}/{v2['id']}", v2["version"])).status_code == 204
    back = await ok(await client.get(f"{QT}/{v1['id']}", headers=ws.headers()))
    assert back["status"] == "sent"
    versions = await ok(await client.get(f"{QT}/{v1['id']}/versions", headers=ws.headers()))
    assert [(v["revision"], v["archived_at"] is None) for v in versions["versions"]] == [
        (1, True),
        (2, False),
    ]
    # The next revision skips the archived number.
    v3 = await ok(await client.post(f"{QT}/{v1['id']}/revise", headers=ws.headers()), 201)
    assert v3["revision"] == 3


async def test_archiving_a_revision_of_a_rejected_quotation_keeps_it_rejected(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    v1 = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    await ok(
        await client.post(
            f"{QT}/{v1['id']}/reject", json={"reason": "Too expensive"}, headers=ws.headers()
        )
    )
    v2 = await ok(await client.post(f"{QT}/{v1['id']}/revise", headers=ws.headers()), 201)
    assert (await _delete(client, ws, f"{QT}/{v2['id']}", v2["version"])).status_code == 204
    back = await ok(await client.get(f"{QT}/{v1['id']}", headers=ws.headers()))
    assert back["status"] == "rejected"


async def test_archived_draft_doesnt_block_archiving_its_customer(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    party = await ok(
        await client.post(
            f"{API}/parties",
            json={"legal_name": "Lone Buyer Synthetic", "roles": ["customer"], "country": "DE"},
            headers=ws.headers(),
        ),
        201,
    )
    q = await create_quotation(client, ws, party["id"], [line(m.acetone)])
    summary = f"{API}/parties/{party['id']}/summary"
    assert (await ok(await client.get(summary, headers=ws.headers())))["open_quotations"] == 1
    blocked = await client.delete(
        f"{API}/parties/{party['id']}", headers=if_match(ws, party["version"])
    )
    problem(blocked, 409, "has_dependents")
    assert (await _delete(client, ws, f"{QT}/{q['id']}", q["version"])).status_code == 204
    assert (await ok(await client.get(summary, headers=ws.headers())))["open_quotations"] == 0
    r = await client.delete(f"{API}/parties/{party['id']}", headers=if_match(ws, party["version"]))
    assert r.status_code == 204, r.text


# ---------------------------------------------------------------- sales and purchase orders


async def test_hand_made_draft_order_archives(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await _hand_order(client, ws, m)
    assert (await _delete(client, ws, f"{SO}/{so['id']}", so["version"])).status_code == 204
    got = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert got["archived_at"] is not None
    listed = await ok(await client.get(SO, headers=ws.headers()))
    assert so["id"] not in {i["id"] for i in listed["items"]}
    r = await transition(client, ws, f"{SO}/{so['id']}", "cancelled", reason="x")
    problem(r, 409, "subject_archived")


async def test_order_from_an_accepted_quotation_is_cancelled_instead(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    accepted = await ok(
        await client.post(f"{QT}/{q['id']}/accept", json={"issue_pi": False}, headers=ws.headers()),
        201,
    )
    so = accepted["sales_order"]
    assert so["status"] == "draft"
    body = problem(await _delete(client, ws, f"{SO}/{so['id']}", so["version"]), 409)
    assert body["details"]["code"] == "not_a_draft"
    assert "accepted quotation" in body["detail"]


async def test_confirmed_order_is_not_a_draft(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await confirmed_order(client, ws, m)
    problem(await _delete(client, ws, f"{SO}/{so['id']}", so["version"]), 409, "not_a_draft")


async def test_draft_purchase_order_archives_and_issued_one_doesnt(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await confirmed_order(client, ws, m)
    split = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    po = split["purchase_orders"][0]
    issued_body = {
        "supplier_id": m.supplier,
        "currency": "USD",
        "lines": [
            {
                "product_id": m.acetone,
                "description": "Acetone",
                "quantity": "10",
                "unit": "KGM",
                "unit_price": "1",
            }
        ],
    }
    other = await ok(await client.post(PO, json=issued_body, headers=ws.headers()), 201)
    other = await ok(await transition(client, ws, f"{PO}/{other['id']}", "issued"))
    problem(await _delete(client, ws, f"{PO}/{other['id']}", other["version"]), 409, "not_a_draft")
    assert (await _delete(client, ws, f"{PO}/{po['id']}", po["version"])).status_code == 204
    # The order no longer lists it, and its lines can be ordered again.
    detail = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert detail["purchase_orders"] == []
    again = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    assert len(again["purchase_orders"]) == 1


async def test_draft_order_with_a_purchase_order_has_dependents(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await _hand_order(client, ws, m)
    body = {
        "supplier_id": m.supplier,
        "sales_order_id": so["id"],
        "currency": "USD",
        "lines": [
            {
                "product_id": m.acetone,
                "description": "Acetone",
                "quantity": "10",
                "unit": "KGM",
                "unit_price": "1",
            }
        ],
    }
    po = await ok(await client.post(PO, json=body, headers=ws.headers()), 201)
    found = problem(
        await _delete(client, ws, f"{SO}/{so['id']}", so["version"]), 409, "has_dependents"
    )
    assert found["details"]["dependents"][0]["refs"] == [po["ref"]]


# ---------------------------------------------------------------- restore (owners and admins)


async def test_restore_brings_a_draft_back_for_admins_only(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    url = f"{REQ}/{req['id']}"
    assert (await _delete(client, ws, url, req["version"])).status_code == 204
    seller = await ws.add_member(Role.SALES)
    problem(await client.post(f"{url}/restore", headers=seller), 403)
    admin = await ws.add_member(Role.ADMIN)
    r = await client.post(f"{url}/restore", headers=admin)
    back = await ok(r)
    assert back["archived_at"] is None
    assert r.headers["ETag"] == f'W/"{back["version"]}"'
    problem(await client.post(f"{url}/restore", headers=admin), 400)
    listed = await ok(await client.get(REQ, headers=ws.headers()))
    assert req["id"] in {i["id"] for i in listed["items"]}
    so = await _hand_order(client, ws, m)
    assert (await _delete(client, ws, f"{SO}/{so['id']}", so["version"])).status_code == 204
    assert (await ok(await client.post(f"{SO}/{so['id']}/restore", headers=ws.headers())))[
        "archived_at"
    ] is None


async def test_restoring_a_draft_revision_supersedes_its_predecessor_again(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    v1 = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    v2 = await ok(await client.post(f"{QT}/{v1['id']}/revise", headers=ws.headers()), 201)
    assert (await _delete(client, ws, f"{QT}/{v2['id']}", v2["version"])).status_code == 204
    restored = await ok(await client.post(f"{QT}/{v2['id']}/restore", headers=ws.headers()))
    assert (restored["archived_at"], restored["status"]) == (None, "draft")
    old = await ok(await client.get(f"{QT}/{v1['id']}", headers=ws.headers()))
    assert old["status"] == "superseded"
    # Once the chain moved on (a newer revision), the archived one stays archived.
    assert (await _delete(client, ws, f"{QT}/{v2['id']}", restored["version"])).status_code == 204
    await ok(await client.post(f"{QT}/{v1['id']}/revise", headers=ws.headers()), 201)
    r = await client.post(f"{QT}/{v2['id']}/restore", headers=ws.headers())
    problem(r, 409, "revision_moved_on")


async def test_a_purchase_order_whose_lines_were_ordered_again_stays_archived(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await confirmed_order(client, ws, m)
    first = (
        await ok(await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201)
    )["purchase_orders"][0]
    assert (await _delete(client, ws, f"{PO}/{first['id']}", first["version"])).status_code == 204
    restored = await ok(await client.post(f"{PO}/{first['id']}/restore", headers=ws.headers()))
    assert restored["archived_at"] is None
    assert (
        await _delete(client, ws, f"{PO}/{first['id']}", restored["version"])
    ).status_code == 204
    await ok(await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201)
    problem(
        await client.post(f"{PO}/{first['id']}/restore", headers=ws.headers()),
        409,
        "lines_reordered",
    )
