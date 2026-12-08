"""`GET /desks` and `GET /desks/{desk}/turns` (screens AI-10, AI-11; ADR 0211): counts by bucket,
mode, accuracy, a desk's turns, permissions, tenant isolation and a flat query count."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock, copy
from app.core.ai_features import AIFeature, AIMode
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.desk import DeskCase, DeskTurn
from app.models.task import Task
from tests.ai_switches import set_mode
from tests.desk_support import ProbeDesk
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system
from tests.integration.desks.test_desk_case_read_fields import counting
from tests.integration.shipments.helpers import create_shipment

API = "/api/v1"
KEYS = ["documentation", "logistics", "collections", "sales"]


async def overview(client: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    r = await client.get(f"{API}/desks", headers=headers)
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    return rows


def logistics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return rows[1]


async def add_case(
    ws: Workspace,
    *,
    desk: str = "logistics",
    subject_type: str = "shipment",
    status: str = "active",
    **fields: Any,
) -> uuid.UUID:
    case_id = uuid.uuid4()
    paused = {"paused_at": clock.now()} if status == "paused" else {}
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            DeskCase(
                id=case_id,
                tenant_id=ws.tenant_id,
                desk=desk,
                subject_type=subject_type,
                subject_id=uuid.uuid4(),
                status=status,
                open_items=[],
                version=1,
                **paused,
                **fields,
            )
        )
    return case_id


async def add_turn(
    ws: Workspace,
    case_id: uuid.UUID,
    at: datetime,
    *,
    cost: str = "0",
    desk: str = "logistics",
    seq: int = 1,
) -> uuid.UUID:
    turn_id = uuid.uuid4()
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            DeskTurn(
                id=turn_id,
                created_at=at,
                tenant_id=ws.tenant_id,
                case_id=case_id,
                desk=desk,
                seq=seq,
                trigger="timer",
                status="completed",
                started_at=at,
                finished_at=at,
                cost_usd=Decimal(cost),
            )
        )
    return turn_id


async def add_approval(
    ws: Workspace,
    *,
    status: str,
    case_id: uuid.UUID | None = None,
    route: str = "require_approval",
    decided: bool = False,
) -> None:
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            Approval(
                tenant_id=ws.tenant_id,
                automation="live_tracking",
                action_type="send_reminder",
                summary="Synthetic approval",
                payload={},
                route=route,
                route_reason="no_policy",
                status=status,
                desk_case_id=case_id,
                decided_by=ws.owner_id if decided else None,
                decided_at=clock.now() - timedelta(days=1) if decided else None,
                reject_reason="synthetic" if status == "rejected" else None,
            )
        )


async def test_ac1_overview_counts(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, registered: ProbeDesk
) -> None:
    now = clock.now()
    # Waiting on a pending require-approval approval.
    pending = await add_case(ws)
    await add_approval(ws, status="pending", case_id=pending)
    # An approval that does not count: decided, and one that needs no person.
    other = await add_case(ws, last_turn_at=now - timedelta(hours=5))
    await add_approval(ws, status="approved", case_id=other, decided=True)
    await add_approval(ws, status="pending", case_id=other, route="auto_with_undo")
    # Waiting on an open desk task (the case a real shipment opened).
    shipment = await create_shipment(ws)
    tasked = await case_of(ws, shipment.id)
    assert tasked is not None
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            Task(
                tenant_id=ws.tenant_id,
                shipment_id=shipment.id,
                title="Synthetic desk task",
                status="open",
                dedupe_key=f"desk:{tasked.id}:booking:ask_person:aaaaaaaaaaaa",
            )
        )
    # Scheduled; plain active (over its tiny budget); paused; closed 2 and 10 days ago.
    await add_case(ws, next_wake_at=now + timedelta(days=1))
    plain = await add_case(
        ws, budget_usd_month=Decimal("0.0100"), last_turn_at=now - timedelta(hours=1)
    )
    await add_case(ws, status="paused")
    await add_case(ws, status="closed", closed_at=now - timedelta(days=2))
    await add_case(ws, status="closed", closed_at=now - timedelta(days=10))
    await add_turn(ws, plain, now - timedelta(minutes=1), cost="0.0200")
    # Other workspace and other desk rows stay out of the counts.
    await add_case(other_ws)

    rows = await overview(client, ws.headers())
    assert [r["key"] for r in rows] == KEYS
    row = logistics(rows)
    assert row["name"] == "Logistics desk"
    assert row["available"] is True
    assert (
        row["open_cases"],
        row["waiting_for_you"],
        row["scheduled"],
        row["in_progress"],
        row["paused_cases"],
        row["done_7d"],
        row["cases_over_budget"],
    ) == (5, 2, 1, 2, 1, 1, 1)
    assert row["open_cases"] == row["waiting_for_you"] + row["scheduled"] + row["in_progress"]
    assert Decimal(row["spent_usd_month"]) == Decimal("0.0200")
    assert datetime.fromisoformat(row["last_turn_at"]) == now - timedelta(hours=1)
    for other_row in (rows[0], rows[2], rows[3]):
        assert other_row["available"] is False
        assert other_row["mode"] == "off"
        assert other_row["mode_label"] == copy.DESK_OVERVIEW["not_available"]
        assert other_row["open_cases"] == 0
        assert Decimal(other_row["spent_usd_month"]) == 0
        assert other_row["last_turn_at"] is None


async def test_ac2_mode_label_and_accuracy(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, registered: ProbeDesk
) -> None:
    on = logistics(await overview(client, ws.headers()))
    assert (on["mode"], on["mode_label"]) == ("on", copy.AI_FEATURE_REASONS["on"])
    assert on["feature_key"] == "live_tracking"
    assert on["jobs"] == ["live_tracking"]
    assert on["accuracy"] is None
    # 2 approved as-is and 1 rejected by a person; a pending one doesn't count.
    await add_approval(ws, status="approved", decided=True)
    await add_approval(ws, status="approved", decided=True)
    await add_approval(ws, status="rejected", decided=True)
    await add_approval(ws, status="pending")
    accuracy = logistics(await overview(client, ws.headers()))["accuracy"]
    assert accuracy["n"] == 3
    assert Decimal(accuracy["value"]) == Decimal("0.6667")

    r = await client.put(
        f"{API}/ai/features/live_tracking", json={"enabled": False}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    off = logistics(await overview(client, ws.headers()))
    assert (off["mode"], off["mode_label"]) == (
        "off",
        copy.AI_FEATURE_REASONS["feature_off_for_workspace"],
    )

    await set_mode(other_ws.sessions, other_ws.tenant_id, AIMode.SHADOW, AIFeature.LIVE_TRACKING)
    shadow = logistics(await overview(client, other_ws.headers()))
    assert (shadow["mode"], shadow["mode_label"]) == (
        "shadow",
        copy.AI_FEATURE_REASONS["shadow_for_workspace"],
    )
    assert shadow["accuracy"] is None


async def test_ac3_desk_turns_and_flat_queries(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    registered: ProbeDesk,
    api_engine: AsyncEngine,
) -> None:
    now = clock.now()
    case = await add_case(ws)
    invoice_case = await add_case(ws, desk="collections", subject_type="invoice")
    t1 = await add_turn(ws, case, now - timedelta(minutes=30), seq=1)
    t2 = await add_turn(ws, case, now - timedelta(minutes=20), seq=2)
    t3 = await add_turn(ws, case, now - timedelta(minutes=10), seq=3)
    await add_turn(ws, case, now - timedelta(minutes=5), desk="sales", seq=4)
    hidden = await add_turn(ws, invoice_case, now - timedelta(minutes=1), desk="collections", seq=1)
    # An invoice turn filed under the logistics desk is still hidden from those who can't read it.
    hidden_logistics = await add_turn(ws, invoice_case, now - timedelta(minutes=2), seq=2)
    b_case = await add_case(other_ws)
    await add_turn(other_ws, b_case, now - timedelta(minutes=3))

    url = f"{API}/desks/logistics/turns"
    r = await client.get(url, params={"limit": 2}, headers=ws.headers())
    assert r.status_code == 200, r.text
    page = r.json()
    assert [t["id"] for t in page["items"]] == [str(hidden_logistics), str(t3)]
    assert page["next_cursor"]
    r = await client.get(
        url, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
    )
    rest = r.json()
    assert [t["id"] for t in rest["items"]] == [str(t2), str(t1)]
    assert rest["next_cursor"] is None
    assert {t["desk"] for t in page["items"] + rest["items"]} == {"logistics"}

    ops = await ws.add_member(Role.OPERATIONS)
    seen = (await client.get(url, headers=ops)).json()["items"]
    assert [t["id"] for t in seen] == [str(t3), str(t2), str(t1)]
    assert str(hidden) not in {t["id"] for t in seen}

    # A known desk that isn't built answers with its stored turns (here none).
    r = await client.get(f"{API}/desks/documentation/turns", headers=ws.headers())
    assert (r.status_code, r.json()["items"]) == (200, [])
    r = await client.get(f"{API}/desks/nope/turns", headers=ws.headers())
    assert r.status_code == 404
    assert r.json()["details"]["code"] == "desk_not_found"

    # The overview runs the same statements with 1 case as with 5 more.
    await overview(client, ws.headers())  # warm caches
    with counting(api_engine) as few:
        await overview(client, other_ws.headers())
    for _ in range(5):
        await add_case(other_ws)
        await add_turn(other_ws, b_case, now - timedelta(minutes=2))
    with counting(api_engine) as many:
        await overview(client, other_ws.headers())
    assert len(few) == len(many)
