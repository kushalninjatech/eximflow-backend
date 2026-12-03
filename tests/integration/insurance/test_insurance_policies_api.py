"""Insurance policies over HTTP (ADR 0354, INS-01): creating marine and credit policies, the
terms/currency validation codes, buyer limits as child rows, the computed status (and its SQL
filter), list filters and paging, archive/restore with the unique policy number, tenant isolation
(RLS on both tables) and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.insurance import InsuranceBuyerLimit, InsurancePolicy
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, if_match, ok, party

URL = f"{API}/insurance-policies"
USD = "USD"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01 10:00 UTC
        yield


def money(amount: str, currency: str = USD) -> dict[str, str]:
    return {"amount": amount, "currency": currency}


def marine_terms(**kw: Any) -> dict[str, Any]:
    return {
        "clauses": ["icc_a", "war", "strikes"],
        "modes": ["sea"],
        "per_shipment_limit": money("500000.00"),
        "annual_limit": money("10000000.00"),
        "rate_pct": "0.0750",
        "min_premium": money("25.00"),
        "deductible": {"kind": "percent", "amount": None, "percent": "0.5"},
        "uplift_pct": "10",
        "declare_within_days": 0,
        "notice_days": 3,
        **kw,
    }


def marine(**kw: Any) -> dict[str, Any]:
    """The ticket's example body, with changes."""
    return {
        "kind": "marine_open",
        "policy_no": "MOC-2026-001",
        "insurer_name": "Synthetic Marine Insurance",
        "currency": USD,
        "valid_from": "2026-04-01",
        "valid_to": "2027-03-31",
        "marine": marine_terms(),
        **kw,
    }


def credit_terms(**kw: Any) -> dict[str, Any]:
    return {
        "insured_pct": "90",
        "max_credit_days": 90,
        "notification_days": 30,
        "waiting_days": 60,
        "discretionary_limit": money("20000.00"),
        "buyer_limits": [],
        **kw,
    }


def credit(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "credit",
        "policy_no": "CRD-2026-001",
        "insurer_name": "Synthetic Credit Insurance",
        "currency": USD,
        "valid_from": "2026-01-01",
        "valid_to": "2026-12-31",
        "credit": credit_terms(),
        **kw,
    }


async def finance(ws: Workspace) -> dict[str, str]:
    return await ws.add_member(Role.FINANCE)


async def add(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    code: int = 201,
    **extra: str,
) -> dict[str, Any]:
    r = await client.post(URL, json=body or marine(), headers={**headers, **extra})
    return ok(r, code)


# ---------------------------------------------------------------- AC1


async def test_ac1_create_marine(client: httpx.AsyncClient, ws: Workspace) -> None:
    fin = await finance(ws)
    r = await client.post(URL, json=marine(), headers={**fin, "Idempotency-Key": "p1"})
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["status"] == "active"
    assert made["kind"] == "marine_open"
    assert made["declared_total"] == money("0.00")
    assert (made["declarations_count"], made["open_claims_count"]) == (0, 0)
    assert made["credit"] is None
    assert made["version"] == 1
    assert made["archived_at"] is None
    # The terms come back as written, percentages at four decimals and amounts at the minor unit.
    terms = made["marine"]
    assert terms["clauses"] == ["icc_a", "war", "strikes"]
    assert terms["per_shipment_limit"] == money("500000.00")
    assert terms["rate_pct"] == "0.0750"
    assert terms["uplift_pct"] == "10.0000"
    assert terms["deductible"] == {"kind": "percent", "amount": None, "percent": "0.5000"}

    again = await client.post(URL, json=marine(), headers={**fin, "Idempotency-Key": "p1"})
    assert ok(again, 201)["id"] == made["id"]

    fetched = await client.get(f"{URL}/{made['id']}", headers=fin)
    assert ok(fetched) == made
    assert fetched.headers["ETag"] == 'W/"1"'

    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                )
            )
            .scalars()
            .all()
        )
        audit = (
            (await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(made["id"]))))
            .scalars()
            .all()
        )
    assert [e.type for e in events] == ["insurance_policy.created"]
    assert "500000" not in str(events[0].payload)
    assert events[0].payload["policy_no"] == "MOC-2026-001"
    assert [a.action for a in audit] == ["create"]
    assert audit[0].subject_type == "insurance_policy"
    assert audit[0].changes["policy_no"]["to"] == "MOC-2026-001"


async def test_ac1_the_insurer_can_be_a_party_with_the_insurer_role(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    fin = await finance(ws)
    owner = ws.headers()
    insurer = await party(client, ws, "Hanse Marine Synthetic", ["insurer"], country="DE")
    made = await add(
        client,
        fin,
        marine(insurer_party_id=insurer, insurer_name=None, broker_name="Synthetic Broker"),
    )
    assert made["insurer_party_id"] == insurer
    assert made["insurer_name"].startswith("Hanse Marine Synthetic")
    assert made["broker_name"] == "Synthetic Broker"
    # A party without the insurer role, an unknown party and no insurer at all are refused.
    customer = await party(client, ws, "Rhein Chemie Synthetic", ["customer"])
    for body in (
        marine(policy_no="X1", insurer_party_id=customer),
        marine(policy_no="X2", insurer_party_id=str(uuid.uuid4())),
    ):
        refused = await client.post(URL, json=body, headers=fin)
        assert ok(refused, 422)["details"]["code"] == "insurer_party_invalid"
    refused = await client.post(URL, json=marine(policy_no="X3", insurer_name=None), headers=fin)
    assert ok(refused, 422)["details"]["code"] == "insurer_required"
    assert ok(await client.get(f"{URL}/{made['id']}", headers=owner))["id"] == made["id"]


# ---------------------------------------------------------------- AC2


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (marine(marine=None), "policy_terms_mismatch"),
        (marine(credit=credit_terms()), "policy_terms_mismatch"),
        (marine(marine=None, credit=credit_terms()), "policy_terms_mismatch"),
        (marine(kind="marine_single", marine=None), "policy_terms_mismatch"),
        (credit(credit=None), "policy_terms_mismatch"),
        (credit(marine=marine_terms()), "policy_terms_mismatch"),
        (
            marine(marine=marine_terms(per_shipment_limit=money("500000.00", "EUR"))),
            "policy_currency_mismatch",
        ),
        (
            marine(marine=marine_terms(min_premium=money("25.00", "GBP"))),
            "policy_currency_mismatch",
        ),
        (marine(currency="EUR"), "policy_currency_mismatch"),
        (
            credit(credit=credit_terms(discretionary_limit=money("1.00", "EUR"))),
            "policy_currency_mismatch",
        ),
        (marine(valid_to="2026-03-31"), "policy_dates"),
        (marine(currency="ZZZ"), "policy_currency_invalid"),
    ],
)
async def test_ac2_terms_and_currency_validation(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any], code: str
) -> None:
    r = await client.post(URL, json=body, headers=await finance(ws))
    assert ok(r, 422)["details"]["code"] == code
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(InsurancePolicy))).scalar() == 0


async def test_ac2_a_buyer_limit_in_another_currency_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    buyer = await party(client, ws, "Buyer Synthetic", ["customer"])
    body = credit(
        credit=credit_terms(buyer_limits=[{"party_id": buyer, "limit": money("1000", "EUR")}])
    )
    r = await client.post(URL, json=body, headers=await finance(ws))
    assert ok(r, 422)["details"]["code"] == "policy_currency_mismatch"


async def test_ac2_the_same_checks_run_on_a_patch(client: httpx.AsyncClient, ws: Workspace) -> None:
    fin = await finance(ws)
    made = await add(client, fin)
    h = if_match(fin, made["version"])
    # The kind is immutable; a credit block on a marine policy and a new currency under the
    # stored EUR/USD terms are refused.
    for body, code in (
        ({"credit": credit_terms()}, "policy_terms_mismatch"),
        ({"marine": None}, "policy_terms_mismatch"),
        ({"currency": "EUR"}, "policy_currency_mismatch"),
        ({"marine": marine_terms(annual_limit=money("1.00", "EUR"))}, "policy_currency_mismatch"),
        ({"valid_to": "2026-03-31"}, "policy_dates"),
    ):
        r = await client.patch(f"{URL}/{made['id']}", json=body, headers=h)
        assert ok(r, 422)["details"]["code"] == code, body
    r = await client.patch(f"{URL}/{made['id']}", json={"kind": "credit"}, headers=h)
    assert r.status_code == 422
    # Changing the currency together with the terms is fine.
    eur = marine_terms(
        per_shipment_limit=money("400000.00", "EUR"),
        annual_limit=None,
        min_premium=None,
    )
    r = await client.patch(
        f"{URL}/{made['id']}", json={"currency": "EUR", "marine": eur}, headers=h
    )
    assert ok(r)["currency"] == "EUR"


# ---------------------------------------------------------------- AC3


async def test_ac3_credit_buyer_limits(client: httpx.AsyncClient, ws: Workspace) -> None:
    fin = await finance(ws)
    a = await party(client, ws, "Rhein Chemie Synthetic", ["customer"], country="DE")
    b = await party(client, ws, "Kanto Trading Synthetic", ["customer"], country="JP")
    body = credit(
        credit=credit_terms(
            buyer_limits=[
                {
                    "party_id": a,
                    "limit": money("150000.00"),
                    "status": "approved",
                    "valid_to": "2026-12-31",
                },
                {"party_id": b, "limit": money("75000.50")},
            ]
        )
    )
    made = await add(client, fin, body)
    assert made["marine"] is None
    terms = made["credit"]
    assert terms["insured_pct"] == "90.0000"
    assert terms["discretionary_limit"] == money("20000.00")
    limits = {x["party_id"]: x for x in terms["buyer_limits"]}
    assert set(limits) == {a, b}
    assert limits[a]["party_name"].startswith("Rhein Chemie Synthetic")
    assert limits[a]["country"] == "DE"
    assert limits[a]["limit"] == money("150000.00")
    assert limits[a]["status"] == "approved"
    assert limits[a]["valid_to"] == "2026-12-31"
    assert limits[b]["country"] == "JP"
    assert limits[b]["status"] == "pending"
    assert limits[b]["valid_to"] is None
    assert all(uuid.UUID(x["id"]) for x in limits.values())
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = (await s.execute(select(InsuranceBuyerLimit))).scalars().all()
    assert {r.policy_id for r in rows} == {uuid.UUID(made["id"])}
    assert {str(r.party_id) for r in rows} == {a, b}
    assert {r.limit_currency for r in rows} == {USD}

    # Replacing the limits keeps the row of a buyer that stays, drops the one left out and adds new.
    c = await party(client, ws, "Nordsee Handel Synthetic", ["customer"], country="NL")
    patched = ok(
        await client.patch(
            f"{URL}/{made['id']}",
            json={
                "credit": credit_terms(
                    buyer_limits=[
                        {"party_id": a, "limit": money("200000.00"), "status": "approved"},
                        {"party_id": c, "limit": money("5000.00"), "status": "refused"},
                    ]
                )
            },
            headers=if_match(fin, made["version"]),
        )
    )
    after = {x["party_id"]: x for x in patched["credit"]["buyer_limits"]}
    assert set(after) == {a, c}
    assert after[a]["id"] == limits[a]["id"]
    assert after[a]["limit"] == money("200000.00")
    assert after[c]["status"] == "refused"
    assert patched["version"] == made["version"] + 1
    # Editing something else leaves the limits alone.
    noted = ok(
        await client.patch(
            f"{URL}/{made['id']}", json={"notes": "Renewal due"}, headers=if_match(fin, 2)
        )
    )
    assert {x["id"] for x in noted["credit"]["buyer_limits"]} == {x["id"] for x in after.values()}
    assert noted["notes"] == "Renewal due"


async def test_ac3_buyers_must_be_live_parties_and_appear_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    fin = await finance(ws)
    ghost = {"party_id": str(uuid.uuid4()), "limit": money("1.00")}
    r = await client.post(URL, json=credit(credit=credit_terms(buyer_limits=[ghost])), headers=fin)
    assert ok(r, 422)["details"]["code"] == "buyer_not_found"
    buyer = await party(client, ws, "Buyer Synthetic", ["customer"])
    twice = {"party_id": buyer, "limit": money("1.00")}
    r = await client.post(
        URL, json=credit(credit=credit_terms(buyer_limits=[twice, twice])), headers=fin
    )
    assert r.status_code == 422


async def test_ac3_credit_patch_without_buyer_limits_keeps_them(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    fin = await finance(ws)
    a = await party(client, ws, "Keep Buyer Synthetic", ["customer"], country="DE")
    made = await add(
        client,
        fin,
        credit(credit=credit_terms(buyer_limits=[{"party_id": a, "limit": money("9000.00")}])),
    )
    url = f"{URL}/{made['id']}"
    terms = credit_terms(insured_pct="85")
    del terms["buyer_limits"]
    kept = ok(
        await client.patch(url, json={"credit": terms}, headers=if_match(fin, made["version"]))
    )
    assert kept["credit"]["insured_pct"] == "85.0000"
    assert [x["id"] for x in kept["credit"]["buyer_limits"]] == [
        x["id"] for x in made["credit"]["buyer_limits"]
    ]
    # The read shape can be echoed back (id, party_name, country are ignored) ...
    echo = dict(kept["credit"])
    echo["buyer_limits"] = [dict(x) for x in kept["credit"]["buyer_limits"]]
    echoed = ok(
        await client.patch(url, json={"credit": echo}, headers=if_match(fin, kept["version"]))
    )
    assert len(echoed["credit"]["buyer_limits"]) == 1
    # ... and an explicit empty list clears them.
    cleared = ok(
        await client.patch(
            url,
            json={"credit": credit_terms(buyer_limits=[])},
            headers=if_match(fin, echoed["version"]),
        )
    )
    assert cleared["credit"]["buyer_limits"] == []


# ---------------------------------------------------------------- AC4


async def test_ac4_computed_status(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Today is 2026-12-01 in the workspace's zone; the SQL filter and the computed field agree
    on every boundary day."""
    fin = await finance(ws)
    spans = {
        "UP": ("2026-12-02", "2027-12-01", "upcoming"),
        "ACT-START": ("2026-12-01", "2028-12-01", "active"),
        "ACT-31": ("2026-01-01", "2027-01-01", "active"),  # 31 days left
        "EXP-30": ("2026-01-01", "2026-12-31", "expiring"),  # 30 days left
        "EXP-0": ("2026-01-01", "2026-12-01", "expiring"),  # last day
        "DEAD": ("2025-12-01", "2026-11-30", "expired"),
    }
    ids: dict[str, str] = {}
    for no, (start, end, expected) in spans.items():
        made = await add(client, fin, marine(policy_no=no, valid_from=start, valid_to=end))
        assert made["status"] == expected, no
        ids[no] = made["id"]
    for wanted in ("upcoming", "active", "expiring", "expired"):
        page = ok(await client.get(URL, params={"status": wanted}, headers=fin))
        assert {i["policy_no"] for i in page["items"]} == {
            n for n, (_, _, st) in spans.items() if st == wanted
        }, wanted
        assert {i["status"] for i in page["items"]} == {wanted}
    # The day moves on: 2026-12-02 makes EXP-0 expired and UP active.
    with clock.frozen_at(NOW.replace(day=2)):
        moved = {
            i["policy_no"]: i["status"] for i in ok(await client.get(URL, headers=fin))["items"]
        }
    assert moved["EXP-0"] == "expired"
    assert moved["UP"] == "active"
    assert moved["ACT-31"] == "expiring"


async def test_ac4_today_is_the_workspaces_day(client: httpx.AsyncClient, ws: Workspace) -> None:
    """At 2026-12-31 23:30 UTC it is already 1 January 2027 in Auckland."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE tenants SET timezone = 'Pacific/Auckland' WHERE id = :id"),
            {"id": ws.tenant_id},
        )
    fin = await finance(ws)
    with clock.frozen_at(NOW.replace(month=12, day=31, hour=23, minute=30)):
        made = await add(client, fin, marine(valid_from="2027-01-01", valid_to="2028-01-01"))
        assert made["status"] == "active"
        listed = ok(await client.get(URL, params={"status": "active"}, headers=fin))
        assert [i["id"] for i in listed["items"]] == [made["id"]]


# ---------------------------------------------------------------- AC5


async def test_ac5_list_filters_pagination(client: httpx.AsyncClient, ws: Workspace) -> None:
    fin = await finance(ws)
    owner = ws.headers()
    await add(client, fin, marine(policy_no="MOC-AAA", insurer_name="Hanse Marine"))
    await add(
        client,
        fin,
        marine(
            policy_no="SV-100",
            kind="marine_single",
            insurer_name="Pacific Cover",
            valid_to="2027-06-30",
        ),
    )
    await add(client, fin, credit(policy_no="CRD-7", insurer_name="Hanse Credit"))
    archived = await add(
        client, fin, marine(policy_no="OLD-1", valid_from="2025-02-01", valid_to="2026-01-31")
    )
    r = await client.delete(f"{URL}/{archived['id']}", headers=if_match(fin, 1))
    assert r.status_code == 204

    def numbers(page: dict[str, Any]) -> list[str]:
        return [i["policy_no"] for i in page["items"]]

    everything = ok(await client.get(URL, headers=fin))
    assert sorted(numbers(everything)) == ["CRD-7", "MOC-AAA", "SV-100"]
    assert everything["next_cursor"] is None
    # Furthest expiry first.
    assert numbers(everything) == ["SV-100", "MOC-AAA", "CRD-7"]
    for q, expected in (
        ("moc", ["MOC-AAA"]),
        ("SV-1", ["SV-100"]),
        ("hanse", ["MOC-AAA", "CRD-7"]),
        ("pacific", ["SV-100"]),
        ("nothing", []),
        ("%", []),
        ("_", []),
    ):
        found = ok(await client.get(URL, params={"q": q}, headers=fin))
        assert numbers(found) == expected, q
    by_kind = ok(await client.get(URL, params={"kind": "marine_single"}, headers=fin))
    assert numbers(by_kind) == ["SV-100"]
    by_kind = ok(await client.get(URL, params={"kind": "credit"}, headers=fin))
    assert numbers(by_kind) == ["CRD-7"]
    assert (await client.get(URL, params={"kind": "bogus"}, headers=fin)).status_code == 422
    assert (await client.get(URL, params={"status": "bogus"}, headers=fin)).status_code == 422

    # Archived ones need records:archived.
    denied = await client.get(URL, params={"include_archived": "true"}, headers=fin)
    assert denied.status_code == 403
    with_archived = ok(await client.get(URL, params={"include_archived": "true"}, headers=owner))
    assert "OLD-1" in numbers(with_archived)
    assert next(i for i in with_archived["items"] if i["policy_no"] == "OLD-1")["archived_at"]

    # Cursor pagination walks every policy once.
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(5):
        params: dict[str, Any] = {"limit": 2, "include_archived": "true"}
        if cursor:
            params["cursor"] = cursor
        page = ok(await client.get(URL, params=params, headers=owner))
        assert len(page["items"]) <= 2
        seen += numbers(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == ["CRD-7", "MOC-AAA", "OLD-1", "SV-100"]
    bad = await client.get(URL, params={"cursor": "garbage"}, headers=fin)
    assert bad.status_code == 400
    assert (await client.get(URL, params={"limit": 0}, headers=fin)).status_code == 422


# ---------------------------------------------------------------- AC6


async def test_ac6_archive_restore_unique(client: httpx.AsyncClient, ws: Workspace) -> None:
    fin = await finance(ws)
    owner = ws.headers()
    first = await add(client, fin)
    # A live duplicate number is refused, case and all.
    dup = await client.post(URL, json=marine(), headers=fin)
    assert ok(dup, 409)["details"]["code"] == "policy_no_taken"

    # If-Match is required; a stale one is a 412.
    url = f"{URL}/{first['id']}"
    assert (await client.delete(url, headers=fin)).status_code == 428
    assert (await client.delete(url, headers=if_match(fin, 9))).status_code == 412
    gone = await client.delete(url, headers=if_match(fin, 1))
    assert gone.status_code == 204
    assert gone.content == b""

    # Archived: still readable, hidden from the list, closed to writes (409 before the version).
    seen = ok(await client.get(url, headers=fin))
    assert seen["archived_at"] is not None
    assert seen["version"] == 2
    assert ok(await client.get(URL, headers=fin))["items"] == []
    for call in (
        client.patch(url, json={"notes": "x"}, headers=if_match(fin, 1)),
        client.delete(url, headers=if_match(fin, 1)),
    ):
        r = await call
        assert ok(r, 409)["details"]["code"] == "subject_archived"

    # The number is free again, so a new live policy can take it.
    second = await add(client, fin)
    assert second["id"] != first["id"]
    # ... and then the old one can't come back.
    blocked = await client.post(f"{url}/restore", headers=owner)
    assert ok(blocked, 409)["details"]["code"] == "policy_no_taken"
    await client.delete(f"{URL}/{second['id']}", headers=if_match(fin, 1))

    # Restoring is for admins (records:archived): finance members can't.
    assert (await client.post(f"{url}/restore", headers=fin)).status_code == 403
    admin = await ws.add_member(Role.ADMIN)
    restored = await client.post(f"{url}/restore", headers=admin)
    body = ok(restored)
    assert body["archived_at"] is None
    assert body["version"] == 3
    assert restored.headers["ETag"] == 'W/"3"'
    assert [i["id"] for i in ok(await client.get(URL, headers=fin))["items"]] == [first["id"]]
    # Not archived: nothing to restore.
    assert (await client.post(f"{url}/restore", headers=owner)).status_code == 400
    assert (await client.post(f"{URL}/{uuid.uuid4()}/restore", headers=owner)).status_code == 404

    async with tenant_session(ctx(ws), ws.sessions) as s:
        actions = (
            (
                await s.execute(
                    select(AuditLog.action)
                    .where(AuditLog.subject_id == uuid.UUID(first["id"]))
                    .order_by(AuditLog.created_at, AuditLog.id)
                )
            )
            .scalars()
            .all()
        )
        types = (
            (
                await s.execute(
                    select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(first["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert sorted(actions) == ["archive", "create", "restore"]
    assert sorted(types) == [
        "insurance_policy.archived",
        "insurance_policy.created",
        "insurance_policy.restored",
    ]


async def test_ac6_update_with_if_match_and_a_taken_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    fin = await finance(ws)
    one = await add(client, fin, marine(policy_no="P-1"))
    two = await add(client, fin, marine(policy_no="P-2"))
    url = f"{URL}/{two['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=fin)).status_code == 428
    assert (
        await client.patch(url, json={"notes": "x"}, headers=if_match(fin, 7))
    ).status_code == 412
    taken = await client.patch(url, json={"policy_no": "P-1"}, headers=if_match(fin, 1))
    assert ok(taken, 409)["details"]["code"] == "policy_no_taken"
    # Keeping its own number is not a clash; a real change bumps the version once.
    patched = await client.patch(
        url,
        json={
            "policy_no": "P-2",
            "notes": " Renewal due ",
            "broker_name": "Synthetic Broker",
            "marine": marine_terms(notice_days=7),
        },
        headers=if_match(fin, 1),
    )
    body = ok(patched)
    assert (body["version"], body["notes"], body["marine"]["notice_days"]) == (2, "Renewal due", 7)
    assert patched.headers["ETag"] == 'W/"2"'
    # An edit that changes nothing leaves the version (and the audit trail) alone.
    same = await client.patch(url, json={"notes": "Renewal due"}, headers=if_match(fin, 2))
    assert ok(same)["version"] == 2
    cleared = ok(
        await client.patch(url, json={"broker_name": None, "notes": None}, headers=if_match(fin, 2))
    )
    assert (cleared["broker_name"], cleared["notes"], cleared["version"]) == (None, None, 3)
    # The old number moves on once freed.
    ok(
        await client.patch(
            f"{URL}/{one['id']}", json={"policy_no": "P-9"}, headers=if_match(fin, 1)
        )
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        updates = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.subject_id == uuid.UUID(two["id"]), AuditLog.action == "update"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(updates) == 2
    assert any(set(u.changes) >= {"notes", "broker_name", "marine"} for u in updates)


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    fin = await finance(ws)
    buyer = await party(client, ws, "Buyer Synthetic", ["customer"])
    made = await add(
        client,
        fin,
        credit(credit=credit_terms(buyer_limits=[{"party_id": buyer, "limit": money("10.00")}])),
    )
    url = f"{URL}/{made['id']}"

    # Another workspace sees nothing and can change nothing.
    theirs = other_ws.headers()
    assert (await client.get(url, headers=theirs)).status_code == 404
    assert (
        await client.patch(url, json={"notes": "x"}, headers=if_match(theirs, 1))
    ).status_code == 404
    assert (await client.delete(url, headers=if_match(theirs, 1))).status_code == 404
    assert (await client.post(f"{url}/restore", headers=theirs)).status_code == 404
    assert ok(await client.get(URL, headers=theirs))["items"] == []
    # The number is theirs to use.
    ok(await client.post(URL, json=credit(), headers=theirs), 201)
    # Their parties can't be named as buyers or insurers here.
    foreign = await party(client, other_ws, "Foreign Buyer", ["customer"])
    r = await client.post(
        URL,
        json=credit(
            policy_no="C-2",
            credit=credit_terms(buyer_limits=[{"party_id": foreign, "limit": money("1.00")}]),
        ),
        headers=fin,
    )
    assert ok(r, 422)["details"]["code"] == "buyer_not_found"

    # RLS on both tables, below the API.
    for workspace, expected in ((ws, 1), (other_ws, 1)):
        async with tenant_session(ctx(workspace), ws.sessions) as s:
            assert (
                await s.execute(select(func.count()).select_from(InsurancePolicy))
            ).scalar() == expected
    async with tenant_session(ctx(other_ws), ws.sessions) as s:
        assert (
            await s.execute(select(func.count()).select_from(InsuranceBuyerLimit))
        ).scalar() == 0
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (
            await s.execute(select(func.count()).select_from(InsuranceBuyerLimit))
        ).scalar() == 1

    # finance:read for reads, finance:write for writes. Sales and viewers hold neither; an admin
    # reads but doesn't write.
    viewer = await ws.add_member(Role.VIEWER)
    sales = await ws.add_member(Role.SALES)
    admin = await ws.add_member(Role.ADMIN)
    for who in (viewer, sales):
        assert (await client.get(URL, headers=who)).status_code == 403
        assert (await client.get(url, headers=who)).status_code == 403
        assert (await client.post(URL, json=marine(), headers=who)).status_code == 403
        assert (
            await client.patch(url, json={"notes": "x"}, headers=if_match(who, 1))
        ).status_code == 403
        assert (await client.delete(url, headers=if_match(who, 1))).status_code == 403
        assert (await client.post(f"{url}/restore", headers=who)).status_code == 403
    assert (await client.get(url, headers=admin)).status_code == 200
    assert (await client.get(URL, headers=admin)).status_code == 200
    assert (await client.post(URL, json=marine(), headers=admin)).status_code == 403
    assert (
        await client.patch(url, json={"notes": "x"}, headers=if_match(admin, 1))
    ).status_code == 403
    assert (await client.delete(url, headers=if_match(admin, 1))).status_code == 403
    unauth = await client.get(URL)
    assert unauth.status_code == 401
    # Unchanged by all of that.
    assert ok(await client.get(url, headers=fin))["version"] == 1
