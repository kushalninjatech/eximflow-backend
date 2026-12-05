"""The owner dashboard for a member limited to some legal entities (#101, ADR 0130 §3, ADR 0123):
every figure, list and alert comes from the member's entities; approvals, which belong to no
entity, are left out for them; the SQL carries the entity predicate on every entity-scoped table;
an unrestricted owner's dashboard doesn't change. Two entities of one Indian workspace, synthetic
data built through the API in each."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.selectable import TableClause

import app.models  # noqa: F401  (every mapper, for the registry walk below)
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.entities import EntityScopedMixin
from app.db.session import tenant_session
from app.models.company import CompanyRegistration
from app.repositories.dashboard import DashboardRepository
from tests.integration.approvals.conftest import make_recipient, proposal, propose
from tests.integration.conftest import Workspace
from tests.integration.money.support import DASHBOARD, fx_rate, receipt_as_advance
from tests.integration.payments.support import (
    API,
    NOW,
    customer,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)
from tests.integration.test_query_counts import counting

ENTITIES = f"{API}/entities"
SCOPED_TABLES = frozenset(
    str(m.local_table.name)
    for m in Base.registry.mappers
    if issubclass(m.class_, EntityScopedMixin) and isinstance(m.local_table, TableClause)
)
# Money figures of the dashboard, by path.
FIGURES = (
    ("order_book", "value"),
    ("order_book", "invoiced"),
    ("order_book", "balance"),
    ("cash", "received"),
    ("cash", "expected_next_30_days"),
    ("cash", "advances_held"),
    ("cash", "unmatched_receipts"),
    ("overdue", "total"),
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`)."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


@dataclass(frozen=True)
class World:
    shipment: str
    invoices: frozenset[str]


def _in(ws: Workspace, entity_id: str) -> InEntity:
    return InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity_id
    )


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _world(client: httpx.AsyncClient, ws: InEntity, k: Decimal) -> World:
    """An open order; an overdue, a current and an old export invoice (proceeds deadline past);
    a receipt this month, an advance held; a blocking shipment. Amounts scale with `k`."""

    def amount(v: str) -> str:
        return f"{Decimal(v) * k:.2f}"

    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, price=f"{Decimal('12.45') * k:.4f}")
    overdue = await invoice(
        client, ws, so["id"], amount=amount("1000"), issue_date="2026-08-01", due_date="2026-08-15"
    )
    current = await invoice(
        client, ws, so["id"], amount=amount("2000"), issue_date="2026-11-20", due_date="2026-12-20"
    )
    old = await invoice(client, ws, so["id"], amount=amount("100"), issue_date="2025-01-15")
    await payment(client, ws, amount("500"), value_date="2026-12-01", payer_party_id=cust)
    await receipt_as_advance(client, ws, so["id"], amount("300"), value_date="2026-11-30")
    s = await shipment(client, ws, cust, None)
    async with tenant_session(_ctx(ws), ws.sessions) as session:
        await session.execute(
            text(
                "UPDATE shipments SET risk_level = 'blocking', risk_reasons = "
                '\'[{"code": "cutoff_missed", "message": "SI cut-off missed"}]\'::jsonb'
                " WHERE id = :id"
            ),
            {"id": s["id"]},
        )
    return World(s["id"], frozenset({overdue["id"], current["id"], old["id"]}))


async def _lut(ws: Workspace, entity_id: str) -> None:
    """A live LUT for an Indian entity (its invoices are issued under it, #60)."""
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        s.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                entity_id=uuid.UUID(entity_id),
                country="IN",
                type_code="LUT",
                number="AD2703260000003",
                valid_to=date(2099, 3, 31),
                print_on_documents=False,
            )
        )


async def _restricted(client: httpx.AsyncClient, ws: Workspace, entity_id: str) -> dict[str, str]:
    """A new admin (finance amounts visible) limited to one entity."""
    headers = await ws.add_member(Role.ADMIN)
    me = ok(await client.get(f"{API}/me", headers=headers))
    rows: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])
    limited = ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [entity_id]},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    return headers


@dataclass(frozen=True)
class Setup:
    a: World
    b: World
    owner: dict[str, str]
    member_a: dict[str, str]
    member_b: dict[str, str]


async def _setup(client: httpx.AsyncClient, ws: Workspace) -> Setup:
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
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    world_a = await _world(client, _in(ws, a), Decimal(1))
    world_b = await _world(client, _in(ws, b), Decimal(2))
    # A pending approval: workspace-wide, no entity.
    await propose(ws, proposal(await make_recipient(ws)))
    return Setup(
        world_a,
        world_b,
        ws.headers(),
        await _restricted(client, ws, a),
        await _restricted(client, ws, b),
    )


def _figure(d: dict[str, Any], path: tuple[str, str]) -> dict[str, tuple[Decimal, int]]:
    fig = d[path[0]][path[1]]
    return {a["currency"]: (Decimal(a["amount"]), int(a["count"])) for a in fig["amounts"]}


def _added(*figs: dict[str, tuple[Decimal, int]]) -> dict[str, tuple[Decimal, int]]:
    out: dict[str, tuple[Decimal, int]] = {}
    for fig in figs:
        for cur, (amt, n) in fig.items():
            was = out.get(cur, (Decimal(0), 0))
            out[cur] = (was[0] + amt, was[1] + n)
    return out


def _counts(d: dict[str, Any]) -> dict[str, int]:
    return {
        "open_orders": d["order_book"]["open_orders"],
        "delayed": d["order_book"]["delayed"],
        "unpriced": d["order_book"]["unpriced"],
        "overdue": d["overdue"]["count"],
        **{f"bucket_{b['bucket']}": b["count"] for b in d["overdue"]["buckets"]},
        "at_risk": d["shipments_at_risk"]["count"],
        "blocking": d["shipments_at_risk"]["blocking"],
        "watch": d["shipments_at_risk"]["watch"],
        "proceeds_passed": d["proceeds"]["passed"],
        "proceeds_near": d["proceeds"]["near"],
    }


# ---------------------------------------------------------------- AC3


async def test_a_member_limited_to_one_entity_sees_only_its_figures_lists_and_alerts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await _setup(client, ws)
    owner = ok(await client.get(DASHBOARD, headers=s.owner))
    mine = ok(await client.get(DASHBOARD, headers=s.member_a))
    theirs = ok(await client.get(DASHBOARD, headers=s.member_b))
    assert mine["amounts_visible"] is True

    # Figures: A's alone (the fixture's amounts), and with B's they make the owner's.
    assert _figure(mine, ("order_book", "value")) == {"USD": (Decimal("12450"), 1)}
    assert _figure(mine, ("cash", "received")) == {"USD": (Decimal("500"), 1)}
    assert _figure(mine, ("cash", "expected_next_30_days")) == {"USD": (Decimal("2000"), 1)}
    assert _figure(mine, ("cash", "advances_held")) == {"USD": (Decimal("300"), 1)}
    assert _figure(mine, ("cash", "unmatched_receipts")) == {"USD": (Decimal("500"), 1)}
    assert _figure(theirs, ("order_book", "value")) == {"USD": (Decimal("24900"), 1)}
    for path in FIGURES:
        assert _figure(mine, path), path
        assert _added(_figure(mine, path), _figure(theirs, path)) == _figure(owner, path), path
    for b_mine, b_theirs, b_owner in zip(
        mine["overdue"]["buckets"],
        theirs["overdue"]["buckets"],
        owner["overdue"]["buckets"],
        strict=True,
    ):
        both = _added(
            _figure({"x": b_mine}, ("x", "figure")), _figure({"x": b_theirs}, ("x", "figure"))
        )
        assert both == _figure({"x": b_owner}, ("x", "figure")), b_owner["bucket"]
    counts_a, counts_b, counts_owner = _counts(mine), _counts(theirs), _counts(owner)
    assert {k: counts_a[k] + counts_b[k] for k in counts_a} == counts_owner
    assert counts_a["open_orders"] == counts_a["at_risk"] == counts_a["blocking"] == 1

    # Lists: A's records only.
    assert [i["id"] for i in mine["shipments_at_risk"]["items"]] == [s.a.shipment]
    assert {i["invoice_id"] for i in mine["proceeds"]["items"]} <= s.a.invoices
    assert mine["proceeds"]["items"]
    assert {i["invoice_id"] for i in owner["proceeds"]["items"]} & s.b.invoices

    # Alerts: from A's records; approvals belong to no entity, so they are left out.
    blocking = [a for a in mine["alerts"] if a["code"] == "shipment_blocking"]
    assert [a["link"]["subject_id"] for a in blocking] == [s.a.shipment]
    owner_blocking = {
        a["link"]["subject_id"] for a in owner["alerts"] if a["code"] == "shipment_blocking"
    }
    assert owner_blocking == {s.a.shipment, s.b.shipment}
    assert owner["approvals"]["count"] >= 1
    assert mine["approvals"] == {"count": 0, "oldest_at": None, "waiting_over_a_day": 0}
    assert theirs["approvals"]["count"] == 0
    assert "approvals_waiting" not in {a["code"] for a in mine["alerts"]}


# ---------------------------------------------------------------- AC4


async def test_an_owners_dashboard_equals_the_one_before_the_change(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = await _setup(client, ws)
    for period in ("month", "quarter", "year"):
        now = ok(await client.get(DASHBOARD, params={"period": period}, headers=s.owner))
        with monkeypatch.context() as m:
            # The repository as it was: no explicit entity predicate.
            m.setattr(DashboardRepository, "_in_scope", lambda self, *models: [])
            before = ok(await client.get(DASHBOARD, params={"period": period}, headers=s.owner))
        assert now == before, period
    assert now["approvals"]["count"] >= 1
    assert {i["id"] for i in now["shipments_at_risk"]["items"]} == {s.a.shipment, s.b.shipment}


# ---------------------------------------------------------------- the SQL


async def test_every_dashboard_read_of_entity_records_carries_the_entity_predicate(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    s = await _setup(client, ws)
    with counting(api_engine) as statements:
        ok(await client.get(DASHBOARD, headers=s.member_a))
    checked = 0
    for st in statements:
        for table in SCOPED_TABLES:
            if re.search(rf"\b(FROM|JOIN) {table}\b", st):
                checked += 1
                assert f"{table}.entity_id IN" in st, (table, st)
    assert checked >= 9  # order book (2), cash (4), ageing, proceeds (2), shipments (2)...
    # No approvals query for a restricted member.
    assert not [st for st in statements if re.search(r"\bFROM approvals\b", st)]
    with counting(api_engine) as statements:
        ok(await client.get(DASHBOARD, headers=s.owner))
    assert not [st for st in statements if ".entity_id IN" in st]
    assert [st for st in statements if re.search(r"\bFROM approvals\b", st)]
