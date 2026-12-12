"""Reports for a member limited to some legal entities (#101, ADR 0130 §3, ADR 0109): every report
in the catalogue, its pages, totals and exported file, come from the member's entities alone; the
SQL carries an explicit `entity_id IN (...)` on every entity-scoped table each source reads; an
unrestricted owner's results don't change. Two entities of one Indian workspace, synthetic data
built through the API in each."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql import operators, visitors
from sqlalchemy.sql.elements import BinaryExpression, ColumnClause
from sqlalchemy.sql.selectable import Alias, TableClause

import app.models  # noqa: F401  (every mapper, for the registry walk below)
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.report_constants import ReportKey
from app.core.reports import CATALOGUE
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.entities import EntityScopedMixin
from app.db.session import tenant_session
from app.models.company import CompanyRegistration
from app.repositories.reports import ReportRepository, ReportSqlContext
from app.repositories.reports.context import BaseRate, DeadlinePeriod
from app.repositories.reports.sources import SOURCES
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import bank, create_lc, create_submission, move, sb_body
from tests.integration.reports.support import (
    API,
    EXPORTS,
    NOW,
    REPORTS,
    SHIP,
    cargo,
    counting,
    export_file,
    fx,
    invoice,
    ok,
    order,
    party,
    product,
    shipment,
    so_line,
)

ENTITIES = f"{API}/entities"
# A row's share of the grand total (sales) depends on which rows the reader sees, by design.
READER_RELATIVE = {"share"}
# --- #314 licences report: reports over records that have no legal entity. The duty-relief
# ledger (`relief_authorisations`) has no `entity_id` and `/licences` is tenant-wide, so the licence
# report is tenant-wide like the ledger it reads (s20 decision on #314, second premise stop). They
# are left out of the entity-scope tests below; `test_tenant_wide_reports_ignore_the_entity_scope`
# covers them.
TENANT_WIDE = frozenset({ReportKey.LICENCES})
ENTITY_SCOPED = [k for k in CATALOGUE if k not in TENANT_WIDE]
# --- end #314
SCOPED_TABLES = frozenset(
    str(m.local_table.name)
    for m in Base.registry.mappers
    if issubclass(m.class_, EntityScopedMixin) and isinstance(m.local_table, TableClause)
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`): what they create lands
    there."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


@dataclass(frozen=True)
class World:
    """One entity's records: their ids (in rows and links) and the text a file shows."""

    buyer: str
    ids: frozenset[str]
    texts: frozenset[str]

    @property
    def marks(self) -> frozenset[str]:
        """What a report row of this entity may show as a whole value: ids, refs, names."""
        return self.ids | self.texts


def _in(ws: Workspace, entity_id: str) -> InEntity:
    return InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity_id
    )


async def _lut(ws: Workspace, entity_id: str) -> None:
    """A live LUT for an Indian entity (its invoices are issued under it, #60)."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        s.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                entity_id=uuid.UUID(entity_id),
                country="IN",
                type_code="LUT",
                number="AD2703260000002",
                valid_to=date(2099, 3, 31),
                print_on_documents=False,
            )
        )


async def _world(client: httpx.AsyncClient, ws: InEntity, tag: str, price: str) -> World:
    """An open, late order; a shipment with cargo, a shipping bill with LEO, an export invoice, an
    incentive claim; an LC on the order drawn through a bank submission. Every report has rows."""
    h = ws.headers()
    mark = f"{tag}-{uuid.uuid4().hex[:6]}"
    buyer_name, product_name, lc_number = f"Buyer-{mark}", f"Solvent-{mark}", f"SYNLC-{mark}"
    buyer = await party(client, ws, buyer_name, ["customer"])
    prod = await product(client, ws, product_name)
    so = await order(client, ws, buyer, [so_line(prod, "1000", price)], ship_by="2026-11-20")
    sid = await shipment(client, ws, buyer, so_id=so["id"])
    await cargo(client, ws, sid, so["lines"][0]["id"], "1000", hs="29141100")
    sb_number = f"{uuid.uuid4().int % 10_000_000:07d}"
    sb = await ok(
        await client.post(
            f"{API}/customs-declarations",
            json=sb_body(
                sid,
                number=sb_number,
                declaration_date="2026-10-14",
                value="12450.00",
                exchange_rate="84.00",
            ),
            headers=h,
        ),
        201,
    )
    await ok(
        await client.post(
            f"{API}/customs-declarations/{sb['id']}/events",
            json={"kind": "leo", "date": "2026-10-15"},
            headers=h,
        ),
        201,
    )
    inv = await invoice(
        client, ws, so["id"], shipment_id=sid, issue_date="2026-10-15", payment_terms_days=30
    )
    # #703: the filed shipping bill opened the RoDTEP claim; fill in what was POSTed before.
    opened = await ok(await client.get(f"{API}/incentives", params={"shipment_id": sid}, headers=h))
    (found,) = [c for c in opened["items"] if c["programme_code"] == "RODTEP"]
    claim = await ok(
        await client.patch(
            f"{API}/incentives/{found['id']}",
            json={
                "declaration_data": {"invoice_value": "12450.00", "invoice_currency": "USD"},
                "currency": "INR",
                "expected_amount": "8715.00",
                "claim_deadline": "2026-12-30",
            },
            headers={**h, "If-Match": f'W/"{found["version"]}"'},
        )
    )
    lc = await create_lc(client, ws, lc_number=lc_number, sales_order_id=so["id"])
    bank_id = await bank(client, ws, name=f"Synthetic Trade Bank {mark}")
    drawn_on = await shipment(client, ws, buyer)
    sub = await create_submission(
        client, ws, bank_id, [drawn_on], route="lc", lc_id=lc["id"], amount="40000"
    )
    r = await move(client, ws, sub, "submitted", date=NOW.date().isoformat())
    assert r.status_code == 200, r.text
    shipments = [await ok(await client.get(f"{SHIP}/{x}", headers=h)) for x in (sid, drawn_on)]
    ids = {
        buyer,
        prod,
        so["id"],
        *(ln["id"] for ln in so["lines"]),
        sid,
        drawn_on,
        sb["id"],
        inv["id"],
        claim["id"],
        lc["id"],
        sub["id"],
    }
    texts = {buyer_name, product_name, lc_number, sb_number, so["ref"], inv["ref"]}
    texts |= {s["ref"] for s in shipments}
    return World(buyer, frozenset(ids), frozenset(texts))


@dataclass(frozen=True)
class Setup:
    a: World
    b: World
    owner: dict[str, str]
    member_a: dict[str, str]
    member_b: dict[str, str]
    entity_a: str
    entity_b: str


async def _restricted(client: httpx.AsyncClient, ws: Workspace, entity_id: str) -> dict[str, str]:
    """A new admin (every report, amounts and costs) limited to one entity."""
    headers = await ws.add_member(Role.ADMIN)
    me = await ok(await client.get(f"{API}/me", headers=headers))
    rows: Any = await ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])
    limited = await ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [entity_id]},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    return headers


async def _setup(client: httpx.AsyncClient, ws: Workspace) -> Setup:
    entities = (await ok(await client.get(ENTITIES, headers=ws.headers())))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
    b = (
        await ok(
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
        )
    )["id"]
    await _lut(ws, b)
    await fx(client, ws, "USD", "INR", "84.00", "2026-11-30")
    world_a = await _world(client, _in(ws, a), "A", "12.4500")
    world_b = await _world(client, _in(ws, b), "B", "20.0000")
    return Setup(
        world_a,
        world_b,
        ws.headers(),
        await _restricted(client, ws, a),
        await _restricted(client, ws, b),
        a,
        b,
    )


async def _run(client: httpx.AsyncClient, headers: dict[str, str], key: str) -> dict[str, Any]:
    """Every page of a report: the rows of all pages, the first page's totals and the rest."""
    data = await ok(await client.get(f"{REPORTS}/{key}", params={"limit": "2"}, headers=headers))
    rows = list(data["rows"])
    cursor = data["next_cursor"]
    while cursor is not None:
        page = await ok(
            await client.get(
                f"{REPORTS}/{key}", params={"limit": "2", "cursor": cursor}, headers=headers
            )
        )
        rows += page["rows"]
        cursor = page["next_cursor"]
    return {**data, "rows": rows, "next_cursor": None}


def _mentions(row: dict[str, Any]) -> set[str]:
    return {str(row["id"]), *(str(v) for v in row["values"].values()), *row["links"].values()}


def _sums(*blocks: dict[str, Any]) -> dict[str, dict[str | None, Decimal | None]]:
    """Totals of several readers added per column and currency (None stays None: no partials)."""
    out: dict[str, dict[str | None, Decimal | None]] = {}
    for block in blocks:
        for column, amounts in block["values"].items():
            col = out.setdefault(column, {})
            for a in amounts:
                dim = a.get("currency") or a.get("unit")
                value = None if a["amount"] is None else Decimal(a["amount"])
                if dim in col:
                    prev = col[dim]
                    col[dim] = None if prev is None or value is None else prev + value
                else:
                    col[dim] = value
    return out


# ---------------------------------------------------------------- AC1: every report, every row


async def test_a_member_limited_to_one_entity_sees_only_its_rows_and_totals_in_every_report(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await _setup(client, ws)
    for key in ENTITY_SCOPED:
        owner = await _run(client, s.owner, key.value)
        mine = await _run(client, s.member_a, key.value)
        theirs = await _run(client, s.member_b, key.value)
        # The fixture is meaningful: both entities have rows in this report.
        assert mine["rows"], key
        assert theirs["rows"], key
        for row in mine["rows"]:
            assert not (_mentions(row) & s.b.marks), (key, row)
            assert _mentions(row) & s.a.marks, (key, row)
        for row in theirs["rows"]:
            assert not (_mentions(row) & s.a.marks), (key, row)
        # Each entity's rows are the owner's rows of that entity, value for value.
        by_id = {r["id"]: r for r in owner["rows"]}
        ids_a, ids_b = {r["id"] for r in mine["rows"]}, {r["id"] for r in theirs["rows"]}
        assert not ids_a & ids_b, key
        assert ids_a | ids_b == set(by_id), key
        for row in mine["rows"] + theirs["rows"]:
            seen = {k: v for k, v in row["values"].items() if k not in READER_RELATIVE}
            full = {k: v for k, v in by_id[row["id"]]["values"].items() if k not in READER_RELATIVE}
            assert seen == full, (key, row["id"])
        # Totals: A's alone; with B's they make the owner's.
        assert mine["totals"]["count"] == len(mine["rows"]), key
        assert mine["totals"]["count"] + theirs["totals"]["count"] == owner["totals"]["count"]
        assert _sums(mine["totals"], theirs["totals"]) == _sums(owner["totals"]), key
        assert mine["totals"]["count"] < owner["totals"]["count"], key


async def test_grouped_totals_and_filters_stay_in_the_members_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await _setup(client, ws)
    grouped = await ok(
        await client.get(
            f"{REPORTS}/receivables-ageing",
            params={"group_by": "customer"},
            headers=s.member_a,
        )
    )
    assert [g["key"] for g in grouped["groups"]] == [s.a.buyer]
    assert grouped["totals"]["count"] == grouped["groups"][0]["count"] == 1
    # Filtering by B's customer finds nothing for A's member (never B's rows).
    flt = await ok(
        await client.get(
            f"{REPORTS}/receivables-ageing",
            params={"filters": f'{{"customer_id": "{s.b.buyer}"}}'},
            headers=s.member_a,
        )
    )
    assert (flt["rows"], flt["totals"]["count"]) == ([], 0)


# ---------------------------------------------------------------- AC2: exports


async def test_a_restricted_members_export_holds_their_entitys_rows_only(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue, storage: FakeStorage
) -> None:
    from datetime import timedelta

    from app.repositories.export import export_scope
    from app.services.export_service import ExportJobs, ExportSettings

    s = await _setup(client, ws)
    settings = ExportSettings(
        max_rows=5000, ttl=timedelta(days=7), signed_url_ttl=timedelta(minutes=15), batch_size=2
    )
    for key in ENTITY_SCOPED:
        job = await ok(
            await client.post(
                EXPORTS, json={"report": key.value, "format": "csv"}, headers=s.member_a
            ),
            202,
        )
        task = queue.enqueued[-1]
        assert task.payload == {"export_id": job["id"]}
        # The worker gets the requester's context through the task headers (`TenantTask`).
        ctx = TenantContext.model_validate(task.ctx.model_dump(mode="json"))
        assert ctx.entity_scope == frozenset({uuid.UUID(s.entity_a)})
        jobs = ExportJobs(export_scope(ws.sessions), storage, settings)
        assert await jobs.run(ctx, uuid.UUID(job["id"])) == "ready", key
        content = (await export_file(ws, storage, job["id"], ".csv")).decode("utf-8-sig")
        cells = {c for r in csv.reader(io.StringIO(content)) for c in r}
        text = "\n".join(cells)
        assert not [t for t in s.b.texts if t in text], key
        assert [t for t in s.a.texts if t in text], key
        done = await ok(await client.get(f"{EXPORTS}/{job['id']}", headers=s.member_a))
        mine = await _run(client, s.member_a, key.value)
        assert done["row_count"] == len(mine["rows"]), key


# ---------------------------------------------------------------- AC4: owners unchanged


# The SQL each source compiles to for an unrestricted reader, pinned from the code before #101
# (merge base 32ea1cbd): `_digest(SOURCES[key](_OWNER_CTX))`. Same SQL over the same rows gives the
# same results, so this is the owner's "before" snapshot that no later edit of this module's sources
# can follow silently. A change that alters an unrestricted reader's SQL on purpose re-pins its key
# (the failure prints the new digest and the SQL). Keys added after #101 aren't pinned.
_BEFORE_101 = {
    "order-book": "91d1b8f3a33bfbc7",
    "shipment-register": "8649d9cfd3250237",
    "pending-documents": "6176274947fb0dca",
    "receivables-ageing": "b239f30ad6036328",
    "realisation-pending": "db9888c98949d49c",
    "incentives-pending": "28e2005b057285e6",
    "export-register": "e046baebdf9bb888",
    "lc": "397a1610694d7d24",
    "sales": "668932274d1bd694",
}
# Rates and realisation periods so the context-dependent parts of each source are in the SQL.
_OWNER_CTX = ReportSqlContext(
    today=date(2026, 12, 1),
    now=datetime(2026, 12, 1, 6, 30, tzinfo=UTC),
    time_zone="Asia/Kolkata",
    base_currency="INR",
    base_digits=2,
    rates={
        "USD": BaseRate(Decimal("84.00"), date(2026, 11, 30)),
        "EUR": BaseRate(Decimal("91.50"), date(2026, 11, 29)),
    },
    periods=(
        DeadlinePeriod(9, None, date(2025, 11, 12)),
        DeadlinePeriod(15, date(2025, 11, 13), None),
    ),
    default_months=9,
)


def _digest(stmt: Any) -> str:
    """The compiled Postgres SQL and its bound values (list values sorted: some come from sets)."""
    compiled = stmt.compile(dialect=postgresql.dialect())
    params = {
        k: sorted(map(repr, v)) if isinstance(v, list | tuple | set | frozenset) else repr(v)
        for k, v in compiled.params.items()
    }
    raw = f"{compiled}\n{json.dumps(params, sort_keys=True)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def test_every_report_has_its_sql_from_before_the_change_pinned() -> None:
    assert set(_BEFORE_101) <= {k.value for k in SOURCES}
    assert _OWNER_CTX.entity_scope is None


@pytest.mark.parametrize("key", sorted(_BEFORE_101))
def test_an_unrestricted_readers_report_sql_is_the_sql_before_the_change(key: str) -> None:
    stmt = SOURCES[ReportKey(key)](_OWNER_CTX)
    got = _digest(stmt)
    assert got == _BEFORE_101[key], f"{key}: {got}\n{stmt.compile(dialect=postgresql.dialect())}"


async def test_an_owners_reports_equal_the_results_before_the_change(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the pinned source SQL above, the owner's results are the ones before the change when
    the engine hands each source the owner's context untouched (no entity scope put in) on every
    page, total and count it runs for them."""
    s = await _setup(client, ws)
    scoped = ReportRepository._scoped
    seen: list[tuple[ReportSqlContext, ReportSqlContext]] = []

    def spy(self: ReportRepository, ctx: ReportSqlContext) -> ReportSqlContext:
        out = scoped(self, ctx)
        seen.append((ctx, out))
        return out

    monkeypatch.setattr(ReportRepository, "_scoped", spy)
    now = {key: await _run(client, s.owner, key.value) for key in ENTITY_SCOPED}
    assert seen
    assert all(out is ctx and ctx.entity_scope is None for ctx, out in seen)
    for key, data in now.items():
        mentioned = {i for r in data["rows"] for i in _mentions(r)}
        assert mentioned & s.a.marks, key
        assert mentioned & s.b.marks, key
    # A member's scope does reach the context (the spy sees it), so the check above can fail.
    seen.clear()
    await _run(client, s.member_a, ReportKey.ORDER_BOOK.value)
    assert seen
    assert all(out.entity_scope == {uuid.UUID(s.entity_a)} for _, out in seen)


# ---------------------------------------------------------------- AC5: the SQL


def _ctx(scope: frozenset[uuid.UUID] | None) -> ReportSqlContext:
    return ReportSqlContext(
        today=date(2026, 12, 1),
        now=datetime(2026, 12, 1, tzinfo=UTC),
        time_zone="UTC",
        base_currency="INR",
        base_digits=2,
        entity_scope=scope,
    )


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


@pytest.mark.parametrize("key", ENTITY_SCOPED)
def test_every_entity_scoped_source_table_carries_the_entity_predicate(key: ReportKey) -> None:
    assert set(SOURCES) == set(CATALOGUE)
    scope = frozenset({uuid.uuid4(), uuid.uuid4()})
    stmt = SOURCES[key](_ctx(scope))
    froms = _scoped_froms(stmt)
    assert froms, key  # every report reads at least one entity-scoped table
    missing = sorted(name for t, name in froms.items() if t not in _entity_predicates(stmt))
    assert missing == [], (key, missing)
    # The predicate holds the member's entities, bound (never inlined).
    compiled = stmt.compile()
    bound = [v for v in compiled.params.values() if isinstance(v, list | tuple)]
    assert sorted(scope) in [sorted(v) for v in bound], key
    # Unrestricted: no entity predicate at all.
    assert _entity_predicates(SOURCES[key](_ctx(None))) == set(), key


# The report's own statements select FROM the source subquery `... ) AS r`. Other statements of the
# request (the cost and margin services of the margin and freight reports, #313) have aliases that
# merely start with "r" (`AS ref`); they are entity-scoped by their own filters and RLS.
_FROM_REPORT = re.compile(r"\) AS r(?![A-Za-z0-9_])")


async def test_the_sql_a_restricted_member_runs_filters_every_scoped_table(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    s = await _setup(client, ws)
    for key in CATALOGUE:
        names = sorted(set(_scoped_froms(SOURCES[key](_ctx(frozenset({uuid.uuid4()})))).values()))
        with counting(api_engine) as statements:
            await ok(await client.get(f"{REPORTS}/{key.value}", headers=s.member_a))
        report_sql = [st for st in statements if _FROM_REPORT.search(st)]
        assert report_sql, key
        for st in report_sql:
            for name in names:
                assert f"{name}.entity_id IN" in st, (key, name)
        with counting(api_engine) as statements:
            await ok(await client.get(f"{REPORTS}/{key.value}", headers=s.owner))
        owner_sql = [st for st in statements if _FROM_REPORT.search(st)]
        assert owner_sql, key
        assert not any(".entity_id IN" in st for st in owner_sql), key


# --- #314 licences report: tenant-wide reports (s20 decision on #314)


async def test_tenant_wide_reports_ignore_the_entity_scope(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A member limited to one entity sees a tenant-wide report exactly as the owner does, as the
    ledger's own list (`/licences`) shows it to them; the catalogue offers no entity filter on it,
    so one sent is refused like any filter the report doesn't have. Nothing else is entity-scoped
    in its SQL."""
    s = await _setup(client, ws)
    assert set(TENANT_WIDE) == {ReportKey.LICENCES}
    numbers = []
    for n in range(2):
        body = {
            "number": f"SYN-TW-{n}-{uuid.uuid4().hex[:6]}",
            "programme_code": "ADVANCE_AUTHORISATION",
            "issued_on": "2026-10-01",
            "import_valid_until": "2027-09-30",
            "eo_due_on": "2028-03-31",
            "currency": "INR",
            "duty_saved": "1000.00",
            "eo_required_value": "100000.00",
            "items": [{"description": "Sorbitol 70%", "unit": "KGM", "allowed_value": "900.00"}],
        }
        numbers.append(
            (await ok(await client.post(f"{API}/licences", json=body, headers=s.owner), 201))[
                "number"
            ]
        )
    for key in TENANT_WIDE:
        # No entity-scoped table in its SQL, restricted or not.
        assert _scoped_froms(SOURCES[key](_ctx(frozenset({uuid.uuid4()})))) == {}
        assert _entity_predicates(SOURCES[key](_ctx(frozenset({uuid.uuid4()})))) == set()
        catalogue = await ok(await client.get(REPORTS, headers=s.member_a))
        entry = next(i for i in catalogue["items"] if i["key"] == key.value)
        assert not [f for f in entry["filters"] if "entity" in f["key"]]
        owner = await _run(client, s.owner, key.value)
        rows = {r["id"]: r["values"] for r in owner["rows"]}
        assert {v["licence"] for v in rows.values()} >= set(numbers)
        for member in (s.member_a, s.member_b):
            seen = await _run(client, member, key.value)
            assert {r["id"]: r["values"] for r in seen["rows"]} == rows, key
            assert seen["totals"] == owner["totals"], key
            ledger = await ok(await client.get(f"{API}/licences", headers=member))
            assert {i["number"] for i in ledger["items"]} == {v["licence"] for v in rows.values()}
        refused = await client.get(
            f"{REPORTS}/{key.value}",
            params={"filters": json.dumps({"entity_id": s.entity_a})},
            headers=s.member_a,
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["details"]["code"] == "unknown_filter"


# --- end #314
