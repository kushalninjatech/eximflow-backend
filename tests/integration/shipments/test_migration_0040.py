"""Migration 0040 (ADR 0071): every existing stage maps to the four tracks, the status and the
phase; saved views move from `stage` to `phase`; the downgrade maps back to the same stages.

Runs on its own fresh database (like `tests/integration/test_migrations.py`): upgrade to 0040's
parent, seed shipments in every old stage as the superuser (RLS is FORCEd), upgrade to 0040 and
check, downgrade to the parent and check again.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.constants import TradeDirection
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentPhase,
    ShipmentStatus,
)
from app.core.shipment_status import TrackSnapshot, legacy_stage, phase_of
from tests.integration.test_migrations import ROOT, _admin, _with_db

T0 = datetime(2026, 11, 1, tzinfo=UTC)
TENANT_IN, TENANT_DE = uuid.uuid4(), uuid.uuid4()


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0040_{uuid.uuid4().hex[:8]}"
    superuser = _with_db(
        stack_settings.postgres_migrate_dsn,
        user="postgres",
        password="postgres",
        database="postgres",
    )
    asyncio.run(_admin(superuser, f"CREATE DATABASE {name} OWNER eximflow_owner"))
    target_super = _with_db(
        stack_settings.postgres_migrate_dsn, user="postgres", password="postgres", database=name
    )
    asyncio.run(
        _admin(
            target_super,
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(
        _with_db(
            stack_settings.postgres_migrate_dsn,
            user="eximflow_owner",
            password="eximflow_owner",
            database=name,
        )
    )
    yield cfg, target_super
    asyncio.run(_admin(superuser, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _run(dsn: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


# (key, trade direction, stage, previous stage, facts) -> expected tracks after the upgrade.
CASES: list[tuple[str, str, str, str | None, set[str], dict[str, str]]] = [
    ("planning", "export", "planning", None, set(), {"ops": "planning", "doc": "not_started",
     "reg": "not_started", "status": "open", "phase": "planning"}),
    ("booking_requested", "export", "booking", None, {"booking"}, {"ops": "planning",
     "doc": "not_started", "reg": "not_started", "status": "open", "phase": "planning"}),
    ("booking_confirmed", "export", "booking", None, {"confirmed"}, {"ops": "booked",
     "doc": "not_started", "reg": "not_started", "status": "open", "phase": "pre_shipment"}),
    ("docs", "export", "docs", None, {"confirmed"}, {"ops": "booked", "doc": "in_progress",
     "reg": "not_started", "status": "open", "phase": "pre_shipment"}),
    ("customs", "export", "customs", None, {"confirmed"}, {"ops": "booked",
     "doc": "in_progress", "reg": "filed", "status": "open", "phase": "pre_shipment"}),
    ("at_sea", "export", "at_sea", None, {"confirmed"}, {"ops": "sailed", "doc": "in_progress",
     "reg": "cleared", "status": "open", "phase": "in_transit"}),
    ("at_sea_import", "import", "at_sea", None, set(), {"ops": "sailed",
     "doc": "in_progress", "reg": "filed", "status": "open", "phase": "in_transit"}),
    ("arrived_import_cleared", "import", "arrived", None, {"import_cleared"}, {"ops": "arrived",
     "doc": "in_progress", "reg": "cleared", "status": "open", "phase": "post_shipment"}),
    ("arrived", "export", "arrived", None, {"invoice_open"}, {"ops": "arrived",
     "doc": "in_progress", "reg": "cleared", "status": "open", "phase": "post_shipment"}),
    ("payment", "export", "payment", None, {"invoice_partly"}, {"ops": "arrived",
     "doc": "released", "reg": "cleared", "status": "open", "phase": "post_shipment"}),
    ("closed", "export", "closed", None, {"invoice_paid"}, {"ops": "delivered",
     "doc": "released", "reg": "complete", "status": "closed", "phase": "closed"}),
    ("on_hold", "export", "on_hold", "docs", {"confirmed"}, {"ops": "booked",
     "doc": "in_progress", "reg": "not_started", "status": "on_hold", "phase": "on_hold"}),
    ("cancelled", "export", "cancelled", None, set(), {"ops": "planning",
     "doc": "not_started", "reg": "not_started", "status": "cancelled", "phase": "cancelled"}),
]  # fmt: skip
MONEY = {
    "invoice_open": "invoiced",
    "invoice_partly": "partly_paid",
    "invoice_paid": "paid",
}


def _seed(dsn: str) -> dict[str, uuid.UUID]:
    for tenant, country in ((TENANT_IN, "IN"), (TENANT_DE, "DE")):
        run(
            dsn,
            "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
            " timezone, locale, fiscal_year_start_month, trade_roles) VALUES (:id, :n, :s,"
            " 'active', 'local', :c, 'USD', 'UTC', 'en', 4, '{}')",
            id=tenant,
            n=f"Synthetic {country}",
            s=f"synthetic-{country.lower()}-{tenant.hex[:6]}",
            c=country,
        )
    party = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
        " is_active, version) VALUES (:id, :t, 'Synthetic Buyer', '{customer}', 'DE', '{}',"
        " '{}', true, 1)",
        id=party,
        t=TENANT_IN,
    )
    ids: dict[str, uuid.UUID] = {}
    for n, (key, direction, stage, previous, facts, _) in enumerate(CASES):
        sid = uuid.uuid4()
        ids[key] = sid
        run(
            dsn,
            "INSERT INTO shipments (id, tenant_id, ref, trade_direction, customer_id, mode,"
            " destination_country, incoterm, payment_method, is_fcl, stage, previous_stage,"
            " stage_changed_at, hold_reason, cancel_reason, risk_level, risk_reasons,"
            " open_blocking_discrepancies, payment_overdue, version, created_at) VALUES (:id, :t,"
            " :ref, :dir, :party, 'sea', 'DE', 'CIF', 'lc_sight', true, :stage, :prev, :at,"
            " :hold, :cancel, 'on_track', '[]', 0, false, 1, :at)",
            id=sid,
            t=TENANT_IN,
            ref=f"EXP-{n:04d}",
            dir=direction,
            party=party,
            stage=stage,
            prev=previous,
            at=T0,
            hold="Synthetic hold" if stage == "on_hold" else None,
            cancel="Synthetic cancel" if stage == "cancelled" else None,
        )
        if facts & {"booking", "confirmed"}:
            run(
                dsn,
                "INSERT INTO bookings (id, tenant_id, shipment_id, carrier_id, status, is_current)"
                " VALUES (:id, :t, :s, :p, :st, true)",
                id=uuid.uuid4(),
                t=TENANT_IN,
                s=sid,
                p=party,
                st="confirmed" if "confirmed" in facts else "requested",
            )
        if "import_cleared" in facts:
            run(
                dsn,
                "INSERT INTO milestones (id, tenant_id, shipment_id, code, source, actual_at)"
                " VALUES (:id, :t, :s, 'IMPORT_CLEARED', 'manual', :at)",
                id=uuid.uuid4(),
                t=TENANT_IN,
                s=sid,
                at=T0,
            )
        for fact in facts & set(MONEY):
            settled = {"invoice_open": "0", "invoice_partly": "40", "invoice_paid": "100"}[fact]
            run(
                dsn,
                "INSERT INTO invoices (id, tenant_id, ref, kind, status, trade_direction,"
                " shipment_id, customer_id, currency, issue_date, due_date, total_amount,"
                " settled_amount, outstanding_amount, version) VALUES (:id, :t, :ref,"
                " 'commercial', :st, 'export', :s, :p, 'USD', :d, :d, 100, CAST(:set AS numeric), 100 - CAST(:set AS numeric), 1)",
                id=uuid.uuid4(),
                t=TENANT_IN,
                ref=f"INV-{n}",
                st={"invoice_open": "open", "invoice_partly": "partially_paid"}.get(fact, "paid"),
                s=sid,
                p=party,
                d=date(2026, 11, 1),
                set=int(settled),
            )
    for page, group_by, filters in (
        ("shipments", "stage", {"stage": ["docs", "customs", "at_sea"], "q": "x"}),
        ("orders", "stage", {"stage": ["draft"]}),
    ):
        run(
            dsn,
            "INSERT INTO view_preferences (id, tenant_id, page, layout, group_by, filters,"
            " show_empty) VALUES (:id, :t, :page, 'board', :g, CAST(:f AS jsonb), false)",
            id=uuid.uuid4(),
            t=TENANT_IN,
            page=page,
            g=group_by,
            f=json.dumps(filters),
        )
    return ids


def test_upgrade_maps_every_stage_and_downgrade_maps_back(db: tuple[Config, str]) -> None:
    cfg, dsn = db
    # The revision before 0040 (the lead re-chains parallel migrations at merge).
    parent = ScriptDirectory.from_config(cfg).get_revision("0040").down_revision
    assert isinstance(parent, str)
    command.upgrade(cfg, parent)
    ids = _seed(dsn)
    before = {
        str(r[0]): (r[1], r[2]) for r in run(dsn, "SELECT id, stage, previous_stage FROM shipments")
    }

    command.upgrade(cfg, "0040")
    rows = {
        str(r[0]): r
        for r in run(
            dsn,
            "SELECT id, status, ops_state, documents_state, money_state, regulatory_state, phase,"
            " realisation_required, trade_direction, hold_reason, ops_since FROM shipments",
        )
    }
    for key, direction, _, _, facts, want in CASES:
        row = rows[str(ids[key])]
        got = {"status": row[1], "ops": row[2], "doc": row[3], "reg": row[5], "phase": row[6]}
        assert got == want, key
        money = next((MONEY[f] for f in facts if f in MONEY), "not_invoiced")
        assert row[4] == money, key
        # India realises export proceeds (ADR 0045); imports have no realisation.
        assert row[7] is (direction == "export"), key
        assert row[10] == T0, key
        # The migration's phase is the one the app computes from the same tracks.
        snapshot = TrackSnapshot(
            status=ShipmentStatus(row[1]),
            ops=OpsState(row[2]),
            documents=DocumentsState(row[3]),
            money=MoneyState(row[4]),
            regulatory=RegulatoryState(row[5]),
            trade_direction=TradeDirection(row[8]),
            realisation_required=row[7],
        )
        assert phase_of(snapshot) is ShipmentPhase(row[6]), key
        # And the deprecated alias gives back the old stage (planning with a booking request
        # is the one the alias can't tell apart from planning; the downgrade can).
        if key != "booking_requested":
            assert legacy_stage(snapshot).value == before[str(ids[key])][0], key
    assert rows[str(ids["on_hold"])][9] == "Synthetic hold"
    prefs = {
        r[0]: (r[1], r[2]) for r in run(dsn, "SELECT page, group_by, filters FROM view_preferences")
    }
    assert prefs["shipments"] == (
        "phase",
        {"phase": ["pre_shipment", "in_transit"], "q": "x"},
    )
    assert prefs["orders"] == ("stage", {"stage": ["draft"]})  # other pages untouched
    assert run(dsn, "SELECT count(*) FROM shipment_track_changes")[0][0] == 0

    command.downgrade(cfg, parent)
    after = {
        str(r[0]): (r[1], r[2]) for r in run(dsn, "SELECT id, stage, previous_stage FROM shipments")
    }
    assert after == before
    prefs = {
        r[0]: (r[1], r[2]) for r in run(dsn, "SELECT page, group_by, filters FROM view_preferences")
    }
    assert prefs["shipments"] == ("stage", {"stage": ["docs", "at_sea"], "q": "x"})
    # And up again: a clean round trip.
    command.upgrade(cfg, "head")
