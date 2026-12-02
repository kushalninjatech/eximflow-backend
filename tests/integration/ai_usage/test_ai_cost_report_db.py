"""The internal cost report and the allowance script on the real database (ADR 0214): cost per
meter from the AI runs behind the events (each run once), cost per job including unmetered runs,
the week-over-week alert, and plan allowances set by the ops script."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from scripts.ai_allowances import set_allowance as script_set_allowance

from app.core import clock
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.services.ai_cost_report import build_report
from tests.integration.ai_usage.support import at, new_key, record, set_zone, sys_ctx
from tests.integration.conftest import Workspace

D = Decimal
NOW = at(2027, 5, 20)


async def add_run(ws: Workspace, task: str, cost: str, when: datetime) -> uuid.UUID:
    run = uuid.uuid4()
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            AIRun(
                id=run,
                created_at=when,
                tenant_id=ws.tenant_id,
                workflow="test",
                node="test",
                task=task,
                tier="fast",
                status="succeeded",
                prompt_id=task,
                prompt_version="v1",
                prompt_hash="0" * 64,
                trace_id="t",
                cost_usd=D(cost),
            )
        )
    return run


async def test_cost_per_meter_per_job_and_the_weekly_alert(
    ws: Workspace, other_ws: Workspace
) -> None:
    await set_zone(ws, "UTC")
    # The week before: 10 pages for 0.10 USD (0.01 per page).
    before = NOW - timedelta(days=10)
    run_a = await add_run(ws, "document_fields", "0.10", before)
    await record(
        ws,
        Meter.DOCUMENT_PAGES_READ,
        10,
        new_key(Meter.DOCUMENT_PAGES_READ),
        ai_run_ids=[run_a],
        occurred_at=before,
    )
    # Last week: 10 pages for 0.20 USD (0.02 per page: +100%), two events sharing a run.
    recent = NOW - timedelta(days=2)
    run_b = await add_run(ws, "document_fields", "0.20", recent)
    for _ in range(2):
        await record(
            ws,
            Meter.DOCUMENT_PAGES_READ,
            5,
            new_key(Meter.DOCUMENT_PAGES_READ),
            ai_run_ids=[run_b],
            occurred_at=recent,
        )
    # A shadow judge run is not metered but costs money.
    await add_run(ws, "shadow_judge", "0.05", recent)
    await record(other_ws, Meter.DOCUMENT_PAGES_READ, 99, new_key(Meter.DOCUMENT_PAGES_READ))

    with clock.frozen_at(NOW):
        [report] = await build_report(
            ws.sessions,
            tenant_id=ws.tenant_id,
            prices={"document_pages_read": D("0.05")},
        )
    assert report.period == "2027-05"
    [pages] = report.meters
    assert (pages.meter, pages.quantity, pages.events) == ("document_pages_read", D(20), 3)
    assert pages.cost_usd == D("0.30")
    assert pages.revenue_usd == D("1.0000")
    assert pages.margin_usd == D("0.7000")
    assert {t.task: (t.runs, t.cost_usd) for t in report.tasks} == {
        "document_fields": (2, D("0.30")),
        "shadow_judge": (1, D("0.05")),
    }
    assert report.cost_usd == D("0.35")
    [alert] = report.alerts
    assert alert.meter == "document_pages_read"
    assert alert.ratio == D("2.00")

    with clock.frozen_at(NOW):
        [past] = await build_report(ws.sessions, tenant_id=ws.tenant_id, period=date(2027, 4, 1))
    assert past.meters == []


async def test_the_allowance_script_sets_a_plan_allowance(ws: Workspace) -> None:
    view = await script_set_allowance(
        ws.sessions, ws.tenant_id, Meter.MESSAGES_ANALYSED, D(500), AllowanceBehaviour.CONTINUE
    )
    assert view.included == D(500)
    assert view.behaviour is AllowanceBehaviour.CONTINUE
    view = await script_set_allowance(ws.sessions, ws.tenant_id, Meter.MESSAGES_ANALYSED, None)
    assert view.included is None
    assert view.behaviour is AllowanceBehaviour.CONTINUE  # the workspace's choice is kept
