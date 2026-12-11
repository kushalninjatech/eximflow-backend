"""Money at risk #876 over HTTP: the bank's answer to a bank-charge dispute on a receipt
(refunded/declined), its API, and how the receipt's `bank_overcharge` row resolves from it
(recovered with the refund capped at the overcharge, lost, cleared; late and withdrawn answers),
permissions and isolation between workspaces and legal entities. Clock frozen at 2026-12-09; IN
workspace, base INR; #672's USD tariff and its 10,000.00 / 45.00 receipt (overcharge USD 21.35);
synthetic data."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.services.money_at_risk import MoneyAtRiskSnapshot
from tests.integration.alerts.test_alerts_api import ENTITIES, _in, _lut, _rows
from tests.integration.conftest import Workspace
from tests.integration.money.support import fx_rate
from tests.integration.money_at_risk.test_money_at_risk_api import _limited, _table, amounts
from tests.integration.money_at_risk.test_refunds_held_and_bank_charges import (
    NOW,
    TARIFF,
    _set_payment,
    account,
    frozen,
    mar,
    of_kind,
    receipt,
    snapshot,
    tariffs_url,
)
from tests.integration.payments.support import API, if_match, ok, payment, post

pytestmark = pytest.mark.integration

__all__ = ["frozen"]  # the autouse clock fixture of #672's file

REFUND: dict[str, Any] = {
    "outcome": "refunded",
    "refunded_amount": "21.35",
    "answered_on": "2026-12-05",
    "bank_reference": "REV-7781",
    "notes": "Refund of excess inward charges per our letter of 20 Nov",
}
DECLINE: dict[str, Any] = {"outcome": "declined", "answered_on": "2026-12-06"}


def disputes_url(payment_id: str) -> str:
    return f"{API}/payments/{payment_id}/charge-disputes"


def key(payment_id: str) -> str:
    return f"bank_overcharge:payment:{payment_id}"


async def _overcharged(
    client: httpx.AsyncClient, ws: Workspace, *, n: int = 1
) -> tuple[str, dict[str, Any], list[str]]:
    """An account with #672's tariff and `n` receipts of 10,000.00 with 45.00 charges."""
    acc = await account(client, ws)
    tariff = await post(client, tariffs_url(acc), TARIFF, ws.headers())
    receipts = [
        await receipt(client, ws, acc, f"2026-11-{15 + i:02d}", "45.00", ref=f"IRM-{i}")
        for i in range(n)
    ]
    return acc, tariff, receipts


async def _audits(ws: Workspace, subject_id: str) -> list[str]:
    rows = await _rows(
        ws,
        "SELECT action FROM audit_log WHERE subject_type = 'bank_charge_dispute'"
        " AND subject_id = :i ORDER BY created_at",
        i=uuid.UUID(subject_id),
    )
    return [str(r[0]) for r in rows]


async def _events(ws: Workspace, subject_id: str) -> list[tuple[str, Any]]:
    rows = await _rows(
        ws,
        "SELECT type, payload FROM domain_events WHERE subject_id = :i"
        " AND type LIKE 'bank_charge_dispute.%' ORDER BY created_at",
        i=uuid.UUID(subject_id),
    )
    return [(r[0], r[1]) for r in rows]


async def _count(ws: Workspace) -> int:
    return int((await _rows(ws, "SELECT count(*) FROM bank_charge_disputes"))[0][0])


def code_of(r: httpx.Response, status: int) -> str:
    assert r.status_code == status, r.text
    return str(r.json()["details"]["code"])


# ---------------------------------------------------------------- AC1


async def test_ac1_record_and_list_answers(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, _, (over,) = await _overcharged(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    url = disputes_url(over)

    created = await post(client, url, REFUND, finance)
    assert {k: created[k] for k in REFUND} == {**REFUND, "refunded_amount": "21.3500"}
    assert (created["payment_id"], created["currency"], created["version"]) == (over, "USD", 1)
    assert created["archived_at"] is None
    did = created["id"]
    assert await _audits(ws, did) == ["create"]
    assert await _events(ws, did) == [
        (
            "bank_charge_dispute.recorded",
            {
                "payment_id": over,
                "outcome": "refunded",
                "currency": "USD",
                "refunded_amount": "21.3500",
            },
        )
    ]
    listed = ok(await client.get(url, headers=finance))
    assert [d["id"] for d in listed] == [did]

    # One live answer per receipt.
    assert code_of(await client.post(url, json=DECLINE, headers=finance), 409) == "dispute_exists"
    # The refund is in the receipt's currency and at most its bank charges.
    above = {**REFUND, "refunded_amount": "45.01"}
    assert code_of(await client.post(url, json=above, headers=finance), 409) == (
        "refund_above_charges"
    )
    # The refund respects the currency's minor unit (USD 2, JPY 0).
    r = await client.post(url, json={**REFUND, "refunded_amount": "1.2345"}, headers=finance)
    assert code_of(r, 422) == "amount_precision"
    yen = await payment(
        client,
        ws,
        "1000000",
        currency="JPY",
        value_date="2026-11-20",
        bank_charges="4500",
    )
    r = await client.post(
        disputes_url(yen["id"]), json={**REFUND, "refunded_amount": "10.5"}, headers=finance
    )
    assert code_of(r, 422) == "amount_precision"
    yen_refund = await post(
        client, disputes_url(yen["id"]), {**REFUND, "refunded_amount": "1000"}, finance
    )
    assert (yen_refund["currency"], yen_refund["refunded_amount"]) == ("JPY", "1000.0000")
    # A receipt without bank charges (none, or zero) has nothing to dispute.
    acc = await account(client, ws, label="USD other a/c")
    plain = await receipt(client, ws, acc, "2026-11-20", "0")
    r = await client.post(disputes_url(plain), json=REFUND, headers=finance)
    assert code_of(r, 409) == "no_bank_charges"
    await _set_payment(ws, plain, bank_charges=None)
    r = await client.post(disputes_url(plain), json=DECLINE, headers=finance)
    assert code_of(r, 409) == "no_bank_charges"
    # Unknown receipt, unknown answer.
    r = await client.get(disputes_url(str(uuid.uuid4())), headers=finance)
    assert r.status_code == 404, r.text
    r = await client.delete(f"{url}/{uuid.uuid4()}", headers=if_match(finance, 1))
    assert r.status_code == 404, r.text

    # Archive: a stale If-Match fails as the tariff archive does; the right one archives.
    stale = await client.delete(f"{url}/{did}", headers=if_match(finance, 7))
    assert stale.status_code == 412, stale.text
    gone = await client.delete(f"{url}/{did}", headers=if_match(finance, 1))
    assert gone.status_code == 204, gone.text
    again = await client.delete(f"{url}/{did}", headers=if_match(finance, 2))
    assert code_of(again, 409) == "already_archived"
    # An answer of another receipt is not found under this one.
    other = await receipt(client, ws, acc, "2026-11-21", "45.00")
    r = await client.delete(f"{disputes_url(other)}/{did}", headers=if_match(finance, 2))
    assert r.status_code == 404, r.text

    assert ok(await client.get(url, headers=finance)) == []
    # Archived rows are for workspace admins (`ensure_can_see_archived`).
    r = await client.get(url, params={"include_archived": "true"}, headers=finance)
    assert r.status_code == 403, r.text
    every = ok(await client.get(url, params={"include_archived": "true"}, headers=ws.headers()))
    assert [d["id"] for d in every] == [did]
    assert every[0]["archived_at"] is not None
    assert every[0]["version"] == 2
    assert await _audits(ws, did) == ["create", "delete"]
    assert [e[0] for e in await _events(ws, did)] == [
        "bank_charge_dispute.recorded",
        "bank_charge_dispute.archived",
    ]

    # A new answer can then be recorded; the list shows the history, newest first.
    declined = await post(client, url, DECLINE, finance)
    assert (declined["outcome"], declined["refunded_amount"]) == ("declined", None)
    every = ok(await client.get(url, params={"include_archived": "true"}, headers=ws.headers()))
    assert [d["id"] for d in every] == [declined["id"], did]
    assert [d["id"] for d in ok(await client.get(url, headers=finance))] == [declined["id"]]


# ---------------------------------------------------------------- AC2


async def test_ac2_refunded_resolves_recovered(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    _, _, (exact, above, partial) = await _overcharged(client, ws, n=3)
    await fx_rate(client, ws, "USD", "INR", "84.10", "2026-12-08")
    first = await snapshot(client, owner)
    listed = {i["subject"]["id"]: i for i in of_kind(first, "bank_overcharge")}
    assert set(listed) == {exact, above, partial}
    assert {i["amount"] for i in listed.values()} == {"21.3500"}
    assert amounts(first["recovered"]) == []

    await post(client, disputes_url(exact), REFUND, owner)
    # Recorded, the receipt is no longer listed.
    d = await mar(client, owner)
    assert {i["subject"]["id"] for i in of_kind(d, "bank_overcharge")} == {above, partial}

    second = await snapshot(client, owner)
    rows = await _table(ws)
    assert rows[key(exact)][6:9] == (NOW.date(), "recovered", Decimal("21.3500"))
    assert amounts(second["recovered"]) == [("USD", "21.3500", 1)]
    assert second["recovered"]["base"] == "1795.5400"  # 21.35 x 84.10, base to 2 dp

    # More than the overcharge (within the charges) recovers the overcharge; less, the refund.
    await post(client, disputes_url(above), {**REFUND, "refunded_amount": "30.00"}, owner)
    await post(client, disputes_url(partial), {**REFUND, "refunded_amount": "10.00"}, owner)
    third = await snapshot(client, owner)
    rows = await _table(ws)
    assert rows[key(above)][7:9] == ("recovered", Decimal("21.3500"))
    assert rows[key(partial)][7:9] == ("recovered", Decimal("10.0000"))
    assert of_kind(third, "bank_overcharge") == []
    assert amounts(third["recovered"]) == [("USD", "52.7000", 3)]


# ---------------------------------------------------------------- AC3


async def test_ac3_declined_resolves_lost(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    acc, tariff, (declined, silent) = await _overcharged(client, ws, n=2)
    await snapshot(client, owner)
    await post(client, disputes_url(declined), DECLINE, owner)
    after = await snapshot(client, owner)
    assert [i["subject"]["id"] for i in of_kind(after, "bank_overcharge")] == [silent]
    rows = await _table(ws)
    assert rows[key(declined)][7:9] == ("lost", None)
    assert rows[key(silent)][7] is None
    assert amounts(after["recovered"]) == []

    # The tariff archived, a receipt without an answer resolves cleared (as #672); the declined
    # one stays lost.
    r = await client.delete(f"{tariffs_url(acc)}/{tariff['id']}", headers=if_match(owner, 1))
    assert r.status_code == 204, r.text
    await snapshot(client, owner)
    rows = await _table(ws)
    assert rows[key(silent)][7:9] == ("cleared", None)
    assert rows[key(declined)][7:9] == ("lost", None)


# ---------------------------------------------------------------- AC4


async def test_ac4_late_and_withdrawn_answers(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    nightly = MoneyAtRiskSnapshot(ws.sessions)
    acc, tariff, (late, inside) = await _overcharged(client, ws, n=2)
    await snapshot(client, owner)

    # Inside the window: an answer archived while the tariff still applies lists the item again
    # and the snapshot reopens the row.
    made = await post(client, disputes_url(inside), REFUND, owner)
    await snapshot(client, owner)
    assert (await _table(ws))[key(inside)][7:9] == ("recovered", Decimal("21.3500"))
    r = await client.delete(f"{disputes_url(inside)}/{made['id']}", headers=if_match(owner, 1))
    assert r.status_code == 204, r.text
    reopened = await snapshot(client, owner)
    assert inside in {i["subject"]["id"] for i in of_kind(reopened, "bank_overcharge")}
    assert (await _table(ws))[key(inside)][6:9] == (None, None, None)

    # The tariff archived (the item is no longer produced): both rows resolve cleared.
    r = await client.delete(f"{tariffs_url(acc)}/{tariff['id']}", headers=if_match(owner, 1))
    assert r.status_code == 204, r.text
    await snapshot(client, owner)
    rows = await _table(ws)
    assert rows[key(late)][7:9] == ("cleared", None)
    assert rows[key(inside)][7:9] == ("cleared", None)

    # A late refund turns cleared into recovered at the next snapshot.
    answer = await post(client, disputes_url(late), REFUND, owner)
    report = await nightly.snapshot_tenant(ctx, now=NOW)
    assert (report.recovered, report.lost, report.cleared, report.changed) == (1, 0, 0, 1)
    rows = await _table(ws)
    assert rows[key(late)][6:9] == (NOW.date(), "recovered", Decimal("21.3500"))
    assert rows[key(inside)][7:9] == ("cleared", None)
    # A second snapshot the same day changes nothing.
    before = await _table(ws)
    report = await nightly.snapshot_tenant(ctx, now=NOW)
    assert report.changed == 0
    assert await _table(ws) == before

    # The answer withdrawn (the tariff still archived): back to cleared, no recovered amount.
    r = await client.delete(f"{disputes_url(late)}/{answer['id']}", headers=if_match(owner, 1))
    assert r.status_code == 204, r.text
    report = await nightly.snapshot_tenant(ctx, now=NOW)
    assert (report.recovered, report.cleared, report.changed) == (0, 1, 1)
    assert (await _table(ws))[key(late)][6:9] == (NOW.date(), "cleared", None)
    # A late decline turns it lost.
    await post(client, disputes_url(late), DECLINE, owner)
    report = await nightly.snapshot_tenant(ctx, now=NOW)
    assert (report.lost, report.changed) == (1, 1)
    assert (await _table(ws))[key(late)][7:9] == ("lost", None)
    report = await nightly.snapshot_tenant(ctx, now=NOW)
    assert report.changed == 0


# ---------------------------------------------------------------- AC5


async def test_ac5_permissions_tenant_and_entity_scope(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    owner = ws.headers()
    entities = ok(await client.get(ENTITIES, headers=owner))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
    b = ok(
        await client.post(
            ENTITIES,
            json={
                "code": "GUJ",
                "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=owner,
        ),
        201,
    )["id"]
    await _lut(ws, b)
    made: dict[str, str] = {}
    for name, entity in (("a", a), ("b", b)):
        acc = await account(client, ws, label=f"USD {name}", entity_id=entity)
        await post(client, tariffs_url(acc), TARIFF, owner)
        made[name] = await receipt(
            client, ws, acc, "2026-11-15", "45.00", headers=_in(ws, entity).headers()
        )
    url = disputes_url(made["a"])

    # Roles: operations can't read; an admin (no finance:write) can't write.
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(url, headers=ops)).status_code == 403
    admin = await ws.add_member(Role.ADMIN)
    r = await client.post(url, json=REFUND, headers=admin)
    assert r.status_code == 403, r.text
    answer = await post(client, url, REFUND, owner)
    r = await client.delete(f"{url}/{answer['id']}", headers=if_match(admin, 1))
    assert r.status_code == 403, r.text
    assert (await client.get(url, headers=admin)).status_code == 200

    # The trigger set the receipt's entity on a row inserted without one.
    entity_of = await _rows(
        ws,
        "SELECT d.entity_id, p.entity_id FROM bank_charge_disputes d"
        " JOIN payments_received p ON p.id = d.payment_id WHERE d.id = :i",
        i=uuid.UUID(answer["id"]),
    )
    assert entity_of[0][0] == entity_of[0][1] == uuid.UUID(a)

    # Another workspace: 404 on A's receipt, and nothing written.
    theirs = other_ws.headers()
    count = await _count(ws)
    assert (await client.get(url, headers=theirs)).status_code == 404
    r = await client.post(disputes_url(made["b"]), json=REFUND, headers=theirs)
    assert r.status_code == 404, r.text
    r = await client.delete(f"{url}/{answer['id']}", headers=if_match(theirs, 1))
    assert r.status_code == 404, r.text
    assert await _count(ws) == count
    assert int((await _rows(other_ws, "SELECT count(*) FROM bank_charge_disputes"))[0][0]) == 0

    # A finance member limited to entity A: B's receipt is unknown.
    member_a = await _limited(client, ws, a, Role.FINANCE)
    assert [d["id"] for d in ok(await client.get(url, headers=member_a))] == [answer["id"]]
    b_url = disputes_url(made["b"])
    assert (await client.get(b_url, headers=member_a)).status_code == 404
    r = await client.post(b_url, json=REFUND, headers=member_a)
    assert r.status_code == 404, r.text
    assert await _count(ws) == count
    # The owner records B's answer; A's member still can't archive it.
    b_answer = await post(client, b_url, DECLINE, owner)
    r = await client.delete(f"{b_url}/{b_answer['id']}", headers=if_match(member_a, 1))
    assert r.status_code == 404, r.text
