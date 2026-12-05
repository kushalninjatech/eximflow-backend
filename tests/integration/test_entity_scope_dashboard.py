"""The owner dashboard for a member limited to some legal entities (#101, ADR 0130 §3, ADR 0123):
every figure, list and alert comes from the member's entities; approvals, which belong to no
entity, are left out for them; the SQL carries the entity predicate on every entity-scoped table;
an unrestricted owner's dashboard doesn't change. Two entities of one Indian workspace, synthetic
data built through the API in each."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Session
from sqlalchemy.sql import operators, visitors
from sqlalchemy.sql.elements import BinaryExpression, ColumnClause
from sqlalchemy.sql.selectable import Alias, TableClause

import app.models  # noqa: F401  (every mapper, for the registry walk below)
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.entities import EntityScopedMixin, set_entity_scope
from app.db.session import tenant_session
from app.models.company import CompanyRegistration
from app.repositories.dashboard import DashboardRepository
from tests.integration.approvals.conftest import make_recipient, proposal, propose
from tests.integration.conftest import Workspace
from tests.integration.money.support import DASHBOARD, fx_rate, receipt_as_advance
from tests.integration.payments.money_support import allocate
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
    # The paid invoice whose realisation record (proceeds in, certificate not done) is open.
    realised: str


def _in(ws: Workspace, entity_id: str) -> InEntity:
    return InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity_id
    )


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _world(client: httpx.AsyncClient, ws: InEntity, k: Decimal) -> World:
    """An open order; an overdue, a current and an old export invoice (proceeds deadline past);
    a paid one whose realisation record is still open past its deadline; a receipt this month, an
    advance held; a blocking shipment. Amounts scale with `k`."""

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
    paid = await invoice(client, ws, so["id"], amount=amount("50"), issue_date="2025-02-01")
    p = await payment(client, ws, amount("50"), value_date="2025-03-01", payer_party_id=cust)
    await allocate(client, ws, p["id"], paid["id"], amount("50"))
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
    invoices = frozenset({overdue["id"], current["id"], old["id"], paid["id"]})
    return World(s["id"], invoices, paid["id"])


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


def _records(d: dict[str, Any]) -> list[tuple[str, Decimal]]:
    """The proceeds list's realisation records: invoice and amount."""
    return [
        (i["invoice_id"], Decimal(i["amount"]))
        for i in d["proceeds"]["items"]
        if i["source"] == "realisation"
    ]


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
    # Realisation records carry no entity: their invoice's decides (#101 review).
    assert _records(mine) == [(s.a.realised, Decimal("50"))]
    assert _records(theirs) == [(s.b.realised, Decimal("100"))]
    assert sorted(_records(owner)) == sorted(_records(mine) + _records(theirs))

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


class _Result:
    def all(self) -> list[Any]:
        return []

    def scalars(self) -> list[Any]:
        return []

    def one(self) -> tuple[int, None, int]:
        return (0, None, 0)


class _Recorder:
    """A stand-in session: keeps each statement a repository method executes, returns no rows."""

    def __init__(self, scope: frozenset[uuid.UUID] | None) -> None:
        self.sync_session = Session()
        set_entity_scope(self.sync_session, scope)
        self.statements: list[Any] = []

    async def execute(self, stmt: Any) -> _Result:
        self.statements.append(stmt)
        return _Result()


_D1, _D2 = date(2026, 11, 1), date(2026, 12, 1)
# Every read of the repository, with fixed arguments.
_READS: dict[str, Callable[[DashboardRepository], Awaitable[Any]]] = {
    "order_book": lambda r: r.order_book(_D2),
    "received": lambda r: r.received(_D1, _D2),
    "due_between": lambda r: r.due_between(_D1, _D2),
    "unmatched_receipts": lambda r: r.unmatched_receipts(),
    "proceeds_invoices": lambda r: r.proceeds_invoices(_D1, limit=50),
    "proceeds_records": lambda r: r.proceeds_records(_D2, limit=20),
    "risk_counts": lambda r: r.risk_counts(),
    "at_risk": lambda r: r.at_risk(limit=5),
    "approvals": lambda r: r.approvals(datetime(2026, 12, 1, 6, 30, tzinfo=UTC)),
}
# The SQL each read compiles to for an unrestricted reader, pinned from the code before #101
# (merge base 32ea1cbd): `_digest` of the read's statement. Same SQL over the same rows gives the
# same figures, so this is the owner's "before" snapshot. A change that alters an unrestricted
# reader's SQL on purpose re-pins its read (the failure prints the new digest and the SQL).
_BEFORE_101 = {
    "order_book": "e81fe8de554e6fc4",
    "received": "6f51f1c402915fb4",
    "due_between": "c19c3ef8bda5f25c",
    "unmatched_receipts": "d1dfc324c25f3c7c",
    "proceeds_invoices": "178cfce1952252a9",
    "proceeds_records": "c7983b6e0274ed3d",
    "risk_counts": "7eebfb453234e015",
    "at_risk": "4518e27e8c508533",
    "approvals": "8de7535295ae2289",
}


def _statement(read: str, scope: frozenset[uuid.UUID] | None) -> Any:
    db = _Recorder(scope)
    asyncio.run(_READS[read](DashboardRepository(db)))  # type: ignore[arg-type]
    (stmt,) = db.statements
    return stmt


def _digest(stmt: Any) -> str:
    """The compiled Postgres SQL and its bound values (list values sorted: some come from sets)."""
    compiled = stmt.compile(dialect=postgresql.dialect())
    params = {
        k: sorted(map(repr, v)) if isinstance(v, list | tuple | set | frozenset) else repr(v)
        for k, v in compiled.params.items()
    }
    raw = f"{compiled}\n{json.dumps(params, sort_keys=True)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


@pytest.mark.parametrize("read", sorted(_BEFORE_101))
def test_an_unrestricted_readers_dashboard_sql_is_the_sql_before_the_change(read: str) -> None:
    stmt = _statement(read, None)
    got = _digest(stmt)
    assert got == _BEFORE_101[read], f"{read}: {got}\n{stmt.compile(dialect=postgresql.dialect())}"


async def test_an_owners_dashboard_equals_the_one_before_the_change(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the pinned SQL above, the owner's dashboard is the one before the change when no read
    adds a predicate for them and the approvals figure is still read."""
    s = await _setup(client, ws)
    in_scope = DashboardRepository._in_scope
    added: list[Any] = []

    def spy(self: DashboardRepository, *models: Any) -> list[Any]:
        out = in_scope(self, *models)
        added.append(out)
        return out

    monkeypatch.setattr(DashboardRepository, "_in_scope", spy)
    for period in ("month", "quarter", "year"):
        added.clear()
        now = ok(await client.get(DASHBOARD, params={"period": period}, headers=s.owner))
        assert added, period
        assert all(out == [] for out in added), period
        assert now["approvals"]["count"] >= 1, period
        assert {i["id"] for i in now["shipments_at_risk"]["items"]} == {s.a.shipment, s.b.shipment}
        assert {i for i, _ in _records(now)} == {s.a.realised, s.b.realised}
    # A member's reads do get the predicate (the spy sees it), so the check above can fail.
    added.clear()
    ok(await client.get(DASHBOARD, headers=s.member_a))
    assert added
    assert all(out for out in added)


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


def _scoped_froms(stmt: Any) -> dict[Any, str]:
    """Every entity-scoped table or alias a statement reads a column of, with its SQL name."""
    out: dict[Any, str] = {}
    for el in visitors.iterate(stmt):
        if isinstance(el, ColumnClause) and el.table is not None:
            t = el.table
            base = t.element if isinstance(t, Alias) else t
            if isinstance(base, TableClause) and base.name in SCOPED_TABLES:
                out[t] = str(getattr(t, "name", ""))
    return out


def _entity_predicates(stmt: Any) -> set[Any]:
    """The tables and aliases that carry `entity_id IN (...)` somewhere in the statement."""
    return {
        el.left.table
        for el in visitors.iterate(stmt)
        if isinstance(el, BinaryExpression)
        and el.operator is operators.in_op
        and isinstance(el.left, ColumnClause)
        and el.left.name == "entity_id"
    }


@pytest.mark.parametrize("read", sorted(set(_READS) - {"approvals"}))
def test_every_entity_scoped_table_a_read_compiles_carries_the_entity_predicate(read: str) -> None:
    """The compiled statement, not its text: a table read through an alias, a subquery or a
    LATERAL join counts too."""
    scope = frozenset({uuid.uuid4(), uuid.uuid4()})
    stmt = _statement(read, scope)
    froms = _scoped_froms(stmt)
    assert froms, read  # every read but approvals reads an entity-scoped table
    missing = sorted(name for t, name in froms.items() if t not in _entity_predicates(stmt))
    assert missing == [], (read, missing)
    bound = [v for v in stmt.compile().params.values() if isinstance(v, list | tuple)]
    assert sorted(scope) in [sorted(v) for v in bound], read
    assert _entity_predicates(_statement(read, None)) == set(), read


def test_the_approvals_read_has_no_entity() -> None:
    """Approvals carry no entity (so the service leaves them out for a restricted member)."""
    assert _scoped_froms(_statement("approvals", frozenset({uuid.uuid4()}))) == {}
