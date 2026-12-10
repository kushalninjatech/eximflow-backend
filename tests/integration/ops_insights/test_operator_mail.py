"""Operator emails (#712 AC1-AC6): the instant new-sign-up notice and the Monday digest reach
every active platform operator, one `operator.email` item each in the platform workspace's outbox
(never a customer workspace's), once only, never fail a sign-up, and carry no customer content.

The platform outbox and the operator list are shared by every test of the worker's database, so
each test looks only at the keys of its own sign-up or its own week (a Monday far in the future)."""

from __future__ import annotations

import random
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.auth.fake import FakeOrganizationDirectory
from app.core import clock
from app.core.config import get_settings
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole
from app.db.session import system_session, tenant_session
from app.models.outbox import OutboxItem
from app.models.tenant import Tenant
from app.services import workspace_creation_service
from app.services.operator_mail_service import OperatorMailService
from app.services.platform_ops_service import PlatformOpsService
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.ops.conftest import PersonFactory, make_person, staff_org
from tests.integration.ops_insights.test_collector import (
    CONTENT,
    add_content,
    collect,
    sys_ctx,
)
from tests.integration.ops_insights.test_insights_api import at, set_created, snap
from tests.integration.platform_holds.signup_support import (
    Signup,
    platform,
    sign_up,
    switch_off,
    tenant_row,
)
from tests.integration.test_create_workspace_api import (
    URL,
    body,
    directory,
    headers,
    person,
)

__all__ = ["directory", "make_person", "staff_org", "switch_off"]

D = Decimal


async def items(sessions: async_sessionmaker[AsyncSession], prefix: str) -> list[OutboxItem]:
    """The platform outbox items whose idempotency key starts with `prefix`."""
    async with tenant_session(sys_ctx(platform(sessions)), sessions) as s:
        stmt = (
            select(OutboxItem)
            .where(OutboxItem.idempotency_key.like(f"{prefix}%"))
            .order_by(OutboxItem.idempotency_key)
        )
        return list((await s.execute(stmt)).scalars())


def service(sessions: async_sessionmaker[AsyncSession], **settings: Any) -> OperatorMailService:
    return OperatorMailService(sessions, get_settings().model_copy(update=settings))


async def signup_items(
    sessions: async_sessionmaker[AsyncSession], signup: Signup
) -> list[OutboxItem]:
    return await items(sessions, f"signup:{signup.tenant_id}:")


def monday() -> date:
    """A Monday in a week no other test uses."""
    return date(2040, 1, 2) + timedelta(weeks=random.randint(0, 2500))


async def test_signup_notice_per_operator(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_person: PersonFactory,
) -> None:
    first = await make_person(OperatorRole.OPERATOR)
    second = await make_person(OperatorRole.REVIEWER)
    signup = await sign_up(
        client,
        directory,
        api_sessions,
        name="Meridian Exports Synthetic",
        country="in",
        base_currency="inr",
        trade_roles=["exporter"],
    )
    sent = await signup_items(api_sessions, signup)
    expected = {
        f"signup:{signup.tenant_id}:{uid}"
        for uid, _email in await service(api_sessions).recipients()
    }
    assert {first.user_id, second.user_id} <= {
        uid for uid, _ in await service(api_sessions).recipients()
    }
    assert {i.idempotency_key for i in sent} == expected
    by_to = {i.payload["to"]: i for i in sent}
    assert {first.email, second.email} <= set(by_to)
    item = by_to[first.email]
    assert (item.kind, item.tenant_id) == ("operator.email", PLATFORM_TENANT_ID)
    assert item.payload["subject"] == "New sign-up: Meridian Exports Synthetic (IN)"
    text = item.payload["body_text"]
    assert "Name: Meridian Exports Synthetic" in text
    assert "Country: IN · Currency: INR · Trade: exporter" in text
    assert "Status: active" in text
    assert "Signed up from: example.test" in text
    assert "Open the platform console: /ops" in text
    assert signup.email not in text
    assert signup.email not in str(item.payload)
    assert item.payload["summary"]


async def test_pending_signup_says_so(
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    make_person: PersonFactory,
) -> None:
    """A workspace held for approval (#713) is reported as such. The hold is set on the row
    directly: the switch itself is one global row that sign-up approval's own tests own."""
    await make_person(OperatorRole.OPERATOR)
    ws = await make_workspace()
    async with system_session(api_sessions) as s:
        await s.execute(
            update(Tenant)
            .where(Tenant.id == ws.tenant_id)
            .values(platform_hold="pending_approval", platform_hold_at=clock.now())
        )
    assert await service(api_sessions).notify_signup(ws.tenant_id) >= 1
    sent = await items(api_sessions, f"signup:{ws.tenant_id}:")
    assert sent
    assert all("Status: pending approval" in i.payload["body_text"] for i in sent)


async def test_resumed_creation_no_duplicate(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_person: PersonFactory,
) -> None:
    await make_person(OperatorRole.OPERATOR)
    subject, key = person(directory), str(uuid.uuid4())
    payload = body()
    first = await client.post(URL, json=payload, headers=headers(subject, key))
    assert first.status_code == 201, first.text
    tenant_id = uuid.UUID(first.json()["tenant_id"])
    before = await items(api_sessions, f"signup:{tenant_id}:")
    assert before
    again = await client.post(URL, json=payload, headers=headers(subject, key))
    assert again.status_code == 201, again.text
    assert again.json()["tenant_id"] == str(tenant_id)
    after = await items(api_sessions, f"signup:{tenant_id}:")
    assert [i.id for i in after] == [i.id for i in before]
    # Asked again directly (a webhook or retry racing the request): nothing new either.
    assert await service(api_sessions).notify_signup(tenant_id) == 0


async def test_revoked_operator_excluded(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_person: PersonFactory,
) -> None:
    gone = await make_person(OperatorRole.OPERATOR)
    stays = await make_person(OperatorRole.OPERATOR)
    await PlatformOpsService(api_sessions, get_settings()).revoke(gone.email)
    signup = await sign_up(client, directory, api_sessions)
    recipients = {i.payload["to"] for i in await signup_items(api_sessions, signup)}
    assert stays.email in recipients
    assert gone.email not in recipients
    assert not [
        i
        for i in await signup_items(api_sessions, signup)
        if str(gone.user_id) in i.idempotency_key
    ]


async def test_non_operator_owner_gets_nothing(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_person: PersonFactory,
) -> None:
    await make_person(OperatorRole.OPERATOR)
    plain = await make_person()  # a person, not an operator
    signup = await sign_up(client, directory, api_sessions)
    sent = await signup_items(api_sessions, signup)
    assert sent
    recipients = {i.payload["to"] for i in sent}
    assert signup.email not in recipients
    assert plain.email not in recipients


async def test_notice_failure_does_not_fail_creation(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(self: OperatorMailService, tenant_id: uuid.UUID) -> int:
        raise RuntimeError("outbox unavailable")

    logged: list[str] = []

    class Spy:
        def __getattr__(self, level: str) -> Any:
            return lambda event, **kw: logged.append(event)

    monkeypatch.setattr(OperatorMailService, "notify_signup", boom)
    monkeypatch.setattr(workspace_creation_service, "log", Spy())
    signup = await sign_up(client, directory, api_sessions)
    assert (await tenant_row(api_sessions, signup.tenant_id)).status == "active"
    assert "operator_signup_notice_failed" in logged
    assert await signup_items(api_sessions, signup) == []


async def test_signup_notice_switch_off(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await make_person(OperatorRole.OPERATOR)
    monkeypatch.setattr(get_settings(), "ops_signup_notice_enabled", False)
    signup = await sign_up(client, directory, api_sessions)
    assert await signup_items(api_sessions, signup) == []


async def _week(
    sessions: async_sessionmaker[AsyncSession], make_workspace: WorkspaceFactory, today: date
) -> tuple[Workspace, Workspace]:
    """Two workspaces created long before the week, with snapshots inside it."""
    big, small = await make_workspace(), await make_workspace()
    for ws in (big, small):
        await set_created(ws, at(today - timedelta(days=60), 9))
    await snap(
        sessions,
        big,
        today - timedelta(days=3),
        credits_used_day=D("9000.5"),
        cost_usd_mtd=D("120.10"),
        active_members_7d=2,
        last_active_at=at(today - timedelta(days=3)),
        open_credit_requests=1,
        credit_state="low",
        first_party_at=at(today - timedelta(days=50)),
    )
    await snap(
        sessions,
        small,
        today - timedelta(days=2),
        credits_used_day=D(40),
        cost_usd_mtd=D("3.00"),
        credit_state="exhausted",
    )
    return big, small


async def test_weekly_digest_once_per_week(
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    make_person: PersonFactory,
) -> None:
    today = monday()
    await make_person(OperatorRole.OPERATOR)
    big, small = await _week(api_sessions, make_workspace, today)
    # The platform workspace is never listed, even with a snapshot of its own.
    await snap(
        api_sessions, platform(api_sessions), today - timedelta(days=1), credits_used_day=D(5)
    )
    svc = service(api_sessions)
    recipients = await svc.recipients()
    assert await svc.send_weekly_digest(today=today) == len(recipients) >= 1
    iso = today.isocalendar()
    prefix = f"ops-digest:{iso.year}-W{iso.week:02d}:"
    sent = await items(api_sessions, prefix)
    assert {i.idempotency_key for i in sent} == {f"{prefix}{uid}" for uid, _ in recipients}
    assert all(i.kind == "operator.email" and i.tenant_id == PLATFORM_TENANT_ID for i in sent)
    assert {i.payload["to"] for i in sent} == {email for _, email in recipients}
    text = sent[0].payload["body_text"]
    assert sent[0].payload["subject"] == (
        "EximFlow weekly: 0 sign-ups, 9,040.5 credits used, $123.10 AI cost"
    )
    assert "Top workspaces by AI credits used" in text
    assert text.index(f"- {await name_of(api_sessions, big)}: 9,000.5 credits") < text.index(
        f"- {await name_of(api_sessions, small)}: 40 credits"
    )
    assert "Near zero credits (1)" in text
    assert "Out of credits (1)" in text
    assert "Open top-up requests: 1" in text
    assert await name_of(api_sessions, platform(api_sessions)) not in text
    # The same week again (a retried or doubled task) sends nothing more.
    assert await svc.send_weekly_digest(today=today) == 0
    assert len(await items(api_sessions, prefix)) == len(sent)


async def name_of(sessions: async_sessionmaker[AsyncSession], ws: Workspace) -> str:
    return (await tenant_row(sessions, ws.tenant_id)).name


async def test_digest_disabled(
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    make_person: PersonFactory,
) -> None:
    today = monday()
    await make_person(OperatorRole.OPERATOR)
    await _week(api_sessions, make_workspace, today)
    assert (
        await service(api_sessions, ops_digest_enabled=False).send_weekly_digest(today=today) == 0
    )
    iso = today.isocalendar()
    assert await items(api_sessions, f"ops-digest:{iso.year}-W{iso.week:02d}:") == []


async def test_empty_week_digest(
    api_sessions: async_sessionmaker[AsyncSession], make_person: PersonFactory
) -> None:
    today = monday()
    await make_person(OperatorRole.OPERATOR)
    assert await service(api_sessions).send_weekly_digest(today=today) >= 1
    iso = today.isocalendar()
    (first, *_rest) = await items(api_sessions, f"ops-digest:{iso.year}-W{iso.week:02d}:")
    assert "No activity recorded this week." in first.payload["body_text"]


async def test_emails_have_no_customer_content(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_workspace: WorkspaceFactory,
    make_person: PersonFactory,
) -> None:
    today = monday()
    await make_person(OperatorRole.OPERATOR)
    ws = await make_workspace()
    day = today - timedelta(days=2)
    await set_created(ws, at(today - timedelta(days=60), 9))
    await add_content(ws, locked_at=at(day, 10), decided_at=at(day, 11))
    await collect(ws, day)
    signup = await sign_up(client, directory, api_sessions)
    await service(api_sessions).send_weekly_digest(today=today)
    iso = today.isocalendar()
    sent = await items(api_sessions, f"ops-digest:{iso.year}-W{iso.week:02d}:")
    sent += await signup_items(api_sessions, signup)
    assert sent
    for item in sent:
        everything = f"{item.payload['subject']}\n{item.payload['body_text']}"
        for secret in CONTENT:
            assert secret not in everything
    platform_name = await name_of(api_sessions, platform(api_sessions))
    assert all(platform_name not in i.payload["body_text"] for i in sent)


async def test_items_only_in_platform_outbox(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    make_workspace: WorkspaceFactory,
    make_person: PersonFactory,
) -> None:
    today = monday()
    await make_person(OperatorRole.OPERATOR)
    big, small = await _week(api_sessions, make_workspace, today)
    signup = await sign_up(client, directory, api_sessions)
    await service(api_sessions).send_weekly_digest(today=today)
    for ws in (big, small, signup.workspace):
        async with tenant_session(sys_ctx(ws), api_sessions) as s:
            kinds = set((await s.execute(select(OutboxItem.kind))).scalars())
        assert "operator.email" not in kinds
    assert await signup_items(api_sessions, signup)


async def test_notice_for_old_workspace_is_not_sent(
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: WorkspaceFactory,
    make_person: PersonFactory,
) -> None:
    await make_person(OperatorRole.OPERATOR)
    ws = await make_workspace()
    await set_created(ws, clock.now() - timedelta(days=3))
    assert await service(api_sessions).notify_signup(ws.tenant_id) == 0
