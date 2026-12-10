"""`/ops/v1/insights` (#708 AC2-AC5, AC7; ADR 0703): operators read snapshot aggregates per
workspace (range sums, alerts, sorting, totals, a daily series and the funnel), may queue a refresh,
and never see customer content. Snapshots are written directly for fixed past ranges, so the
reference time of the alerts is the end of the range and nothing else falls in it."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_queue
from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole
from app.db.session import system_session
from app.models.tenant import Tenant
from app.repositories.ops_insights import OpsWorkspaceStatRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.services.ops_insights_service import COLLECT_TASK, OpsInsightsService, cost_in_range
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.ops.conftest import Person, PersonFactory, make_person, staff_org
from tests.integration.ops_insights.test_collector import (
    CONTENT,
    add_activity,
    add_content,
    sys_ctx,
)

__all__ = ["make_person", "staff_org"]

D = Decimal
LIST = "/ops/v1/insights/workspaces"
REFRESH = "/ops/v1/insights/refresh"


def at(day: date, hour: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


async def set_created(ws: Workspace, when: datetime) -> None:
    async with system_session(ws.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == ws.tenant_id).values(created_at=when))


async def set_status(ws: Workspace, status: str) -> None:
    async with system_session(ws.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == ws.tenant_id).values(status=status))


async def snap(
    sessions: async_sessionmaker[AsyncSession], ws: Workspace, day: date, **kw: Any
) -> None:
    values: dict[str, Any] = {
        "workspace_id": ws.tenant_id,
        "day": day,
        "credit_state": "not_metered",
        "events_by_family": {},
        "meters_mtd": {},
        "computed_at": at(day, 23),
        **kw,
    }
    async with system_session(sessions) as s:
        await OpsWorkspaceStatRepository(s).upsert(values)


async def operator(
    make_person: PersonFactory, role: OperatorRole = OperatorRole.OPERATOR
) -> Person:
    return await make_person(role)


def mine(body: dict[str, Any], *workspaces: Workspace) -> list[dict[str, Any]]:
    ids = {str(w.tenant_id) for w in workspaces}
    return [i for i in body["items"] if i["workspace_id"] in ids]


def test_cost_in_range_handles_month_resets() -> None:
    points = [
        (date(2026, 2, 20), D("0.70")),
        (date(2026, 2, 26), D("1.00")),
        (date(2026, 2, 28), D("1.50")),
        (date(2026, 3, 1), D("0.40")),
        (date(2026, 3, 2), D("0.90")),
    ]
    assert cost_in_range(points, date(2026, 2, 26)) == D("1.70")
    # A first snapshot mid-month counts its whole month to date.
    assert cost_in_range([(date(2026, 3, 9), D("2.00"))], date(2026, 3, 1)) == D("2.00")


async def test_list_sorts_filters_and_totals(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    a, b = await make_workspace(), await make_workspace()
    await set_created(a, at(date(2026, 2, 26), 9))  # week of Monday 2026-02-23
    await set_created(b, at(date(2026, 3, 2), 9))  # week of Monday 2026-03-02
    await snap(api_sessions, a, date(2026, 2, 20), cost_usd_mtd=D("0.70"), credits_used_day=D(99))
    await snap(
        api_sessions,
        a,
        date(2026, 2, 26),
        cost_usd_mtd=D("1.00"),
        credits_used_day=D(10),
        ai_events=3,
    )
    await snap(
        api_sessions,
        a,
        date(2026, 2, 28),
        cost_usd_mtd=D("1.50"),
        credits_used_day=D(5),
        ai_events=2,
    )
    await snap(
        api_sessions,
        a,
        date(2026, 3, 1),
        cost_usd_mtd=D("0.40"),
        credits_used_day=D(1),
        ai_events=1,
    )
    await snap(
        api_sessions,
        a,
        date(2026, 3, 2),
        cost_usd_mtd=D("0.90"),
        credits_used_day=D(2),
        credits_unfunded_day=D("0.5"),
        ai_events=1,
        members=3,
        active_members_7d=2,
        last_active_at=at(date(2026, 3, 2), 10),
        credit_state="low",
        credits_balance=D(20),
        credits_cycle_credited=D(200),
        plan_code="early_access",
        first_party_at=at(date(2026, 2, 27), 9),
    )
    await snap(
        api_sessions,
        b,
        date(2026, 3, 2),
        cost_usd_mtd=D("5.00"),
        credits_used_day=D(100),
        credit_state="ok",
        credits_balance=D(900),
    )
    headers = (await operator(make_person)).headers(staff_org)
    params = {"from": "2026-02-26", "to": "2026-03-03"}

    r = await client.get(LIST, params={**params, "sort": "credits_used"}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["range_from"] == "2026-02-26"
    assert body["range_to"] == "2026-03-03"
    assert body["as_of"] is not None
    rows = mine(body, a, b)
    assert [row["workspace_id"] for row in rows] == [str(b.tenant_id), str(a.tenant_id)]
    row_a = rows[1]
    assert D(row_a["credits_used_range"]) == D(18)
    assert D(row_a["credits_unfunded_range"]) == D("0.5")
    assert D(row_a["cost_usd_range"]) == D("1.70")
    assert row_a["ai_events_range"] == 7
    assert (row_a["members"], row_a["active_members_7d"]) == (3, 2)
    assert row_a["funnel_reached"] == 2
    assert row_a["credit_state"] == "low"
    assert D(row_a["credits_balance"]) == D(20)
    assert row_a["plan_code"] == "early_access"
    assert row_a["alerts"] == ["near_zero"]
    assert D(rows[0]["cost_usd_range"]) == D("5.00")

    totals = body["totals"]
    assert totals["workspaces"] >= 2
    assert totals["active_7d"] >= 1
    assert D(totals["credits_used_range"]) >= D(118)
    assert totals["signups_by_week"] == [
        {"week": "2026-02-23", "count": 1},
        {"week": "2026-03-02", "count": 1},
    ]

    async def order(**extra: str) -> list[str]:
        resp = await client.get(LIST, params={**params, **extra}, headers=headers)
        assert resp.status_code == 200, resp.text
        return [row["workspace_id"] for row in mine(resp.json(), a, b)]

    ids_a, ids_b = str(a.tenant_id), str(b.tenant_id)
    assert await order(sort="credits_used", order="asc") == [ids_a, ids_b]
    assert await order(sort="cost") == [ids_b, ids_a]
    assert await order(sort="created") == [ids_b, ids_a]
    assert await order(sort="created", order="asc") == [ids_a, ids_b]
    # No activity sorts last either way.
    assert await order() == [ids_a, ids_b]
    assert await order(order="asc") == [ids_a, ids_b]
    names = sorted([(row["name"].casefold(), row["workspace_id"]) for row in rows])
    assert await order(sort="name", order="asc") == [i for _n, i in names]
    assert await order(alert="near_zero") == [ids_a]

    r = await client.get(LIST, params={**params, "limit": "1"}, headers=headers)
    assert len(r.json()["items"]) == 1

    # Ranges: start after end, more than 366 days, bad sort.
    for bad in (
        {"from": "2026-03-03", "to": "2026-02-26"},
        {"from": "2025-01-01", "to": "2026-01-02"},
    ):
        r = await client.get(LIST, params=bad, headers=headers)
        assert r.status_code == 422, r.text
        assert r.headers["content-type"] == "application/problem+json"
        assert r.json()["details"]["code"] == "invalid_range"
    r = await client.get(LIST, params={**params, "sort": "revenue"}, headers=headers)
    assert r.status_code == 422


async def test_alerts(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    jan = date(2026, 1, 31)
    c, d, e = await make_workspace(), await make_workspace(), await make_workspace()
    await set_created(c, at(date(2026, 1, 2)))
    await set_created(d, at(date(2026, 1, 2)))
    await set_created(e, at(date(2026, 1, 28)))
    # C: idle since the 20th, never got past "created", out of credits.
    await snap(
        api_sessions,
        c,
        jan,
        last_active_at=at(date(2026, 1, 20), 12),
        credit_state="exhausted",
        credits_balance=D(0),
    )
    # D: active yesterday, three steps reached, credits fine.
    await snap(
        api_sessions,
        d,
        jan,
        last_active_at=at(date(2026, 1, 30), 12),
        first_party_at=at(date(2026, 1, 3)),
        first_shipment_at=at(date(2026, 1, 4)),
        credit_state="ok",
        credits_balance=D(500),
    )
    # E: four days old, nothing yet: too young for either alert.
    await snap(api_sessions, e, jan)
    headers = (await operator(make_person, OperatorRole.REVIEWER)).headers(staff_org)
    params = {"from": "2026-01-01", "to": "2026-01-31"}

    async def alerts(**extra: str) -> dict[str, list[str]]:
        r = await client.get(LIST, params={**params, **extra}, headers=headers)
        assert r.status_code == 200, r.text
        return {row["workspace_id"]: row["alerts"] for row in mine(r.json(), c, d, e)}

    got = await alerts()
    assert got[str(c.tenant_id)] == ["exhausted", "inactive_7d", "stalled_onboarding"]
    assert got[str(d.tenant_id)] == []
    assert got[str(e.tenant_id)] == []
    # Thresholds are parameters.
    got = await alerts(inactive_days="15", stalled_min_steps="4")
    assert got[str(c.tenant_id)] == ["exhausted", "stalled_onboarding"]
    assert got[str(d.tenant_id)] == ["stalled_onboarding"]
    assert list(await alerts(alert="exhausted")) == [str(c.tenant_id)]
    r = await client.get(LIST, params={**params, "inactive_days": "0"}, headers=headers)
    assert r.status_code == 422


async def test_detail_series_and_funnel(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    created = at(date(2026, 4, 3), 10)
    await set_created(ws, created)
    await snap(
        api_sessions,
        ws,
        date(2026, 4, 3),
        active_members=1,
        ai_events=2,
        credits_used_day=D(3),
        events_by_family={"shipment": 2},
    )
    await snap(
        api_sessions,
        ws,
        date(2026, 4, 5),
        active_members=2,
        ai_events=1,
        credits_used_day=D(1),
        cost_usd_mtd=D("0.5"),
        meters_mtd={
            "document_pages_read": {"quantity": "12", "credits": "12", "cost_usd": "0.5"},
            "retired_meter": {"quantity": "1", "credits": "1", "cost_usd": "0"},
        },
        first_party_at=at(date(2026, 4, 3), 11),
        first_shipment_at=at(date(2026, 4, 5), 9),
    )
    headers = (await operator(make_person, OperatorRole.REVIEWER)).headers(staff_org)
    r = await client.get(
        f"{LIST}/{ws.tenant_id}", params={"from": "2026-04-01", "to": "2026-04-06"}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["workspace"]["workspace_id"] == str(ws.tenant_id)
    assert body["workspace"]["funnel_reached"] == 3
    assert D(body["workspace"]["credits_used_range"]) == D(4)
    assert [step["key"] for step in body["funnel"]] == [
        "created",
        "first_party",
        "first_shipment",
        "first_document_issued",
        "first_ai_use",
        "first_approval",
    ]
    assert body["funnel"][0]["at"] is not None
    assert datetime.fromisoformat(body["funnel"][0]["at"]) == created
    assert body["funnel"][3]["at"] is None
    # Days before the workspace existed are omitted; missing days are zeros.
    days = [
        (p["day"], p["active_members"], p["ai_events"], D(p["credits_used"]), p["events_by_family"])
        for p in body["days"]
    ]
    assert days == [
        ("2026-04-03", 1, 2, D(3), {"shipment": 2}),
        ("2026-04-04", 0, 0, D(0), {}),
        ("2026-04-05", 2, 1, D(1), {}),
        ("2026-04-06", 0, 0, D(0), {}),
    ]
    assert [(m["meter"], D(m["quantity"]), D(m["cost_usd"])) for m in body["meters_mtd"]] == [
        ("document_pages_read", D(12), D("0.5"))
    ]
    assert D(body["cost_usd_mtd"]) == D("0.5")


async def test_unknown_or_platform_404(
    client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await operator(make_person)).headers(staff_org)
    for workspace_id in (uuid.uuid4(), PLATFORM_TENANT_ID):
        r = await client.get(f"{LIST}/{workspace_id}", headers=headers)
        assert r.status_code == 404, r.text
        assert r.headers["content-type"] == "application/problem+json"
        assert r.json()["details"]["code"] == "workspace_not_found"


async def test_refresh_enqueues(
    app: FastAPI,
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    queue = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: queue
    person = await operator(make_person)
    r = await client.post(REFRESH, headers=person.headers(staff_org))
    assert r.status_code == 202, r.text
    count = r.json()["enqueued"]
    assert count == len(queue.enqueued) >= 1
    today = clock.now().astimezone(UTC).date().isoformat()
    assert {t.task for t in queue.enqueued} == {COLLECT_TASK}
    assert {str(t.payload["day"]) for t in queue.enqueued} == {today}
    tenants = {t.ctx.tenant_id for t in queue.enqueued}
    assert ws.tenant_id in tenants
    assert PLATFORM_TENANT_ID not in tenants
    async with system_session(api_sessions) as s:
        audits = await PlatformOpsRepository(s).audit_for("ops_insights", today)
    assert any(
        a.action == "insights.refresh_requested" and a.actor_user_id == person.user_id
        for a in audits
    )


async def test_member_token_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    for method, path in (
        ("GET", LIST),
        ("GET", f"{LIST}/{ws.tenant_id}"),
        ("POST", REFRESH),
    ):
        r = await client.request(method, path, headers=ws.headers())
        assert r.status_code == 403, (path, r.text)
        assert r.json()["details"]["code"] == "operator_only"


async def test_reviewer_cannot_refresh(
    app: FastAPI, client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    queue = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: queue
    headers = (await operator(make_person, OperatorRole.REVIEWER)).headers(staff_org)
    assert (await client.get(LIST, headers=headers)).status_code == 200
    r = await client.post(REFRESH, headers=headers)
    assert r.status_code == 403, r.text
    assert r.json()["details"]["code"] == "operator_only"
    assert queue.enqueued == []


async def test_responses_have_no_customer_content(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    now = clock.now()
    await add_content(
        ws, locked_at=now - timedelta(minutes=5), decided_at=now - timedelta(minutes=4)
    )
    await add_activity(ws, now, [ws.owner_id], insightprobe=1)
    today = now.astimezone(UTC).date()
    assert await OpsInsightsService(ws.sessions).collect_tenant(sys_ctx(ws), today)
    headers = (await operator(make_person)).headers(staff_org)
    r = await client.get(LIST, headers=headers)
    assert r.status_code == 200, r.text
    assert str(ws.tenant_id) in r.text
    detail = await client.get(f"{LIST}/{ws.tenant_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["workspace"]["funnel_reached"] >= 3
    for text in CONTENT:
        assert text not in r.text
        assert text not in detail.text


async def test_suspended_and_deleted_are_hidden(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    day = date(2026, 5, 12)
    active, suspended, deleted = (
        await make_workspace(),
        await make_workspace(),
        await make_workspace(),
    )
    for ws in (active, suspended, deleted):
        await set_created(ws, at(date(2026, 5, 11)))
        await snap(api_sessions, ws, day, credits_used_day=D(7))
    await set_status(suspended, "suspended")
    await set_status(deleted, "deleted")
    headers = (await operator(make_person)).headers(staff_org)
    r = await client.get(LIST, params={"from": "2026-05-11", "to": "2026-05-13"}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["workspace_id"] for i in mine(body, active, suspended, deleted)] == [
        str(active.tenant_id)
    ]
    assert body["totals"]["signups_by_week"] == [{"week": "2026-05-11", "count": 1}]
    for ws in (suspended, deleted):
        r = await client.get(f"{LIST}/{ws.tenant_id}", headers=headers)
        assert r.status_code == 404, r.text
        assert r.json()["details"]["code"] == "workspace_not_found"
