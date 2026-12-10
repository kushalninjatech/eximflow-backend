"""Usage limits in `/ops/v1` (#717, ADR 0763): the platform defaults and one workspace's
overrides for the nine AI meters (monthly) and seats. No cap by default; `alert_only` or `pause`;
a cap EximFlow set is locked against the workspace's own choice; every write is in `ops_audit`.

The platform default is global: this module runs on a database of its own (`private_stack`) and
removes the setting after each test."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.ai_usage import Meter
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole
from app.db.session import system_session, tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.platform_ops import OpsAudit
from app.models.platform_settings import PlatformSetting
from tests.integration.ai_usage.support import new_key, record, sys_ctx
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.ops.conftest import PersonFactory

Q = Meter.ASSISTANT_QUESTIONS
DEFAULTS_URL = "/ops/v1/limits/defaults"
USAGE = "/api/v1/ai/usage"
INVITATIONS = "/api/v1/workspace/invitations"
ACTIONS = ("usage_limits.defaults_changed", "workspace.limit_set", "workspace.limit_cleared")


@pytest.fixture
def api_sessions(private_stack: PrivateStack) -> async_sessionmaker[AsyncSession]:
    return private_stack.api_sessions


@pytest.fixture(autouse=True)
async def _no_platform_default(private_stack: PrivateStack) -> AsyncIterator[None]:
    yield
    async with private_stack.owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM platform_settings WHERE key = 'usage_limits'"))


@pytest.fixture
def since() -> datetime:
    return clock.now()


def url(ws: Workspace | uuid.UUID) -> str:
    tenant = ws.tenant_id if isinstance(ws, Workspace) else ws
    return f"/ops/v1/workspaces/{tenant}/limits"


def line(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(x for x in body["limits"] if x["key"] == key)


def usage_line(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(x for x in body["meters"] if x["meter"] == key)


async def put_limits(
    client: httpx.AsyncClient,
    ws: Workspace,
    headers: dict[str, str],
    limits: list[dict[str, Any]],
    reason: str = "Early-access cost cap",
) -> httpx.Response:
    return await client.put(url(ws), headers=headers, json={"limits": limits, "reason": reason})


async def audits(sessions: async_sessionmaker[AsyncSession], since: datetime) -> list[OpsAudit]:
    async with system_session(sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(OpsAudit.action.in_(ACTIONS), OpsAudit.at >= since)
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())


# ---------------------------------------------------------------- defaults: none, and unlimited


async def test_default_is_unlimited_and_never_blocks(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    body = (await client.get(DEFAULTS_URL, headers=reviewer.headers(staff_org))).json()
    assert body["is_default"] is True
    assert len(body["limits"]) == 10
    assert all(x["limit"] is None and x["mode"] == "alert_only" for x in body["limits"])
    assert line(body, "seats")["unit"] == "member"

    r = await client.get(url(private_ws), headers=reviewer.headers(staff_org))
    assert r.status_code == 200, r.text
    assert all(x["limit"] is None and not x["paused"] for x in r.json()["limits"])
    # A busy month on a workspace with no cap never pauses anything.
    await record(private_ws, Q, 500, new_key(Q))
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    assert usage_line(usage, "assistant_questions")["paused"] is False
    assert usage_line(usage, "assistant_questions")["locked"] is False
    assert usage["paused_features"] == []


async def test_put_defaults_stores_audits_and_applies(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    private_ws: Workspace,
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    body = {
        "limits": [
            {"key": "assistant_questions", "limit": "300", "mode": "pause"},
            {"key": "voice_minutes", "limit": "60.5"},
            {"key": "seats", "limit": "10"},
        ],
        "reason": "Cost protection",
    }
    r = await client.put(DEFAULTS_URL, headers=h, json=body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["is_default"] is False
    assert (
        line(got, "assistant_questions")["limit"],
        line(got, "assistant_questions")["mode"],
    ) == (
        "300.0000",
        "pause",
    )
    assert line(got, "voice_minutes")["mode"] == "alert_only"  # the default once a cap is set
    assert line(got, "ai_drafts")["limit"] is None
    async with system_session(api_sessions) as s:
        row = await s.get(PlatformSetting, "usage_limits")
        assert row is not None
        assert row.value == {
            "limits": {
                "assistant_questions": {"limit": "300", "mode": "pause"},
                "voice_minutes": {"limit": "60.5", "mode": "alert_only"},
                "seats": {"limit": "10", "mode": "alert_only"},
            }
        }
        assert row.updated_by == operator.user_id
    (audit,) = await audits(api_sessions, since)
    assert (audit.action, audit.target_id) == ("usage_limits.defaults_changed", "usage_limits")
    assert audit.actor_user_id == operator.user_id
    assert audit.details["before"] == {"limits": {}}
    assert audit.details["after"] == row.value
    assert audit.details["reason"] == "Cost protection"

    # A workspace with no override inherits it: the cap is locked and pauses at 300.
    r = await client.get(url(private_ws), headers=h)
    q = line(r.json(), "assistant_questions")
    assert (q["limit"], q["mode"], q["source"], q["overridden"]) == (
        "300.0000",
        "pause",
        "platform",
        False,
    )
    await record(private_ws, Q, 300, new_key(Q))
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    u = usage_line(usage, "assistant_questions")
    assert (u["included"], u["paused"], u["locked"]) == ("300.0000", True, True)
    assert "purser" in usage["paused_features"]
    r = await client.put(
        f"{USAGE}/allowances/assistant_questions",
        json={"behaviour": "continue"},
        headers=private_ws.headers(),
    )
    assert (r.status_code, r.json()["details"]["code"]) == (409, "allowance_locked")

    # Clearing the default (an empty list) puts everyone back to unlimited.
    r = await client.put(DEFAULTS_URL, headers=h, json={"limits": [], "reason": "Lifted"})
    assert r.status_code == 200, r.text
    assert all(x["limit"] is None for x in r.json()["limits"])
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    assert usage_line(usage, "assistant_questions")["paused"] is False
    assert len(await audits(api_sessions, since)) == 2


@pytest.mark.parametrize(
    "limits",
    [
        [{"key": "voice_minutes", "limit": "10.05"}],  # finer than the 0.1 step
        [{"key": "seats", "limit": "2.5"}],
        [{"key": "ai_drafts", "limit": "-1"}],
        [{"key": "ai_drafts", "limit": "1000001"}],
        [{"key": "nonsense", "limit": "1"}],
        [{"key": "ai_drafts", "limit": "1", "mode": "stop"}],
        [{"key": "ai_drafts", "limit": "1"}, {"key": "ai_drafts", "limit": "2"}],
    ],
)
async def test_defaults_422(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
    limits: list[dict[str, Any]],
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.put(
        DEFAULTS_URL, headers=operator.headers(staff_org), json={"limits": limits, "reason": "x"}
    )
    assert r.status_code == 422, r.text
    r = await client.put(DEFAULTS_URL, headers=operator.headers(staff_org), json={"limits": []})
    assert r.status_code == 422  # a reason is required
    assert await audits(api_sessions, since) == []


# ---------------------------------------------------------------- a workspace override


async def test_pause_cap_pauses_locks_and_audits(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    private_ws: Workspace,
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    r = await put_limits(
        client, private_ws, h, [{"key": "assistant_questions", "limit": "300", "mode": "pause"}]
    )
    assert r.status_code == 200, r.text
    q = line(r.json(), "assistant_questions")
    assert (q["limit"], q["mode"], q["source"], q["overridden"], q["used"]) == (
        "300.0000",
        "pause",
        "workspace",
        True,
        "0.0000",
    )
    assert len(r.json()["limits"]) == 10

    first = await record(private_ws, Q, 240, new_key(Q))
    assert first.warned  # 80% notice
    last = await record(private_ws, Q, 60, new_key(Q))
    assert last.exhausted
    r = await client.get(url(private_ws), headers=h)
    q = line(r.json(), "assistant_questions")
    assert (q["used"], q["paused"]) == ("300.0000", True)

    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    u = usage_line(usage, "assistant_questions")
    assert (u["included"], u["behaviour"], u["paused"], u["locked"]) == (
        "300.0000",
        "pause",
        True,
        True,
    )
    assert "purser" in usage["paused_features"]
    r = await client.put(
        f"{USAGE}/allowances/assistant_questions",
        json={"behaviour": "continue"},
        headers=private_ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "allowance_locked"
    assert "EximFlow set this limit" in r.json()["detail"]

    (audit,) = await audits(api_sessions, since)
    assert (audit.action, audit.target_id) == ("workspace.limit_set", str(private_ws.tenant_id))
    assert audit.actor_user_id == operator.user_id
    assert audit.details == {
        "key": "assistant_questions",
        "before": None,
        "after": {"limit": "300", "mode": "pause"},
        "reason": "Early-access cost cap",
    }
    async with tenant_session(sys_ctx(private_ws), private_ws.sessions) as s:
        trail = (
            await s.execute(
                select(AuditLog).where(AuditLog.subject_type == "workspace_usage_limit")
            )
        ).scalars()
        (tenant_audit,) = list(trail)
        assert tenant_audit.summary == "EximFlow set the assistant_questions limit"
        events = (
            await s.execute(select(DomainEvent).where(DomainEvent.type == "usage_limits.changed"))
        ).scalars()
        (event,) = list(events)
        assert event.payload == {"key": "assistant_questions", "cleared": False}


async def test_alert_only_is_the_default_mode_and_never_pauses(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    r = await put_limits(client, private_ws, h, [{"key": "ai_drafts", "limit": "5"}])
    assert line(r.json(), "ai_drafts")["mode"] == "alert_only"
    result = await record(private_ws, Meter.AI_DRAFTS, 4, new_key(Meter.AI_DRAFTS))
    assert result.warned
    result = await record(private_ws, Meter.AI_DRAFTS, 6, new_key(Meter.AI_DRAFTS))
    assert result.exhausted  # the owner is told at 100% ...
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    u = usage_line(usage, "ai_drafts")
    assert (u["used"], u["paused"], u["status"], u["locked"]) == (
        "10.0000",
        False,
        "exhausted",
        True,
    )  # ... and nothing pauses
    assert usage["paused_features"] == []
    q = line((await client.get(url(private_ws), headers=h)).json(), "ai_drafts")
    assert q["paused"] is False


async def test_override_beats_default_unlimited_and_inherit(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    await client.put(
        DEFAULTS_URL,
        headers=h,
        json={"limits": [{"key": "ai_drafts", "limit": "1", "mode": "pause"}], "reason": "x"},
    )
    await record(private_ws, Meter.AI_DRAFTS, 3, new_key(Meter.AI_DRAFTS))
    assert line((await client.get(url(private_ws), headers=h)).json(), "ai_drafts")["paused"]

    # Unlimited for this workspace (null limit) beats the platform default.
    r = await put_limits(client, private_ws, h, [{"key": "ai_drafts", "limit": None}])
    d = line(r.json(), "ai_drafts")
    assert (d["limit"], d["source"], d["overridden"], d["paused"]) == (
        None,
        "workspace",
        True,
        False,
    )
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    assert usage_line(usage, "ai_drafts")["paused"] is False

    # Inherit removes the override: the platform default (pause at 1) applies again.
    r = await put_limits(client, private_ws, h, [{"key": "ai_drafts", "inherit": True}])
    d = line(r.json(), "ai_drafts")
    assert (d["limit"], d["source"], d["overridden"], d["paused"]) == (
        "1.0000",
        "platform",
        False,
        True,
    )


async def test_clear_unlocks_and_audits(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    private_ws: Workspace,
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    await put_limits(client, private_ws, h, [{"key": "ai_drafts", "limit": "2", "mode": "pause"}])
    r = await put_limits(client, private_ws, h, [{"key": "ai_drafts", "inherit": True}], "Lifted")
    assert r.status_code == 200, r.text
    d = line(r.json(), "ai_drafts")
    assert (d["limit"], d["overridden"]) == (None, False)
    # Clearing a key with no override is a no-op, not an error and not an audit row.
    assert (
        await put_limits(client, private_ws, h, [{"key": "ai_drafts", "inherit": True}])
    ).status_code == 200
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    assert usage_line(usage, "ai_drafts")["locked"] is False
    r = await client.put(
        f"{USAGE}/allowances/ai_drafts",
        json={"behaviour": "continue"},
        headers=private_ws.headers(),
    )
    assert r.status_code == 200, r.text
    rows = await audits(api_sessions, since)
    assert [a.action for a in rows] == ["workspace.limit_set", "workspace.limit_cleared"]
    assert rows[1].details == {
        "key": "ai_drafts",
        "before": {"limit": "2", "mode": "pause"},
        "after": None,
        "reason": "Lifted",
    }


async def test_validation_422(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    private_ws: Workspace,
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    bad: list[list[dict[str, Any]]] = [
        [{"key": "voice_minutes", "limit": "10.05"}],
        [{"key": "seats", "limit": "1.5"}],
        [{"key": "ai_drafts", "limit": "1"}, {"key": "ai_drafts", "limit": "2"}],
        [{"key": "ai_drafts", "inherit": True, "limit": "2"}],
        [],
    ]
    for limits in bad:
        r = await put_limits(client, private_ws, h, limits)
        assert r.status_code == 422, (limits, r.text)
    r = await client.put(url(private_ws), headers=h, json={"limits": [{"key": "seats"}]})
    assert r.status_code == 422  # no reason
    ok = await put_limits(client, private_ws, h, [{"key": "voice_minutes", "limit": "60.1"}])
    assert ok.status_code == 200, ok.text
    assert len(await audits(api_sessions, since)) == 1


# ---------------------------------------------------------------- isolation, permissions


async def test_limit_on_a_not_b_and_unknown_404(
    client: httpx.AsyncClient,
    private_stack: PrivateStack,
    private_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    from tests.integration.conftest import provision_workspace

    other = await provision_workspace(private_stack.api_sessions)
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    await put_limits(client, private_ws, h, [{"key": "ai_drafts", "limit": "1", "mode": "pause"}])
    await record(private_ws, Meter.AI_DRAFTS, 1, new_key(Meter.AI_DRAFTS))
    await record(other, Meter.AI_DRAFTS, 1, new_key(Meter.AI_DRAFTS))
    assert line((await client.get(url(private_ws), headers=h)).json(), "ai_drafts")["paused"]
    b = line((await client.get(url(other), headers=h)).json(), "ai_drafts")
    assert (b["limit"], b["overridden"], b["paused"]) == (None, False, False)
    b_usage = (await client.get(USAGE, headers=other.headers())).json()
    assert usage_line(b_usage, "ai_drafts")["locked"] is False
    async with tenant_session(sys_ctx(other), other.sessions) as s:
        assert (await s.execute(text("SELECT count(*) FROM workspace_usage_limits"))).scalar() == 0

    for target in (uuid.uuid4(), PLATFORM_TENANT_ID):
        assert (await client.get(url(target), headers=h)).status_code == 404
        r = await client.put(
            url(target), headers=h, json={"limits": [{"key": "seats", "limit": "1"}], "reason": "x"}
        )
        assert r.status_code == 404
        assert r.json()["details"]["code"] == "workspace_not_found"


async def test_permissions(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    body = {"limits": [{"key": "seats", "limit": "1"}], "reason": "x"}
    assert (
        await client.get(url(private_ws), headers=reviewer.headers(staff_org))
    ).status_code == 200
    for target, payload in ((url(private_ws), body), (DEFAULTS_URL, body)):
        r = await client.put(target, headers=reviewer.headers(staff_org), json=payload)
        assert r.status_code == 403, r.text
    member = private_ws.headers()
    for target in (url(private_ws), DEFAULTS_URL):
        assert (await client.get(target, headers=member)).status_code == 403
    assert (await client.put(url(private_ws), headers=member, json=body)).status_code == 403
    assert (await client.get(url(private_ws))).status_code == 401


# ---------------------------------------------------------------- seats


async def invite(client: httpx.AsyncClient, ws: Workspace) -> httpx.Response:
    return await client.post(
        INVITATIONS,
        json={"email": f"seat-{uuid.uuid4().hex[:8]}@example.test", "role": "sales"},
        headers=ws.headers(),
    )


async def seat_events(ws: Workspace) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == "usage_limits.seat_limit_exceeded")
        return list((await s.execute(stmt)).scalars())


async def test_seats_pause_refuses_invite(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    # The owner is the one member; a second seat is allowed, a third is not (an open invitation
    # takes a seat).
    r = await put_limits(client, private_ws, h, [{"key": "seats", "limit": "2", "mode": "pause"}])
    s = line(r.json(), "seats")
    assert (s["used"], s["unit"], s["paused"]) == ("1.0000", "member", False)
    assert (await invite(client, private_ws)).status_code == 201
    # The open invitation holds a seat: /ops counts it as the check does.
    s = line((await client.get(url(private_ws), headers=h)).json(), "seats")
    assert (s["used"], s["paused"]) == ("2.0000", True)
    r = await invite(client, private_ws)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "seat_limit_reached"
    assert "limit of 2 members" in r.json()["detail"]
    assert await seat_events(private_ws) == []


async def test_seats_alert_only_allows_and_alerts(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await put_limits(
        client, private_ws, operator.headers(staff_org), [{"key": "seats", "limit": "1"}]
    )
    r = await invite(client, private_ws)
    assert r.status_code == 201, r.text
    (event,) = await seat_events(private_ws)
    assert event.payload["limit"] == "1"
    assert event.payload["members_and_invitations"] == 2


async def test_seats_unlimited_by_default_and_platform_default_applies(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    for _ in range(3):
        assert (await invite(client, private_ws)).status_code == 201
    assert await seat_events(private_ws) == []
    await client.put(
        DEFAULTS_URL,
        headers=h,
        json={"limits": [{"key": "seats", "limit": "2", "mode": "pause"}], "reason": "x"},
    )
    assert (await invite(client, private_ws)).status_code == 409
    # A workspace override with no limit exempts it.
    await put_limits(client, private_ws, h, [{"key": "seats", "limit": None}])
    assert (await invite(client, private_ws)).status_code == 201


# ---------------------------------------------------------------- plan rows, notices


async def test_ops_reports_the_plan_cap_enforcement_uses(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    from decimal import Decimal

    from app.core.ai_usage import AllowanceBehaviour
    from tests.integration.ai_usage.support import set_allowance

    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    await client.put(
        DEFAULTS_URL,
        headers=h,
        json={"limits": [{"key": "ai_drafts", "limit": "100"}], "reason": "x"},
    )
    await set_allowance(private_ws, Meter.AI_DRAFTS, Decimal(2), AllowanceBehaviour.PAUSE)
    await record(private_ws, Meter.AI_DRAFTS, 2, new_key(Meter.AI_DRAFTS))
    d = line((await client.get(url(private_ws), headers=h)).json(), "ai_drafts")
    assert (d["limit"], d["mode"], d["source"], d["paused"], d["overridden"]) == (
        "2.0000",
        "pause",
        "plan",
        True,
        False,
    )
    usage = (await client.get(USAGE, headers=private_ws.headers())).json()
    assert usage_line(usage, "ai_drafts")["paused"] is True  # enforcement agrees


async def test_changing_a_cap_re_arms_the_notices(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    h = operator.headers(staff_org)
    await put_limits(client, private_ws, h, [{"key": "ai_drafts", "limit": "10"}])
    first = await record(private_ws, Meter.AI_DRAFTS, 9, new_key(Meter.AI_DRAFTS))
    assert first.warned
    await put_limits(client, private_ws, h, [{"key": "ai_drafts", "limit": "100"}])
    again = await record(private_ws, Meter.AI_DRAFTS, 72, new_key(Meter.AI_DRAFTS))
    assert again.warned  # 81 of 100: the 80% notice went out again
