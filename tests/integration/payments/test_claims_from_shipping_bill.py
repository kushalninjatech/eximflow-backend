"""A filed shipping bill opens the shipment's RoDTEP, drawback and IGST refund claims and fills
their claimed amounts (#703, ADR 0104 amendment 2): through the customs API, in the customs
write's transaction. A person's amount wins; a claim in another currency is left alone."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import sb_body, sb_date
from tests.integration.payments.money_support import allocate, get, rows
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    NOW,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
    shipment,
)

DECLARATIONS = f"{API}/customs-declarations"
# 2027: after RoDTEP's end (31 Dec 2026); drawback has no end date.
LATER = datetime(2027, 1, 8, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def _lines(*, drawback: bool = True, rodtep_first: str = "1000.00") -> list[dict[str, Any]]:
    first: dict[str, Any] = {
        "scheme_code": "60",
        "rodtep": True,
        "rodtep_amount": rodtep_first,
        "drawback": True,
        "drawback_serial_no": "0904A",
    }
    if drawback:
        first["drawback_amount"] = "880.00"
    return [
        {
            "description": "Black pepper whole",
            "tariff_code": "09041110",
            "quantity": "950",
            "quantity_unit": "KGM",
            "value": "44000.50",
            "data": first,
        },
        {
            "description": "Pepper powder",
            "tariff_code": "09041200",
            "quantity": "20",
            "quantity_unit": "KGM",
            "value": "1000.00",
            "data": {"scheme_code": "00", "rodtep": True, "rodtep_amount": "234.50"},
        },
    ]


async def _shipped(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    return {"shipment": ship, "invoice": inv}


async def _sb(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, **overrides: Any
) -> dict[str, Any]:
    body = sb_body(shipment_id, lines=_lines())
    body.update(overrides)
    return ok(await client.post(DECLARATIONS, json=body, headers=ws.headers()), 201)


async def _patch_sb(
    client: httpx.AsyncClient, ws: Workspace, sb: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    return ok(
        await client.patch(
            f"{DECLARATIONS}/{sb['id']}", json=body, headers=if_match(ws.headers(), sb["version"])
        )
    )


async def _claims(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    page = await get(client, f"{INCENTIVES}?shipment_id={sid}", ws.headers())
    return {c["programme_code"]: c for c in page["items"]}


async def test_opens_claims_from_filed_sb(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    claims = await _claims(client, ws, sid)
    assert set(claims) == {"RODTEP", "DRAWBACK"}  # LUT: no IGST refund
    for code, amount in (("RODTEP", "1234.5000"), ("DRAWBACK", "880.0000")):
        c = claims[code]
        assert c["status"] in ("eligible", "blocked")
        assert (c["customs_declaration_id"], c["declaration_ref"]) == (sb["id"], sb["number"])
        assert c["declaration_date"] == sb_date().isoformat()
        assert (c["currency"], c["claimed_amount"]) == ("INR", amount)
        assert c["claimed_amount_source"] == "declaration"
        assert c["invoice_id"] == made["invoice"]["id"]  # the shipment's only invoice
        audit = await rows(
            ws,
            "SELECT action, summary FROM audit_log WHERE subject_id = :id ORDER BY created_at",
            id=c["id"],
        )
        assert audit[0][0] == "create"
        assert (
            audit[0][1] == f"{c['programme_name']} claim opened from shipping bill {sb['number']}"
        )
        events = await rows(ws, "SELECT type FROM domain_events WHERE subject_id = :id", id=c["id"])
        assert "incentive.recorded" in {e[0] for e in events}
    assert claims["RODTEP"]["declaration_data"]["rodtep_amount"] == "1234.50"
    assert claims["DRAWBACK"]["declaration_data"]["drawback_claimed"] is True


async def test_draft_opens_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    draft = await _sb(client, ws, sid, number=None, declaration_date=None)
    assert draft["status"] == "draft"
    assert await _claims(client, ws, sid) == {}


async def test_cancelled_sb_opens_and_refills_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    # Filed without drawback: only RoDTEP is opened.
    rodtep_only = [{**ln, "data": {"scheme_code": "00", "rodtep": True,
                                   "rodtep_amount": ln["data"]["rodtep_amount"]}}
                   for ln in _lines()]  # fmt: skip
    sb = await _sb(client, ws, sid, lines=rodtep_only)
    assert set(await _claims(client, ws, sid)) == {"RODTEP"}
    r = await client.post(
        f"{DECLARATIONS}/{sb['id']}/transitions",
        json={"to": "cancelled", "reason": "Raised in error"},
        headers=if_match(ws.headers(), sb["version"]),
    )
    assert r.status_code == 200, r.text
    cancelled = r.json()
    before = (await _claims(client, ws, sid))["RODTEP"]
    assert "declaration_cancelled" in {b["code"] for b in before["blockers"]}
    # Amending the cancelled bill (drawback added, RoDTEP changed) or recording an event on it
    # opens nothing and refills nothing, whether customs accepts the write or refuses it.
    r = await client.patch(
        f"{DECLARATIONS}/{sb['id']}",
        json={"lines": _lines(rodtep_first="1500.00")},
        headers=if_match(ws.headers(), cancelled["version"]),
    )
    assert r.status_code in (200, 409, 422), r.text
    r = await client.post(
        f"{DECLARATIONS}/{sb['id']}/events",
        json={"kind": "amendment", "date": sb_date().isoformat(), "ref": "AMD-2"},
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201, 409, 422), r.text
    after = await _claims(client, ws, sid)
    assert set(after) == {"RODTEP"}
    assert (after["RODTEP"]["claimed_amount"], after["RODTEP"]["claimed_amount_source"]) == (
        before["claimed_amount"],
        before["claimed_amount_source"],
    )
    # A person handing the amount back to the cancelled bill gets nothing refilled.
    back = ok(
        await client.patch(
            f"{INCENTIVES}/{before['id']}",
            json={"claimed_amount": None},
            headers=if_match(ws.headers(), after["RODTEP"]["version"]),
        )
    )
    assert (back["claimed_amount"], back["claimed_amount_source"]) == (None, None)


async def test_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    first = await _claims(client, ws, sid)
    # The same facts again (a note change) and an event: nothing more is opened or changed.
    sb = await _patch_sb(client, ws, sb, {"customs_office": "INNSA1"})
    r = await client.post(
        f"{DECLARATIONS}/{sb['id']}/events",
        json={"kind": "amendment", "date": sb_date().isoformat(), "ref": "AMD-1"},
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201), r.text
    again = await _claims(client, ws, sid)
    assert set(again) == {"RODTEP", "DRAWBACK"}
    assert {k: v["id"] for k, v in again.items()} == {k: v["id"] for k, v in first.items()}
    assert {k: v["version"] for k, v in again.items()} == {
        k: v["version"] for k, v in first.items()
    }
    opened = await rows(
        ws,
        "SELECT count(*) FROM audit_log WHERE summary LIKE :s",
        s=f"% claim opened from shipping bill {sb['number']}",
    )
    assert opened[0][0] == 2


async def test_amendment_updates_declaration_amounts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    # RoDTEP changes (1100 + 234.50), drawback's amount is removed.
    await _patch_sb(client, ws, sb, {"lines": _lines(drawback=False, rodtep_first="1100.00")})
    claims = await _claims(client, ws, sid)
    rodtep, drawback = claims["RODTEP"], claims["DRAWBACK"]
    assert (rodtep["claimed_amount"], rodtep["claimed_amount_source"]) == (
        "1334.5000",
        "declaration",
    )
    assert (drawback["claimed_amount"], drawback["claimed_amount_source"]) == (None, None)
    assert "drawback_amount" not in drawback["declaration_data"]
    for claim, field, before, after in (
        (rodtep, "claimed_amount", "1234.5000", "1334.5000"),
        (drawback, "claimed_amount", "880.0000", None),
        (drawback, "claimed_amount_source", "declaration", None),
    ):
        audit = await rows(
            ws,
            "SELECT changes FROM audit_log WHERE subject_id = :id AND summary LIKE '%from customs'"
            " ORDER BY created_at",
            id=claim["id"],
        )
        assert audit, claim["programme_code"]
        assert audit[-1][0][field] == {"from": before, "to": after}


async def test_manual_status_kept_amount_follows_sb(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    rodtep = (await _claims(client, ws, sid))["RODTEP"]
    assert rodtep["status"] == "eligible", rodtep
    claimed = ok(
        await client.patch(
            f"{INCENTIVES}/{rodtep['id']}",
            json={"status": "claimed"},
            headers=if_match(ws.headers(), rodtep["version"]),
        )
    )
    assert claimed["status"] == "claimed"
    await _patch_sb(client, ws, sb, {"lines": _lines(rodtep_first="1100.00")})
    after = (await _claims(client, ws, sid))["RODTEP"]
    assert after["status"] == "claimed"  # a person's status is never recomputed
    assert (after["claimed_amount"], after["claimed_amount_source"]) == (
        "1334.5000",
        "declaration",
    )


async def test_currency_change_clears_declaration_amount(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    rodtep = (await _claims(client, ws, sid))["RODTEP"]
    assert (rodtep["currency"], rodtep["claimed_amount"]) == ("INR", "1234.5000")
    moved = ok(
        await client.patch(
            f"{INCENTIVES}/{rodtep['id']}",
            json={"currency": "USD"},
            headers=if_match(ws.headers(), rodtep["version"]),
        )
    )
    # The INR amount from the shipping bill is never relabelled USD: it is cleared.
    assert (moved["currency"], moved["claimed_amount"], moved["claimed_amount_source"]) == (
        "USD",
        None,
        None,
    )
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=rodtep["id"],
    )
    assert audit[-1][0]["claimed_amount"] == {"from": "1234.5000", "to": None}
    assert audit[-1][0]["currency"] == {"from": "INR", "to": "USD"}
    # A later amendment leaves the USD claim alone.
    await _patch_sb(client, ws, sb, {"lines": _lines(rodtep_first="1100.00")})
    after = (await _claims(client, ws, sid))["RODTEP"]
    assert (after["currency"], after["claimed_amount"]) == ("USD", None)


async def test_person_amount_wins(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    rodtep = (await _claims(client, ws, sid))["RODTEP"]
    typed = ok(
        await client.patch(
            f"{INCENTIVES}/{rodtep['id']}",
            json={"claimed_amount": "1200.00"},
            headers=if_match(ws.headers(), rodtep["version"]),
        )
    )
    assert (typed["claimed_amount"], typed["claimed_amount_source"]) == ("1200.0000", "person")
    await _patch_sb(client, ws, sb, {"lines": _lines(rodtep_first="1500.00")})
    after = (await _claims(client, ws, sid))["RODTEP"]
    assert (after["claimed_amount"], after["claimed_amount_source"]) == ("1200.0000", "person")
    # Null hands the amount back to the shipping bill.
    back = ok(
        await client.patch(
            f"{INCENTIVES}/{rodtep['id']}",
            json={"claimed_amount": None},
            headers=if_match(ws.headers(), after["version"]),
        )
    )
    assert (back["claimed_amount"], back["claimed_amount_source"]) == ("1734.5000", "declaration")


async def test_other_currency_untouched(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    # A person's USD claim recorded before the shipping bill.
    usd = await post(
        client,
        INCENTIVES,
        {"shipment_id": sid, "programme_code": "RODTEP", "currency": "USD"},
        ws.headers(),
    )
    assert (usd["claimed_amount"], usd["claimed_amount_source"]) == (None, None)
    sb = await _sb(client, ws, sid)
    claims = await _claims(client, ws, sid)
    assert claims["RODTEP"]["id"] == usd["id"]  # not opened twice
    assert claims["RODTEP"]["customs_declaration_id"] == sb["id"]
    assert (claims["RODTEP"]["currency"], claims["RODTEP"]["claimed_amount"]) == ("USD", None)
    assert claims["RODTEP"]["claimed_amount_source"] is None
    assert claims["DRAWBACK"]["claimed_amount"] == "880.0000"  # the missing one was opened


async def test_igst_paid_opens_refund_claim(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(
        client,
        ws,
        sid,
        data={"sb_type": "drawback", "igst_status": "igst_paid", "igst_amount": "18450.00"},
    )
    claims = await _claims(client, ws, sid)
    assert {"IGST_REFUND", "RODTEP", "DRAWBACK"} <= set(claims)
    igst = claims["IGST_REFUND"]
    assert igst["customs_declaration_id"] == sb["id"]
    assert (igst["currency"], igst["claimed_amount"], igst["claimed_amount_source"]) == (
        "INR",
        "18450.0000",
        "declaration",
    )
    assert igst["status"] in ("eligible", "blocked")
    assert igst["declaration_data"]["igst_paid"] is True


async def test_programme_out_of_effect_not_opened(client: httpx.AsyncClient, ws: Workspace) -> None:
    with clock.frozen_at(LATER):
        made = await _shipped(client, ws)
        sid = made["shipment"]["id"]
        await _sb(client, ws, sid, declaration_date=(LATER.date() - timedelta(days=3)).isoformat())
        claims = await _claims(client, ws, sid)
    assert "RODTEP" not in claims  # RoDTEP ended 31 Dec 2026
    assert set(claims) == {"DRAWBACK"}


async def test_realisation_due_date_follows_sb(client: httpx.AsyncClient, ws: Workspace) -> None:
    """The open realisation record takes the amended shipping-bill date through the existing
    hook. Its due date is the IN pack rule's, which counts from the invoice date
    (`RealisationService`: issue date + the pack's months), so it stays where the rule put it."""
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    p = await payment(client, ws, "12450.00")
    await allocate(client, ws, p["id"], made["invoice"]["id"], "12450.00")
    url = f"{REALISATION}?invoice_id={made['invoice']['id']}"
    before = (await get(client, url, ws.headers()))["items"][0]
    assert before["declaration_date"] == sb_date().isoformat()
    new_date = sb_date() - timedelta(days=2)
    await _patch_sb(client, ws, sb, {"declaration_date": new_date.isoformat()})
    after = (await get(client, url, ws.headers()))["items"][0]
    assert after["id"] == before["id"]
    assert after["declaration_date"] == new_date.isoformat()
    issued = date.fromisoformat(made["invoice"]["issue_date"])
    assert after["deadline"] == before["deadline"]
    assert after["deadline"] is not None
    assert date.fromisoformat(after["deadline"]) > issued


async def test_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    await _sb(client, ws, sid)
    mine = await _claims(client, ws, sid)
    other = await make_workspace(country="IN", currency="INR")
    theirs = await _shipped(client, other)
    # Tenant B can't file against A's shipment, and its own SB never touches A's claims.
    r = await client.post(DECLARATIONS, json=sb_body(sid, lines=_lines()), headers=other.headers())
    assert r.status_code in (404, 422), r.text
    await _sb(client, other, theirs["shipment"]["id"], number=mine["RODTEP"]["declaration_ref"])
    still = await _claims(client, ws, sid)
    assert {k: (v["id"], v["version"]) for k, v in still.items()} == {
        k: (v["id"], v["version"]) for k, v in mine.items()
    }
    assert set(await _claims(client, other, theirs["shipment"]["id"])) == {"RODTEP", "DRAWBACK"}
    for claim in mine.values():
        r = await client.get(f"{INCENTIVES}/{claim['id']}", headers=other.headers())
        assert r.status_code == 404, r.text
        r = await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={"claimed_amount": "1.00"},
            headers=if_match(other.headers(), claim["version"]),
        )
        assert r.status_code == 404, r.text
    # Counted in A's own session: B's writes neither added nor removed A's claims.
    ours = await rows(
        ws, "SELECT count(*) FROM incentive_claims WHERE shipment_id = :s", s=uuid.UUID(sid)
    )
    assert ours[0][0] == len(mine) == 2


async def test_viewer_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    await _sb(client, ws, sid)
    rodtep = (await _claims(client, ws, sid))["RODTEP"]
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.patch(
        f"{INCENTIVES}/{rodtep['id']}",
        json={"claimed_amount": "1.00"},
        headers=if_match(viewer, rodtep["version"]),
    )
    assert r.status_code == 403, r.text
