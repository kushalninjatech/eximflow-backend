"""Tenant isolation for every C4 table (ADR 0006), and the bank maturity timer (ADR 0100 §5)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import clock
from app.db.session import tenant_session
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import default_registry
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    BS_URL,
    LC_URL,
    add_checklist,
    bank,
    broker,
    create_lc,
    create_submission,
    declaration,
    event,
    make_shipment,
    match,
    move,
    ok,
    today,
)
from tests.integration.records.conftest import ctx_for

pytestmark = pytest.mark.asyncio

C4_TABLES = (
    "customs_jobs",
    "customs_job_charges",
    "customs_checklists",
    "customs_declarations",
    "customs_declaration_lines",
    "customs_declaration_events",
    "lc_links",
    "lc_scrutiny_items",
    "bank_submissions",
    "bank_submission_shipments",
    "bank_submission_documents",
    "bank_discrepancies",
)


async def _populate(client: httpx.AsyncClient, ws: Workspace) -> None:
    """One row (at least) in every C4 table, through the API."""
    sid = (await make_shipment(client, ws))["id"]
    await ok(
        await client.put(
            f"{API}/shipments/{sid}/customs-job",
            json={
                "broker_id": await broker(client, ws),
                "charges": [{"description": "Agency", "currency": "INR", "amount": "100"}],
            },
            headers={**ws.headers(), **match(0)},
        )
    )
    checklist = await ok(await add_checklist(client, ws, sid, "Checklist"), 201)
    d = await declaration(client, ws, sid)
    await ok(await event(client, ws, d["id"], "leo"), 201)
    lc = await create_lc(client, ws)
    await ok(
        await client.post(
            f"{LC_URL}/{lc['id']}/links",
            json={"subject_type": "shipment", "subject_id": sid},
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.put(
            f"{LC_URL}/{lc['id']}/scrutiny",
            json={"items": [{"clause_key": "32B", "decision": "ok"}]},
            headers={**ws.headers(), **match(0)},
        )
    )
    sub = await create_submission(
        client,
        ws,
        await bank(client, ws),
        [sid],
        route="lc",
        lc_id=lc["id"],
        documents=[{"document_id": checklist["document_id"]}],
    )
    sub = await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
    await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/discrepancies",
            json={"raised_on": today().isoformat(), "description": "Late presentation"},
            headers=ws.headers(),
        ),
        201,
    )


async def _count(ws: Workspace, table: str) -> int:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def _one(ws: Workspace, table: str) -> dict[str, Any]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        row = (await s.execute(text(f"SELECT * FROM {table} LIMIT 1"))).mappings().one()
    return dict(row)


async def test_every_c4_table_is_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _populate(client, ws)
    for table in C4_TABLES:
        assert await _count(ws, table) > 0, table
        assert await _count(other_ws, table) == 0, table
        # Another workspace can neither change nor delete the rows it can't see.
        async with tenant_session(ctx_for(other_ws), other_ws.sessions) as s:
            changed = await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id"))
            deleted = await s.execute(text(f"DELETE FROM {table}"))
            assert changed.rowcount == 0, table  # type: ignore[attr-defined]
            assert deleted.rowcount == 0, table  # type: ignore[attr-defined]
        assert await _count(ws, table) > 0, table
        # ... nor write a row into the first workspace (the policy's WITH CHECK).
        row = await _one(ws, table)
        row["id"] = uuid.uuid4()
        columns = ", ".join(row)
        params = {k: json.dumps(v) if isinstance(v, dict | list) else v for k, v in row.items()}
        values = ", ".join(
            f"CAST(:{c} AS jsonb)" if isinstance(v, dict | list) else f":{c}"
            for c, v in row.items()
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(ctx_for(other_ws), other_ws.sessions) as s:
                await s.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), params)


async def test_maturity_timer_adds_a_task_once_and_skips_settled_bills(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    bank_id = await bank(client, ws)
    sub = await create_submission(client, ws, bank_id, [sid], route="da", tenor_days=30)
    sub = await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
    sub = await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/acceptance",
            json={"date": today().isoformat(), "maturity": today().isoformat(), "ref": "ACC-1"},
            headers={**ws.headers(), **match(sub["version"])},
        )
    )
    later = clock.now() + timedelta(days=1)
    dispatcher = TimerDispatchService(ws.sessions, default_registry())
    report = await dispatcher.fire_due(ctx_for(ws), now=later)
    assert report.fired >= 1
    await dispatcher.fire_due(ctx_for(ws), now=later)
    tasks = await ok(
        await client.get(
            f"{API}/tasks",
            params={"subject_type": "bank_submission", "subject_id": sub["id"]},
            headers=ws.headers(),
        )
    )
    assert len(tasks["items"]) == 1
    assert "matures today" in tasks["items"][0]["title"]
    overdue = await ok(
        await client.get(
            BS_URL, params={"overdue": "true", "shipment_id": sid}, headers=ws.headers()
        )
    )
    assert overdue["items"] == []  # matures today: overdue from tomorrow

    # A settled bill's timer does nothing (and settling cancels it).
    other = await create_submission(client, ws, bank_id, [sid], route="da", tenor_days=30)
    other = await ok(await move(client, ws, other, "submitted", date=today().isoformat()))
    other = await ok(
        await client.post(
            f"{BS_URL}/{other['id']}/acceptance",
            json={"date": today().isoformat(), "maturity": today().isoformat()},
            headers={**ws.headers(), **match(other["version"])},
        )
    )
    await ok(await move(client, ws, other, "settled", date=today().isoformat()))
    await dispatcher.fire_due(ctx_for(ws), now=later)
    none = await ok(
        await client.get(
            f"{API}/tasks",
            params={"subject_type": "bank_submission", "subject_id": other["id"]},
            headers=ws.headers(),
        )
    )
    assert none["items"] == []
