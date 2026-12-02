"""Bank submissions over HTTP (BNK-01…04, ADR 0100): routes, statuses, LC checks, discrepancies,
acceptance with the maturity timer, the documents track (ADR 0101), roles and tenants."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    BS_URL,
    bank,
    bs_body,
    code,
    create_lc,
    create_submission,
    make_party,
    make_shipment,
    match,
    move,
    ok,
    shipment_states,
    today,
    upload,
)
from tests.integration.records.conftest import ctx_for
from tests.integration.shipments.conftest import milestone, waive_all

pytestmark = pytest.mark.asyncio


async def _setup(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    return await bank(client, ws), (await make_shipment(client, ws))["id"]


async def test_create_draft_with_documents_and_read_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank_id, sid = await _setup(client, ws)
    buyer = await make_party(client, ws, name="Synthetic Buyer GmbH")
    doc = await upload(client, ws, sid)
    r = await client.post(
        BS_URL,
        json=bs_body(
            bank_id,
            [sid],
            route="da",
            tenor_days=60,
            tenor_text="60 days from BL date",
            drawee_id=buyer,
            counterparty_bank="SYNTHETIC BANK AG, HAMBURG",
            documents=[{"document_id": doc["id"], "originals": 3, "copies": 2}],
        ),
        headers=ws.headers(),
    )
    sub = await ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert sub["ref"].startswith("BS/")
    assert sub["status"] == "draft"
    assert sub["bank_name"] == "Synthetic Trade Bank"
    assert sub["drawee_name"] == "Synthetic Buyer GmbH"
    assert sub["shipments"][0]["shipment_id"] == sid
    assert sub["documents"][0]["originals"] == 3
    assert sub["transitions"] == ["submitted", "cancelled"]
    got = await ok(await client.get(f"{BS_URL}/{sub['id']}", headers=ws.headers()))
    assert got["id"] == sub["id"]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"route": "lc"}, 422),  # an LC route names its LC
        ({"lc_id": str(uuid.uuid4())}, 422),  # a non-LC route names none
        ({"shipment_ids": []}, 422),
        ({"amount": "0"}, 422),
        ({"amount": 10.5}, 422),
        ({"tenor_days": -1}, 422),
    ],
)
async def test_schema_validation(
    client: httpx.AsyncClient, ws: Workspace, change: dict[str, Any], expected: int
) -> None:
    bank_id, sid = await _setup(client, ws)
    body = {**bs_body(bank_id, [sid]), **change}
    assert (await client.post(BS_URL, json=body, headers=ws.headers())).status_code == expected


async def test_references_are_checked(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_id, sid = await _setup(client, ws)
    not_a_bank = await make_party(client, ws, name="Not a bank")
    cases = [
        (bs_body(not_a_bank, [sid]), "bank_role"),
        (bs_body(str(uuid.uuid4()), [sid]), "bank_not_found"),
        (bs_body(bank_id, [str(uuid.uuid4())]), "shipment_not_found"),
        (bs_body(bank_id, [sid], drawee_id=str(uuid.uuid4())), "drawee_not_found"),
        (bs_body(bank_id, [sid], credit_account_id=str(uuid.uuid4())), "account_not_found"),
        (
            bs_body(bank_id, [sid], documents=[{"document_id": str(uuid.uuid4())}]),
            "document_not_found",
        ),
        (bs_body(bank_id, [sid], route="lc", lc_id=str(uuid.uuid4())), "lc_not_found"),
    ]
    for body, expected in cases:
        r = await client.post(BS_URL, json=body, headers=ws.headers())
        assert r.status_code == 422, (expected, r.text)
        assert code(r) == expected


async def test_lc_route_checks_currency_status_and_balance(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank_id, sid = await _setup(client, ws)
    lc = await create_lc(
        client, ws, amount="50000", tolerance_plus_pct="0", tolerance_minus_pct="0"
    )
    eur = await client.post(
        BS_URL,
        json=bs_body(bank_id, [sid], route="lc", lc_id=lc["id"], currency="EUR"),
        headers=ws.headers(),
    )
    assert eur.status_code == 422
    assert code(eur) == "lc_currency"
    too_much = await client.post(
        BS_URL,
        json=bs_body(bank_id, [sid], route="lc", lc_id=lc["id"], amount="50000.01"),
        headers=ws.headers(),
    )
    assert too_much.status_code == 409
    assert code(too_much) == "lc_amount_exceeded"
    assert too_much.json()["details"]["available"] == "50000.0000"
    first = await create_submission(
        client, ws, bank_id, [sid], route="lc", lc_id=lc["id"], amount="30000"
    )
    second = await create_submission(
        client, ws, bank_id, [sid], route="lc", lc_id=lc["id"], amount="30000"
    )
    await ok(await move(client, ws, first, "submitted", date=today().isoformat()))
    # Both drafts fit alone; the second no longer fits once the first is drawn.
    r = await move(client, ws, second, "submitted", date=today().isoformat())
    assert r.status_code == 409
    assert code(r) == "lc_amount_exceeded"
    edit = await client.patch(
        f"{BS_URL}/{second['id']}",
        json={"amount": "20000"},
        headers={**ws.headers(), **match(1)},
    )
    second = await ok(edit)
    await ok(await move(client, ws, second, "submitted", date=today().isoformat()))
    closed = await client.post(
        f"{API}/letters-of-credit/{lc['id']}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers={**ws.headers(), **match(1)},
    )
    assert closed.status_code == 409


async def test_status_machine_and_locked_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_id, sid = await _setup(client, ws)
    sub = await create_submission(client, ws, bank_id, [sid])
    no_date = await move(client, ws, sub, "submitted")
    assert no_date.status_code == 409
    assert code(no_date) == "date_required"
    future = await move(
        client, ws, sub, "submitted", date=(today() + timedelta(days=5)).isoformat()
    )
    assert future.status_code == 422
    accepted = await move(client, ws, sub, "accepted")
    assert accepted.status_code == 422  # not a transition target
    sub = await ok(
        await move(client, ws, sub, "submitted", date=today().isoformat(), reference="FBN0012345")
    )
    assert sub["bank_reference"] == "FBN0012345"
    assert sub["submitted_on"] == today().isoformat()
    locked = await client.patch(
        f"{BS_URL}/{sub['id']}", json={"amount": "1"}, headers={**ws.headers(), **match(2)}
    )
    assert locked.status_code == 409
    assert code(locked) == "submission_locked"
    noted = await ok(
        await client.patch(
            f"{BS_URL}/{sub['id']}",
            json={"notes": "Courier AWB 123"},
            headers={**ws.headers(), **match(2)},
        )
    )
    sub = await ok(await move(client, ws, noted, "forwarded"))
    assert sub["forwarded_on"] == today().isoformat()
    sight = await client.post(
        f"{BS_URL}/{sub['id']}/acceptance",
        json={"date": today().isoformat(), "maturity": today().isoformat()},
        headers={**ws.headers(), **match(sub["version"])},
    )
    assert sight.status_code == 409
    assert code(sight) == "acceptance_not_applicable"
    settled = await ok(
        await move(client, ws, sub, "settled", date=today().isoformat(), amount="45000.00")
    )
    assert settled["status"] == "settled"
    assert settled["settled_amount"] == "45000.0000"
    assert settled["transitions"] == []
    again = await move(client, ws, settled, "refused", reason="x")
    assert again.status_code == 409
    assert code(again) == "illegal_transition"


async def test_cancel_and_refuse_need_reasons(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_id, sid = await _setup(client, ws)
    sub = await create_submission(client, ws, bank_id, [sid])
    r = await move(client, ws, sub, "cancelled")
    assert r.status_code == 409
    assert code(r) == "reason_required"
    cancelled = await ok(await move(client, ws, sub, "cancelled", reason="Buyer paid in advance"))
    assert cancelled["status_reason"] == "Buyer paid in advance"
    other = await create_submission(client, ws, bank_id, [sid])
    other = await ok(await move(client, ws, other, "submitted", date=today().isoformat()))
    refused = await ok(await move(client, ws, other, "refused", reason="Unpaid by drawee"))
    assert refused["status"] == "refused"


async def test_discrepancies_block_acceptance_until_resolved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank_id, sid = await _setup(client, ws)
    sub = await create_submission(client, ws, bank_id, [sid], route="da", tenor_days=90)
    early = await client.post(
        f"{BS_URL}/{sub['id']}/discrepancies",
        json={"raised_on": today().isoformat(), "description": "Late shipment"},
        headers=ws.headers(),
    )
    assert early.status_code == 409
    assert code(early) == "not_presented"
    sub = await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
    r = await client.post(
        f"{BS_URL}/{sub['id']}/discrepancies",
        json={
            "raised_on": today().isoformat(),
            "description": "Invoice amount differs from the draft",
            "document_type_code": "ci",
            "fee_amount": "75",
            "fee_currency": "USD",
        },
        headers=ws.headers(),
    )
    disc = await ok(r, 201)
    assert disc["status"] == "open"
    assert disc["document_type_code"] == "CI"
    assert r.headers["ETag"] == 'W/"1"'
    acceptance = {
        "date": today().isoformat(),
        "maturity": (today() + timedelta(days=90)).isoformat(),
    }
    blocked = await client.post(
        f"{BS_URL}/{sub['id']}/acceptance",
        json=acceptance,
        headers={**ws.headers(), **match(sub["version"])},
    )
    assert blocked.status_code == 409
    assert code(blocked) == "open_discrepancies"
    durl = f"{BS_URL}/{sub['id']}/discrepancies/{disc['id']}"
    assert (await client.patch(durl, json={}, headers=ws.headers())).status_code == 428
    sought = await ok(
        await client.patch(
            durl, json={"status": "waiver_sought"}, headers={**ws.headers(), **match(1)}
        )
    )
    assert sought["resolved_on"] is None
    waived = await ok(
        await client.patch(
            durl,
            json={"status": "waived", "resolution_note": "Applicant waived"},
            headers={**ws.headers(), **match(2)},
        )
    )
    assert waived["resolved_on"] == today().isoformat()
    final = await client.patch(durl, json={"status": "open"}, headers={**ws.headers(), **match(3)})
    assert final.status_code == 409
    assert code(final) == "discrepancy_resolved"
    missing = await client.patch(
        f"{BS_URL}/{sub['id']}/discrepancies/{uuid.uuid4()}",
        json={},
        headers={**ws.headers(), **match(1)},
    )
    assert missing.status_code == 404
    accepted = await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/acceptance",
            json={**acceptance, "ref": "ACC-778"},
            headers={**ws.headers(), **match(sub["version"])},
        )
    )
    assert accepted["status"] == "accepted"
    assert accepted["days_to_maturity"] == 90
    assert accepted["open_discrepancies"] == 0
    bad = await client.post(
        f"{BS_URL}/{sub['id']}/acceptance",
        json={"date": today().isoformat(), "maturity": (today() - timedelta(days=1)).isoformat()},
        headers={**ws.headers(), **match(accepted["version"])},
    )
    assert bad.status_code == 422


async def test_acceptance_schedules_the_maturity_timer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank_id, sid = await _setup(client, ws)
    sub = await create_submission(client, ws, bank_id, [sid], route="dp", tenor_days=30)
    sub = await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
    maturity = today() + timedelta(days=30)
    accepted = await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/acceptance",
            json={"date": today().isoformat(), "maturity": maturity.isoformat()},
            headers={**ws.headers(), **match(sub["version"])},
        )
    )
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        timers = (
            await s.execute(
                text("SELECT kind, status, payload FROM timers WHERE subject_id = :id"),
                {"id": accepted["id"]},
            )
        ).all()
    assert [(t[0], t[1]) for t in timers] == [("bank_submission.maturity", "pending")]
    assert timers[0][2]["maturity_date"] == maturity.isoformat()
    settled = await ok(await move(client, ws, accepted, "settled", date=today().isoformat()))
    assert settled["status"] == "settled"
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        status = (
            await s.execute(
                text("SELECT status FROM timers WHERE subject_id = :id"), {"id": accepted["id"]}
            )
        ).scalar_one()
    assert status == "cancelled"


async def test_register_filters(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_id, sid = await _setup(client, ws)
    other_sid = (await make_shipment(client, ws))["id"]
    a = await create_submission(client, ws, bank_id, [sid])
    b = await create_submission(client, ws, bank_id, [other_sid], route="direct")
    by_ship = await ok(await client.get(BS_URL, params={"shipment_id": sid}, headers=ws.headers()))
    assert [s["id"] for s in by_ship["items"]] == [a["id"]]
    by_route = await ok(
        await client.get(
            BS_URL, params={"route": "direct", "shipment_id": other_sid}, headers=ws.headers()
        )
    )
    assert [s["id"] for s in by_route["items"]] == [b["id"]]
    overdue = await ok(
        await client.get(
            BS_URL, params={"overdue": "true", "shipment_id": sid}, headers=ws.headers()
        )
    )
    assert overdue["items"] == []
    paged = await ok(await client.get(BS_URL, params={"limit": 1}, headers=ws.headers()))
    assert len(paged["items"]) == 1
    assert paged["next_cursor"]


async def test_lodging_releases_the_documents_track(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank_id, sid = await _setup(client, ws)
    await waive_all(client, ws, sid, every=True)
    await milestone(client, ws, sid, "CUSTOMS_CLEARED", clock.now() - timedelta(hours=6))
    await milestone(client, ws, sid, "SAILED", clock.now() - timedelta(hours=2))
    assert (await shipment_states(client, ws, sid))["documents"] == "approved"
    sub = await create_submission(client, ws, bank_id, [sid])
    assert (await shipment_states(client, ws, sid))["documents"] == "approved"
    await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
    assert (await shipment_states(client, ws, sid))["documents"] == "released"


async def test_roles_and_tenants(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    bank_id, sid = await _setup(client, ws)
    sub = await create_submission(client, ws, bank_id, [sid])
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(f"{BS_URL}/{sub['id']}", headers=viewer)).status_code == 200
    assert (
        await client.post(BS_URL, json=bs_body(bank_id, [sid]), headers=viewer)
    ).status_code == 403
    assert (await move(client, ws, sub, "cancelled", headers=viewer, reason="x")).status_code == 403
    # Finance follows bills up; operations lodge them.
    assert (
        await client.post(BS_URL, json=bs_body(bank_id, [sid]), headers=finance)
    ).status_code == 201
    assert (await client.post(BS_URL, json=bs_body(bank_id, [sid]), headers=ops)).status_code == 201
    other = other_ws.headers()
    assert (await client.get(f"{BS_URL}/{sub['id']}", headers=other)).status_code == 404
    r = await client.patch(f"{BS_URL}/{sub['id']}", json={}, headers={**other, **match(1)})
    assert r.status_code == 404
    r = await client.post(BS_URL, json=bs_body(bank_id, [sid]), headers=other)
    assert r.status_code == 422  # their bank and shipment don't exist there
    comment = await client.post(
        f"{API}/comments",
        json={"subject_type": "bank_submission", "subject_id": sub["id"], "body": "Chase FBN"},
        headers=ws.headers(),
    )
    assert comment.status_code == 201, comment.text
