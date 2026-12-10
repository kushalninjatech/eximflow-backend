"""Insurance declarations over HTTP (ADR 0354 "Declarations", #252; INS-01, SHP-03): the values
computed from the policy, the guards and their codes, the status machine and the late flag,
the policy's usage and `policy_in_use`, tenant isolation (RLS), the entity of the shipment,
permissions, If-Match and Idempotency-Key. Synthetic data."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.insurance_declaration import InsuranceDeclaration
from tests.integration.conftest import Workspace
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import (
    API,
    NOW,
    customer,
    if_match,
    ok,
    sales_order,
    shipment,
)

URL = f"{API}/insurance-declarations"
POLICIES = f"{API}/insurance-policies"
USD = "USD"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01 10:00 UTC
        yield


def money(amount: str, currency: str = USD) -> dict[str, str]:
    return {"amount": amount, "currency": currency}


def marine_policy(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "marine_open",
        "policy_no": "MOC-2026-001",
        "insurer_name": "Synthetic Marine Insurance",
        "currency": USD,
        "valid_from": "2026-04-01",
        "valid_to": "2027-03-31",
        "marine": {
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
        },
        **kw,
    }


async def policy(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    return ok(await client.post(POLICIES, json=marine_policy(**kw), headers=ws.headers()), 201)


async def ship(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    return await shipment(client, ws, await customer(client, ws), None, **kw)


def body(pol: dict[str, Any], shp: dict[str, Any], **kw: Any) -> dict[str, Any]:
    """The ticket's example: a FOB declaration of USD 100,000 with USD 4,000 freight."""
    data: dict[str, Any] = {
        "policy_id": pol["id"],
        "shipment_id": shp["id"],
        "buyer_name": "Synthetic Buyer",
        "origin": "Port A",
        "destination": "Port B",
        "mode": "sea",
        "departure_date": "2026-12-12",
        "goods_description": "Industrial chemicals",
        "incoterm": "FOB",
        "invoice_value": money("100000.00"),
        "freight": money("4000.00"),
        **kw,
    }
    return {k: v for k, v in data.items() if v is not None}


async def add(
    client: httpx.AsyncClient,
    ws: Workspace,
    pol: dict[str, Any],
    shp: dict[str, Any],
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    return ok(await client.post(URL, json=body(pol, shp, **kw), headers=ws.headers()), code)


async def move(
    client: httpx.AsyncClient,
    ws: Workspace,
    decl: dict[str, Any],
    to: dict[str, Any],
    code: int = 200,
) -> dict[str, Any]:
    r = await client.post(
        f"{URL}/{decl['id']}/transitions",
        json=to,
        headers=if_match(ws.headers(), decl["version"]),
    )
    return ok(r, code)


def code_of(data: dict[str, Any]) -> str:
    return str(data["details"]["code"])


# ---------------------------------------------------------------- AC1


async def test_ac1_fob_values(client: httpx.AsyncClient, ws: Workspace) -> None:
    pol, shp = await policy(client, ws), await ship(client, ws)
    r = await client.post(URL, json=body(pol, shp), headers=ws.headers())
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["cif_value"] == money("104000.00")
    assert made["insured_value"] == money("114400.00")
    assert made["premium"] == money("85.80")
    assert made["invoice_value"] == money("100000.00")
    assert made["freight"] == money("4000.00")
    assert made["status"] == "draft"
    assert made["late"] is False
    assert (made["over_limit"], made["over_limit_kind"]) == (False, None)
    assert made["ref"].startswith("INSD/")
    assert made["ref"].endswith("/0001")
    assert (made["uplift_pct"], made["rate_pct"]) == ("10.0000", "0.0750")
    assert made["policy_no"] == "MOC-2026-001"
    assert made["shipment_ref"] == shp["ref"]
    assert made["certificate_no"] is None
    assert made["declared_at"] is None
    assert made["declared_by_name"] is None
    assert made["version"] == 1
    got = await client.get(f"{URL}/{made['id']}", headers=ws.headers())
    assert ok(got) == made
    assert got.headers["ETag"] == 'W/"1"'

    # The figures are the server's: a client cannot send them, and the uplift can be overridden.
    r = await client.post(
        URL, json=body(pol, shp, insured_value=money("1.00")), headers=ws.headers()
    )
    assert r.status_code == 422
    second = await ship(client, ws)
    higher = await add(client, ws, pol, second, uplift_pct="20")
    assert higher["insured_value"] == money("124800.00")
    assert higher["premium"] == money("93.60")
    assert higher["ref"].endswith("/0002")

    # `shipment_ref` is derived and ignored when sent. Left out, the buyer, ports and goods come
    # from the shipment; a shipment that has none of them needs them typed (422).
    bare = await ship(client, ws)
    blank = await add(
        client,
        ws,
        pol,
        bare,
        422,
        buyer_name=None,
        origin=None,
        destination=None,
        goods_description=None,
    )
    assert code_of(blank) == "details_required"
    third = await ship(client, ws, pol="INNSA", pod="DEHAM", origin_country="IN")
    line = {
        "description": "Acetone 99.5% min, 160 kg drums",
        "quantity": "1600",
        "quantity_unit": "KGM",
    }
    ok(
        await client.post(f"{API}/shipments/{third['id']}/lines", json=line, headers=ws.headers()),
        201,
    )
    plain = await add(
        client,
        ws,
        pol,
        third,
        shipment_ref="WRONG",
        buyer_name=None,
        origin=None,
        destination=None,
        goods_description=None,
    )
    assert plain["shipment_ref"] == third["ref"] != "WRONG"
    assert plain["buyer_name"].startswith("Rhein Chemie Synthetic")
    assert (plain["origin"], plain["destination"]) == ("INNSA", "DEHAM")
    assert plain["goods_description"] == "Acetone 99.5% min, 160 kg drums"


async def test_ac1_idempotency_key_replays_the_create(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pol, shp = await policy(client, ws), await ship(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": "decl-create-1"}
    first = ok(await client.post(URL, json=body(pol, shp), headers=headers), 201)
    again = ok(await client.post(URL, json=body(pol, shp), headers=headers), 201)
    assert again["id"] == first["id"]
    listed = ok(await client.get(URL, params={"shipment_id": shp["id"]}, headers=ws.headers()))
    assert [x["id"] for x in listed["items"]] == [first["id"]]
    other = await ship(client, ws)
    clash = await client.post(URL, json=body(pol, other), headers=headers)
    assert clash.status_code == 409


async def test_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    pol = await policy(client, ws)
    other_pol = await policy(client, ws, policy_no="MOC-2026-002")
    shipments = [await ship(client, ws) for _ in range(3)]
    a = await add(client, ws, pol, shipments[0], buyer_name="Alpha Traders")
    b = await add(client, ws, pol, shipments[1], buyer_name="Bravo Traders")
    c = await add(client, ws, other_pol, shipments[2], buyer_name="Charlie Traders")
    await move(client, ws, b, {"to": "declared"})

    def ids(page: dict[str, Any]) -> list[str]:
        return [x["id"] for x in page["items"]]

    h = ws.headers()
    assert ids(ok(await client.get(URL, headers=h))) == [c["id"], b["id"], a["id"]]
    assert set(ids(ok(await client.get(URL, params={"policy_id": pol["id"]}, headers=h)))) == {
        a["id"],
        b["id"],
    }
    assert ids(ok(await client.get(URL, params={"status": "declared"}, headers=h))) == [b["id"]]
    assert ids(ok(await client.get(URL, params={"q": "bravo"}, headers=h))) == [b["id"]]
    assert ids(ok(await client.get(URL, params={"q": c["ref"]}, headers=h))) == [c["id"]]
    assert ids(
        ok(await client.get(URL, params={"shipment_id": shipments[0]["id"]}, headers=h))
    ) == [a["id"]]
    first = ok(await client.get(URL, params={"limit": 2}, headers=h))
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    rest = ok(await client.get(URL, params={"limit": 2, "cursor": first["next_cursor"]}, headers=h))
    assert ids(first) + ids(rest) == [c["id"], b["id"], a["id"]]
    assert rest["next_cursor"] is None


# ---------------------------------------------------------------- AC2


async def test_ac2_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    pol, shp = await policy(client, ws), await ship(client, ws)
    credit = await policy(
        client,
        ws,
        kind="credit",
        policy_no="CRD-1",
        marine=None,
        credit={
            "insured_pct": "90",
            "max_credit_days": 90,
            "notification_days": 30,
            "waiting_days": 60,
            "discretionary_limit": None,
            "buyer_limits": [],
        },
    )
    # Not a marine policy; not valid on the sailing date (either side); the mode isn't covered.
    assert code_of(await add(client, ws, credit, shp, 409)) == "policy_not_marine"
    for day in ("2027-04-01", "2026-03-31"):
        assert (
            code_of(await add(client, ws, pol, shp, 409, departure_date=day))
            == "policy_not_valid_on_date"
        )
    assert code_of(await add(client, ws, pol, shp, 409, mode="air")) == "mode_not_covered"
    # Unknown policy or shipment; an archived policy is not usable.
    ghost = {"id": str(uuid.uuid4())}
    assert (await client.post(URL, json=body(ghost, shp), headers=ws.headers())).status_code == 404
    assert (await client.post(URL, json=body(pol, ghost), headers=ws.headers())).status_code == 404
    # Freight: needed for EXW/FCA/FAS/FOB, not for the others.
    for term in ("EXW", "FCA", "FAS", "FOB"):
        r = await add(client, ws, pol, shp, 422, incoterm=term, freight=None)
        assert code_of(r) == "freight_required"
    # Currencies must match the policy's.
    mismatch = await add(client, ws, pol, shp, 422, invoice_value=money("100000.00", "EUR"))
    assert code_of(mismatch) == "declaration_currency_mismatch"
    mismatch = await add(client, ws, pol, shp, 422, freight=money("4000.00", "EUR"))
    assert code_of(mismatch) == "declaration_currency_mismatch"
    # One live declaration per shipment, until it is cancelled.
    first = await add(client, ws, pol, shp)
    assert code_of(await add(client, ws, pol, shp, 409)) == "declaration_exists"
    await move(client, ws, first, {"to": "cancelled", "reason": "Sailing moved"})
    again = await add(client, ws, pol, shp)
    assert again["id"] != first["id"]
    # C- and D-terms don't add freight.
    other = await ship(client, ws)
    cif = await add(client, ws, pol, other, incoterm="CIF", freight=None)
    assert cif["cif_value"] == money("100000.00")
    assert cif["freight"] is None


async def test_the_same_checks_run_on_a_patch(client: httpx.AsyncClient, ws: Workspace) -> None:
    pol, shp = await policy(client, ws), await ship(client, ws)
    made = await add(client, ws, pol, shp)
    url = f"{URL}/{made['id']}"

    def patch(version: int, **kw: Any) -> Any:
        return client.patch(url, json=kw, headers=if_match(ws.headers(), version))

    changed = ok(await patch(1, invoice_value=money("200000.00")))
    assert changed["cif_value"] == money("204000.00")
    assert changed["insured_value"] == money("224400.00")
    assert changed["premium"] == money("168.30")
    assert changed["version"] == 2
    assert code_of(ok(await patch(2, departure_date="2028-01-01"), 409)) == (
        "policy_not_valid_on_date"
    )
    assert code_of(ok(await patch(2, freight=None), 422)) == "freight_required"
    assert code_of(ok(await patch(2, mode="air"), 409)) == "mode_not_covered"
    cif = ok(await patch(2, incoterm="CIF", freight=None))
    assert cif["cif_value"] == money("200000.00")
    assert cif["freight"] is None
    # Nothing to change: same version.
    assert ok(await patch(3))["version"] == 3
    declared = await move(client, ws, cif, {"to": "declared"})
    assert code_of(ok(await patch(declared["version"], buyer_name="Other"), 409)) == (
        "declaration_not_draft"
    )


# ---------------------------------------------------------------- AC3


async def test_ac3_transitions_and_late(client: httpx.AsyncClient, ws: Workspace) -> None:
    pol = await policy(client, ws)  # declare within 0 days of the sailing date
    shp = await ship(client, ws)
    made = await add(client, ws, pol, shp, departure_date="2026-12-12")
    declared = await move(client, ws, made, {"to": "declared"})
    assert declared["status"] == "declared"
    assert datetime.fromisoformat(declared["declared_at"]) == NOW
    assert declared["declared_by_name"]
    assert declared["late"] is False
    assert declared["version"] == 2

    no_number = await client.post(
        f"{URL}/{declared['id']}/transitions",
        json={"to": "certified"},
        headers=if_match(ws.headers(), 2),
    )
    assert code_of(ok(no_number, 422)) == "certificate_no_required"
    blank = await client.post(
        f"{URL}/{declared['id']}/transitions",
        json={"to": "certified", "certificate_no": "   "},
        headers=if_match(ws.headers(), 2),
    )
    assert code_of(ok(blank, 422)) == "certificate_no_required"
    certified = await move(client, ws, declared, {"to": "certified", "certificate_no": "CERT-7781"})
    assert (certified["status"], certified["certificate_no"]) == ("certified", "CERT-7781")
    assert certified["declared_at"] == declared["declared_at"]

    # Certified is final; no way back.
    for to in (
        {"to": "declared"},
        {"to": "cancelled", "reason": "Too late now"},
        {"to": "certified", "certificate_no": "X-1"},
    ):
        assert code_of(await move(client, ws, certified, to, 409)) == (
            "declaration_transition_invalid"
        )
    # A draft can't skip to certified; a cancelled one is final; the reason is 5+ characters.
    other = await ship(client, ws)
    draft = await add(client, ws, pol, other)
    skip = await move(client, ws, draft, {"to": "certified", "certificate_no": "C-1"}, 409)
    assert code_of(skip) == "declaration_transition_invalid"
    r = await client.post(
        f"{URL}/{draft['id']}/transitions",
        json={"to": "cancelled", "reason": "no"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 422
    cancelled = await move(client, ws, draft, {"to": "cancelled", "reason": "Sailing moved"})
    assert (cancelled["status"], cancelled["cancel_reason"]) == ("cancelled", "Sailing moved")
    assert cancelled["late"] is False
    assert code_of(await move(client, ws, cancelled, {"to": "declared"}, 409)) == (
        "declaration_transition_invalid"
    )

    # Late: declared after the sailing date plus the policy's window. A draft whose sailing
    # date has passed is flagged too; declaring on the 14th for a sailing on the 12th is late.
    late_pol = await policy(client, ws, policy_no="MOC-2026-002")
    late_shp = await ship(client, ws)
    late_draft = await add(client, ws, late_pol, late_shp, departure_date="2026-12-12")
    with clock.frozen_at(datetime(2026, 12, 14, 8, 0, tzinfo=UTC)):
        viewed = ok(await client.get(f"{URL}/{late_draft['id']}", headers=ws.headers()))
        assert viewed["late"] is True
        late = await move(client, ws, late_draft, {"to": "declared"})
        assert late["late"] is True
    # The flag follows the declaration date, not the reading date.
    assert ok(await client.get(f"{URL}/{late['id']}", headers=ws.headers()))["late"] is True
    assert ok(await client.get(f"{URL}/{declared['id']}", headers=ws.headers()))["late"] is False

    # A window of 3 days: declared on the 14th for the 12th is on time; the 16th is late.
    window = await policy(
        client,
        ws,
        policy_no="MOC-2026-003",
        marine={**marine_policy()["marine"], "declare_within_days": 3},
    )
    w_ship = await ship(client, ws)
    w_draft = await add(client, ws, window, w_ship, departure_date="2026-12-12")
    with clock.frozen_at(datetime(2026, 12, 15, 8, 0, tzinfo=UTC)):
        assert (await move(client, ws, w_draft, {"to": "declared"}))["late"] is False
    w_ship2 = await ship(client, ws)
    w_draft2 = await add(client, ws, window, w_ship2, departure_date="2026-12-12")
    with clock.frozen_at(datetime(2026, 12, 16, 8, 0, tzinfo=UTC)):
        assert (await move(client, ws, w_draft2, {"to": "declared"}))["late"] is True

    # Audit and events, with no amounts in the events.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            (
                await s.execute(
                    select(DomainEvent)
                    .where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                    .order_by(DomainEvent.created_at, DomainEvent.id)
                )
            )
            .scalars()
            .all()
        )
        audits = (
            (await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(made["id"]))))
            .scalars()
            .all()
        )
    assert [e.type for e in events] == [
        "insurance_declaration.created",
        "insurance_declaration.declared",
        "insurance_declaration.certified",
    ]
    assert "104000" not in str([e.payload for e in events])
    assert {a.action for a in audits} == {"create", "update"}
    assert any("premium" in a.changes for a in audits if a.action == "create")


async def test_archive_is_for_drafts_and_cancelled_ones(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pol, shp = await policy(client, ws), await ship(client, ws)
    made = await add(client, ws, pol, shp)
    url = f"{URL}/{made['id']}"
    declared = await move(client, ws, made, {"to": "declared"})
    blocked = await client.delete(url, headers=if_match(ws.headers(), declared["version"]))
    assert code_of(ok(blocked, 409)) == "declaration_not_archivable"
    cancelled = await move(client, ws, declared, {"to": "cancelled", "reason": "Sailing moved"})
    assert (
        await client.delete(url, headers=if_match(ws.headers(), cancelled["version"]))
    ).status_code == 204
    assert ok(await client.get(URL, headers=ws.headers()))["items"] == []
    # An archived declaration stays readable and read-only; the shipment takes a new one.
    assert ok(await client.get(url, headers=ws.headers()))["archived_at"] is not None
    stuck = await client.patch(url, json={}, headers=if_match(ws.headers(), 99))
    assert stuck.status_code == 409
    fresh = await add(client, ws, pol, shp)
    assert (
        await client.delete(f"{URL}/{fresh['id']}", headers=if_match(ws.headers(), 1))
    ).status_code == 204
    # Archived drafts don't hold the shipment either.
    await add(client, ws, pol, shp)


# ---------------------------------------------------------------- AC4


async def test_ac4_policy_usage_and_in_use(client: httpx.AsyncClient, ws: Workspace) -> None:
    pol = await policy(client, ws)
    purl = f"{POLICIES}/{pol['id']}"

    async def usage() -> tuple[str, int]:
        read = ok(await client.get(purl, headers=ws.headers()))
        return read["declared_total"]["amount"], read["declarations_count"]

    assert await usage() == ("0.00", 0)
    s1, s2, s3 = [await ship(client, ws) for _ in range(3)]
    one = await add(client, ws, pol, s1)
    # A draft isn't declared yet.
    assert await usage() == ("0.00", 0)
    one = await move(client, ws, one, {"to": "declared"})
    assert await usage() == ("114400.00", 1)
    two = await add(client, ws, pol, s2, invoice_value=money("10000.00"), freight=money("0.01"))
    two = await move(client, ws, two, {"to": "declared"})
    await move(client, ws, two, {"to": "certified", "certificate_no": "CERT-2"})
    assert await usage() == ("125400.01", 2)  # 114,400.00 + (10,000.01 x 1.10 = 11,000.01)
    # Cancelled ones don't count.
    three = await add(client, ws, pol, s3)
    three = await move(client, ws, three, {"to": "declared"})
    assert await usage() == ("239800.01", 3)
    await move(client, ws, three, {"to": "cancelled", "reason": "Shipment dropped"})
    assert await usage() == ("125400.01", 2)
    # The list carries the same figures per policy.
    listed = ok(await client.get(POLICIES, headers=ws.headers()))["items"]
    assert listed[0]["declarations_count"] == 2

    # A policy with a live declaration can't be archived; cancelling them frees it.
    version = ok(await client.get(purl, headers=ws.headers()))["version"]
    blocked = await client.delete(purl, headers=if_match(ws.headers(), version))
    data = ok(blocked, 409)
    assert code_of(data) == "policy_in_use"
    assert data["details"]["count"] == 2
    one = ok(await client.get(f"{URL}/{one['id']}", headers=ws.headers()))
    await move(client, ws, one, {"to": "cancelled", "reason": "Sailing moved"})
    still = await client.delete(purl, headers=if_match(ws.headers(), version))
    assert code_of(ok(still, 409)) == "policy_in_use"  # the certified one remains
    # A draft holds the policy too.
    fresh = await policy(client, ws, policy_no="MOC-2026-002")
    d = await add(client, ws, fresh, await ship(client, ws))
    furl = f"{POLICIES}/{fresh['id']}"
    r = await client.delete(furl, headers=if_match(ws.headers(), fresh["version"]))
    assert code_of(ok(r, 409)) == "policy_in_use"
    await move(client, ws, d, {"to": "cancelled", "reason": "Not needed"})
    assert (
        await client.delete(furl, headers=if_match(ws.headers(), fresh["version"]))
    ).status_code == 204


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_permissions_concurrency(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    pol, shp = await policy(client, ws), await ship(client, ws)
    made = await add(client, ws, pol, shp)
    url = f"{URL}/{made['id']}"

    # Another workspace sees nothing and can change nothing.
    theirs = other_ws.headers()
    assert (await client.get(url, headers=theirs)).status_code == 404
    assert (
        await client.patch(url, json={"origin": "x"}, headers=if_match(theirs, 1))
    ).status_code == 404
    assert (
        await client.post(
            f"{url}/transitions", json={"to": "declared"}, headers=if_match(theirs, 1)
        )
    ).status_code == 404
    assert (await client.delete(url, headers=if_match(theirs, 1))).status_code == 404
    assert ok(await client.get(URL, headers=theirs))["items"] == []
    their_pol, their_shp = await policy(client, other_ws), await ship(client, other_ws)
    assert (
        await client.post(URL, json=body(pol, their_shp), headers=theirs)
    ).status_code == 404  # our policy is not theirs
    assert (
        await client.post(URL, json=body(their_pol, shp), headers=theirs)
    ).status_code == 404  # our shipment is not theirs
    ok(await client.post(URL, json=body(their_pol, their_shp), headers=theirs), 201)

    # RLS below the API.
    for workspace in (ws, other_ws):
        async with tenant_session(ctx(workspace), ws.sessions) as s:
            count = (
                await s.execute(select(func.count()).select_from(InsuranceDeclaration))
            ).scalar()
            assert count == 1

    # finance:read reads, finance:write writes. Sales and viewers hold neither; an admin reads.
    viewer = await ws.add_member(Role.VIEWER)
    sales = await ws.add_member(Role.SALES)
    admin = await ws.add_member(Role.ADMIN)
    finance = await ws.add_member(Role.FINANCE)
    for who in (viewer, sales):
        assert (await client.get(URL, headers=who)).status_code == 403
        assert (await client.get(url, headers=who)).status_code == 403
        assert (await client.post(URL, json=body(pol, shp), headers=who)).status_code == 403
        assert (
            await client.patch(url, json={"origin": "x"}, headers=if_match(who, 1))
        ).status_code == 403
        assert (
            await client.post(
                f"{url}/transitions", json={"to": "declared"}, headers=if_match(who, 1)
            )
        ).status_code == 403
        assert (await client.delete(url, headers=if_match(who, 1))).status_code == 403
    assert (await client.get(url, headers=admin)).status_code == 200
    assert (await client.get(URL, headers=admin)).status_code == 200
    assert (await client.post(URL, json=body(pol, shp), headers=admin)).status_code == 403
    assert (
        await client.patch(url, json={"origin": "x"}, headers=if_match(admin, 1))
    ).status_code == 403
    assert (await client.get(URL)).status_code == 401
    # Finance people do both.
    assert (await client.get(url, headers=finance)).status_code == 200
    assert (
        await client.patch(url, json={"origin": "Port Z"}, headers=if_match(finance, 1))
    ).status_code == 200

    # If-Match: required on PATCH, transitions and archive; stale is refused.
    assert (await client.patch(url, json={"origin": "y"}, headers=ws.headers())).status_code == 428
    assert (
        await client.post(f"{url}/transitions", json={"to": "declared"}, headers=ws.headers())
    ).status_code == 428
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    assert (
        await client.patch(url, json={"origin": "y"}, headers=if_match(ws.headers(), 1))
    ).status_code == 412
    assert (
        await client.post(
            f"{url}/transitions", json={"to": "declared"}, headers=if_match(ws.headers(), 1)
        )
    ).status_code == 412
    assert ok(await client.get(url, headers=ws.headers()))["version"] == 2

    # Two creates for one shipment at once: one wins, the other is told it exists.
    race_ship = await ship(client, ws)
    results = await asyncio.gather(
        client.post(URL, json=body(pol, race_ship), headers=ws.headers()),
        client.post(URL, json=body(pol, race_ship), headers=ws.headers()),
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert code_of(loser.json()) == "declaration_exists"
    # Two moves of the same version at once: one wins, the other is stale.
    moves = await asyncio.gather(
        *(
            client.post(
                f"{url}/transitions", json={"to": "declared"}, headers=if_match(ws.headers(), 2)
            )
            for _ in range(2)
        )
    )
    assert sorted(r.status_code for r in moves) == [200, 412]


async def test_the_declaration_follows_its_shipments_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0130: the row's entity comes from the shipment; a member limited to another entity
    can neither see it nor declare that shipment."""
    dxb = await dubai_entity(client, ws)
    pol = await policy(client, ws)
    cust = await customer(client, ws)
    home_so = await sales_order(client, ws, cust)
    dubai_so = await sales_order(client, ws, cust, entity_id=dxb["id"])
    home_shp = await shipment(client, ws, cust, home_so["id"])
    dubai_shp = await shipment(client, ws, cust, dubai_so["id"])
    home = await add(client, ws, pol, home_shp)
    theirs = await add(client, ws, pol, dubai_shp)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = {
            str(i): str(e)
            for i, e in (
                await s.execute(select(InsuranceDeclaration.id, InsuranceDeclaration.entity_id))
            ).all()
        }
        ship_entities = {
            str(i): str(e)
            for i, e in (await s.execute(text("SELECT id, entity_id FROM shipments"))).all()
        }
    assert rows[theirs["id"]] == ship_entities[dubai_shp["id"]] == dxb["id"]
    assert rows[home["id"]] == ship_entities[home_shp["id"]] != dxb["id"]

    ops, member_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    listed = ok(await client.get(URL, headers=ops))
    assert [x["id"] for x in listed["items"]] == [theirs["id"]]
    assert (await client.get(f"{URL}/{home['id']}", headers=ops)).status_code == 404
    other = await shipment(client, ws, cust, home_so["id"])
    assert (await client.post(URL, json=body(pol, other), headers=ops)).status_code == 404
    # The policy's usage adds up every entity, whoever asks.
    await move(client, ws, home, {"to": "declared"})
    seen = ok(await client.get(f"{POLICIES}/{pol['id']}", headers=ops))
    assert seen["declarations_count"] == 1
    assert seen["declared_total"]["amount"] == "114400.00"
    # Archiving the policy sees the entity it can't read, too.
    version = seen["version"]
    blocked = await client.delete(
        f"{POLICIES}/{pol['id']}", headers=if_match(ws.headers(), version)
    )
    assert code_of(ok(blocked, 409)) == "policy_in_use"


async def test_the_table_has_the_one_live_declaration_index_and_the_entity_trigger(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        index = (
            await s.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE indexname = 'uq_insurance_declarations_shipment_live'"
                )
            )
        ).scalar_one()
        triggers = (
            (
                await s.execute(
                    text(
                        "SELECT tgname FROM pg_trigger "
                        "WHERE tgrelid = 'insurance_declarations'::regclass AND NOT tgisinternal"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert "UNIQUE" in index
    assert "status" in index
    assert "archived_at IS NULL" in index
    assert "trg_insurance_declarations_entity" in triggers


async def test_over_limit_is_flagged_and_never_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    terms = {
        **marine_policy()["marine"],
        "per_shipment_limit": money("114400.00"),
        "annual_limit": money("200000.00"),
    }
    pol = await policy(client, ws, marine=terms)
    first = await add(client, ws, pol, await ship(client, ws))  # insured 114,400.00: at the limit
    assert (first["over_limit"], first["over_limit_kind"]) == (False, None)
    big = await add(client, ws, pol, await ship(client, ws), uplift_pct="20")  # 124,800.00
    assert (big["over_limit"], big["over_limit_kind"]) == (True, "per_shipment")
    await move(client, ws, first, {"to": "declared"})
    third = await add(
        client, ws, pol, await ship(client, ws), invoice_value=money("90000.00")
    )  # 103,400.00; 114,400.00 declared + this passes 200,000.00
    assert (third["over_limit"], third["over_limit_kind"]) == (True, "annual")
    listed = ok(await client.get(URL, headers=ws.headers()))["items"]
    assert sum(x["over_limit"] for x in listed) == 2
    cancelled = await move(client, ws, big, {"to": "cancelled", "reason": "Too large"})
    assert cancelled["over_limit"] is False
