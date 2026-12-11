"""Owed by the government over HTTP (#866, HOM-04): a read-only view over money at risk: groups per
programme and scrips, days waiting, figures equal to the underlying claims, the group filter, the
owner dashboard block, permissions, isolation between workspaces and legal entities. Synthetic
data; the clock is frozen at 2026-12-09."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.scrip import Scrip
from tests.integration.alerts.test_alert_kinds_money_lc import _claim
from tests.integration.alerts.test_alerts_api import ENTITIES, _ctx, _in, _lut
from tests.integration.conftest import Workspace
from tests.integration.money.support import DASHBOARD, fx_rate
from tests.integration.money_at_risk.test_money_at_risk_api import (
    MAR,
    _limited,
    _passed_invoice,
    _set_claim,
    _unclaimed,
    amounts,
)
from tests.integration.payments.support import ok
from tests.integration.shipments.conftest import make_shipment

pytestmark = pytest.mark.integration

GOV = f"{MAR}/government"
NOW = datetime(2026, 12, 9, 6, 30, tzinfo=UTC)
TODAY = NOW.date()


def _day(n: int) -> date:
    return TODAY + timedelta(days=n)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _gov(
    client: httpx.AsyncClient, headers: dict[str, str], code: int = 200, **params: Any
) -> dict[str, Any]:
    return ok(await client.get(GOV, params=params, headers=headers), code)


async def _scrip(ws: Workspace, *, issued_on: date, expires_on: date, balance: str) -> str:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        row = Scrip(
            tenant_id=ws.tenant_id,
            number=f"SYN{uuid.uuid4().hex[:10].upper()}",
            pack_code="IN",
            programme_code="RODTEP",
            currency="INR",
            face_value=Decimal(balance),
            issued_on=issued_on,
            expires_on=expires_on,
            utilised_amount=Decimal(0),
            transferred_amount=Decimal(0),
            balance_amount=Decimal(balance),
            status="active",
        )
        s.add(row)
        await s.flush()
        return str(row.id)


async def _four(client: httpx.AsyncClient, ws: Workspace) -> dict[str, str]:
    """The ticket's workspace: RoDTEP eligible, IGST refund claimed in USD, drawback sanctioned,
    one scrip, and an invoice past its proceeds deadline (not the government's money)."""
    shipment = await make_shipment(client, ws)
    rodtep = await _unclaimed(ws, shipment["id"], expected="168500", deadline_in=20)
    await _set_claim(ws, rodtep, declaration_date=date(2026, 11, 9))
    igst = await _claim(
        ws,
        shipment["id"],
        "IGST_REFUND",
        "claimed",
        expected="2000",
        claimed="2000",
        currency="USD",
    )
    await _set_claim(ws, igst, declaration_date=date(2026, 9, 10))
    drawback = await _claim(
        ws,
        shipment["id"],
        "DRAWBACK",
        "sanctioned",
        expected="40000",
        claimed="40000",
        received="0",
    )
    await _set_claim(ws, drawback, created_at=datetime(2026, 10, 1, 6, 0, tzinfo=UTC))
    scrip = await _scrip(
        ws, issued_on=date(2024, 12, 20), expires_on=date(2026, 12, 19), balance="25000"
    )
    invoice = await _passed_invoice(client, ws)
    return {
        "RODTEP": rodtep,
        "IGST_REFUND": igst,
        "DRAWBACK": drawback,
        "SCRIPS": scrip,
        "invoice": invoice,
    }


def _by_subject(page: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["subject"]["id"]: i for i in page["items"]}


# ---------------------------------------------------------------- AC1


async def test_ac1_groups_ages_status_and_next_action(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ids = await _four(client, ws)
    await fx_rate(client, ws, "USD", "INR", "84", _day(-1).isoformat())
    owner = ws.headers()
    d = await _gov(client, owner)
    risk = ok(await client.get(MAR, headers=owner))
    risk_by_key = {i["key"]: i for i in risk["items"]}

    assert d["as_of"] == TODAY.isoformat()
    assert d["base_currency"] == "INR"
    assert d["count"] == 4
    assert {g["group"]: (g["programme_kind"], g["count"]) for g in d["groups"]} == {
        "RODTEP": ("incentive", 1),
        "IGST_REFUND": ("refund", 1),
        "DRAWBACK": ("drawback", 1),
        "SCRIPS": ("scrip", 1),
    }
    names = {g["group"]: g["label"] for g in d["groups"]}
    assert names["RODTEP"].startswith("RoDTEP")
    assert names["IGST_REFUND"] == "IGST refund on exports"
    assert names["DRAWBACK"] == "Duty drawback"
    assert names["SCRIPS"] == "Unused duty-credit scrips"

    # Oldest first: the scrip, the IGST refund, the drawback, the RoDTEP claim.
    assert [(i["group"], i["days_waiting"]) for i in d["items"]] == [
        ("SCRIPS", 719),
        ("IGST_REFUND", 90),
        ("DRAWBACK", 69),
        ("RODTEP", 30),
    ]
    assert d["oldest"] == d["items"][0]
    assert d["oldest"]["subject"]["id"] == ids["SCRIPS"]
    by_group = {i["group"]: i for i in d["items"]}
    assert by_group["SCRIPS"]["waiting_since"] == "2024-12-20"
    assert by_group["SCRIPS"]["days_left"] == 10
    assert (by_group["RODTEP"]["status"], by_group["RODTEP"]["status_label"]) == (
        "eligible",
        "Ready to claim",
    )
    assert by_group["IGST_REFUND"]["status"] == "claimed"
    assert by_group["DRAWBACK"]["status"] == "sanctioned"
    assert by_group["SCRIPS"]["status"] == "active"
    assert all(i["status_label"] for i in d["items"])
    for item in d["items"]:
        line = risk_by_key[item["key"]]
        assert item["explanation"] == line["explanation"]
        assert item["suggested_action"] == line["suggested_action"]
        assert item["kind"] == line["kind"]
        assert item["subject"] == line["subject"]
    # The invoice past its proceeds deadline is the buyer's money, not the government's.
    assert ids["invoice"] not in _by_subject(d)
    assert ids["invoice"] in {i["subject"]["id"] for i in risk["items"]}


# ---------------------------------------------------------------- AC2


async def test_ac2_totals_equal_the_claims_mixed_currencies(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ids = await _four(client, ws)
    owner = ws.headers()

    # No USD rate yet: the USD item has no base amount and the total none.
    d = await _gov(client, owner)
    assert d["missing_rates"] == ["USD"]
    assert d["total"]["base"] is None
    assert d["total"]["missing_rates"] == ["USD"]
    usd = _by_subject(d)[ids["IGST_REFUND"]]
    assert (usd["currency"], usd["amount"], usd["base_amount"]) == ("USD", "2000.0000", None)

    await fx_rate(client, ws, "USD", "INR", "84", _day(-1).isoformat())
    d = await _gov(client, owner)
    risk = ok(await client.get(MAR, headers=owner))
    gov_keys = {i["key"] for i in d["items"]}
    risk_gov = [i for i in risk["items"] if i["subject"]["type"] in ("incentive_claim", "scrip")]
    assert gov_keys == {i["key"] for i in risk_gov}
    assert d["count"] == len(risk_gov) == 4
    assert d["missing_rates"] == []
    assert amounts(d["total"]) == [("INR", "233500.0000", 3), ("USD", "2000.0000", 1)]
    assert Decimal(d["total"]["base"]) == sum(Decimal(i["base_amount"]) for i in risk_gov)
    assert Decimal(d["total"]["base"]) == Decimal(233500 + 2000 * 84)
    for item in d["items"]:
        line = next(r for r in risk_gov if r["key"] == item["key"])
        assert (item["amount"], item["base_amount"]) == (line["amount"], line["base_amount"])
    igst = next(g for g in d["groups"] if g["group"] == "IGST_REFUND")
    assert (amounts(igst["total"]), igst["total"]["base"]) == (
        [("USD", "2000.0000", 1)],
        "168000.0000",
    )
    # The group order: largest base total first.
    assert [g["group"] for g in d["groups"]] == ["RODTEP", "IGST_REFUND", "DRAWBACK", "SCRIPS"]


# ---------------------------------------------------------------- AC3


async def test_ac3_group_filter_and_cap(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _four(client, ws)
    await fx_rate(client, ws, "USD", "INR", "84", _day(-1).isoformat())
    owner = ws.headers()
    d = await _gov(client, owner, group=["RODTEP", "SCRIPS"])
    assert sorted(i["group"] for i in d["items"]) == ["RODTEP", "SCRIPS"]
    assert d["count"] == 2
    assert amounts(d["total"]) == [("INR", "193500.0000", 2)]
    assert d["oldest"]["group"] == "SCRIPS"
    assert len(d["groups"]) == 4  # the group list ignores the filter
    assert d["truncated"] is False

    nothing = await _gov(client, owner, group=["NOT_A_GROUP"])
    assert nothing["items"] == []
    assert nothing["count"] == 0
    assert nothing["oldest"] is None
    assert nothing["total"]["amounts"] == []
    assert Decimal(nothing["total"]["base"]) == 0
    # The cap itself (201 lines) is tested without a database:
    # tests/services/test_government_owed.py::test_cap_keeps_totals_over_all_lines.


# ---------------------------------------------------------------- AC4


async def test_ac4_dashboard_block(client: httpx.AsyncClient, ws: Workspace) -> None:
    empty = ok(await client.get(DASHBOARD, headers=ws.headers()))["owed_by_government"]
    assert (empty["count"], empty["oldest"], empty["href"]) == (
        0,
        None,
        "/money-at-risk?view=government",
    )

    await _four(client, ws)
    await fx_rate(client, ws, "USD", "INR", "84", _day(-1).isoformat())
    owner = ws.headers()
    gov = await _gov(client, owner)
    d = ok(await client.get(DASHBOARD, headers=owner))
    block = d["owed_by_government"]
    assert block["total"] == gov["total"]
    assert block["count"] == gov["count"] == 4
    assert block["href"] == "/money-at-risk?view=government"
    oldest = gov["oldest"]
    assert block["oldest"] == {
        "subject": oldest["subject"],
        "group_label": oldest["group_label"],
        "days_waiting": oldest["days_waiting"],
        "currency": oldest["currency"],
        "amount": oldest["amount"],
    }

    ops = await ws.add_member(Role.OPERATIONS)
    hidden = ok(await client.get(DASHBOARD, headers=ops))
    assert hidden["owed_by_government"] is None


# ---------------------------------------------------------------- AC5


async def test_ac5_permissions_tenant_and_entity_scope(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    entities = ok(await client.get(ENTITIES, headers=ws.headers()))["items"]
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
            headers=ws.headers(),
        ),
        201,
    )["id"]
    await _lut(ws, b)
    claims: dict[str, str] = {}
    for name, entity in (("a", a), ("b", b)):
        shipment = await make_shipment(client, _in(ws, entity))
        claims[name] = await _claim(
            ws,
            shipment["id"],
            "RODTEP",
            "claimed",
            expected="100",
            claimed="100",
            entity_id=uuid.UUID(entity),
        )
    scrip = await _scrip(ws, issued_on=_day(-200), expires_on=_day(10), balance="30000")
    owner = ws.headers()

    everything = _by_subject(await _gov(client, owner))
    assert {claims["a"], claims["b"], scrip} <= set(everything)

    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(GOV, headers=ops)).status_code == 403
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(GOV, headers=viewer)).status_code == 403

    member_a = await _limited(client, ws, a, Role.FINANCE)
    mine = await _gov(client, member_a)
    seen = set(_by_subject(mine))
    assert claims["a"] in seen
    assert not seen & {claims["b"], scrip}
    assert "SCRIPS" not in {g["group"] for g in mine["groups"]}

    theirs = await _gov(client, other_ws.headers())
    assert theirs["items"] == []
    assert theirs["count"] == 0
    assert theirs["groups"] == []
    assert theirs["total"]["amounts"] == []
    assert Decimal(theirs["total"]["base"]) == 0
