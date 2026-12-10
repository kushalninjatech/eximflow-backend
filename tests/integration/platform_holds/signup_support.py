"""Helpers for the sign-up approval tests (#713, ADR 0705): the switch, sign-ups through the app
flow, and the rows a decision leaves."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.auth.fake import FakeOrganizationDirectory
from app.core.platform_ops_constants import (
    PLATFORM_TENANT_ID,
    SIGNUP_APPROVAL_REQUIRED,
    OperatorRole,
)
from app.db.session import system_session, tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.data_rights import TenantDataRequest
from app.models.outbox import OutboxItem, Timer
from app.models.platform_ops import OpsAudit
from app.models.platform_settings import PlatformSetting
from app.models.tenant import Tenant
from tests.integration.ai_credits.support import sys_ctx
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import Person, PersonFactory
from tests.integration.test_create_workspace_api import URL, body, headers, person, tenants_of

SWITCH = "/ops/v1/settings/signup-approval"
SIGNUPS = "/ops/v1/signups"
API = "/api/v1"


@pytest.fixture(autouse=True)
async def switch_off(owner_sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[None]:
    """The switch is one global row shared by every test of the worker: no row (off) before and
    after each test. The app role has no DELETE, so the owner role clears it."""

    async def clear() -> None:
        async with owner_sessions() as s, s.begin():
            await s.execute(
                delete(PlatformSetting).where(PlatformSetting.key == SIGNUP_APPROVAL_REQUIRED)
            )

    await clear()
    yield
    await clear()


@dataclass(frozen=True)
class Operator:
    person: Person
    org: str

    def headers(self) -> dict[str, str]:
        return self.person.headers(self.org)


async def operator(
    make_person: PersonFactory, staff_org: str, role: OperatorRole = OperatorRole.OPERATOR
) -> Operator:
    return Operator(await make_person(role), staff_org)


async def set_switch(client: httpx.AsyncClient, op: Operator, required: bool) -> None:
    r = await client.put(SWITCH, headers=op.headers(), json={"required": required})
    assert r.status_code == 200, r.text
    assert r.json()["required"] is required


@dataclass(frozen=True)
class Signup:
    tenant_id: uuid.UUID
    subject: str
    org_id: str
    email: str
    workspace: Workspace

    def headers(self) -> dict[str, str]:
        return headers(self.subject, org=self.org_id)


async def sign_up(
    client: httpx.AsyncClient,
    directory: FakeOrganizationDirectory,
    sessions: async_sessionmaker[AsyncSession],
    **kw: Any,
) -> Signup:
    """A new workspace through `POST /workspaces` by a new person."""
    subject = person(directory)
    r = await client.post(URL, json=body(**kw), headers=headers(subject))
    assert r.status_code == 201, r.text
    (tenant,) = await tenants_of(sessions, subject)
    assert tenant.created_by_user_id is not None
    return Signup(
        tenant.id,
        subject,
        r.json()["external_org_id"],
        directory.users[subject].email,
        Workspace(
            tenant.id, tenant.created_by_user_id, r.json()["external_org_id"], subject, sessions
        ),
    )


async def tenant_row(sessions: async_sessionmaker[AsyncSession], tenant_id: uuid.UUID) -> Tenant:
    async with system_session(sessions) as s:
        return (await s.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one()


def platform(sessions: async_sessionmaker[AsyncSession]) -> Workspace:
    return Workspace(PLATFORM_TENANT_ID, uuid.uuid4(), "", "", sessions)


async def outbox(ws: Workspace, kind: str | None = None) -> list[OutboxItem]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(OutboxItem).order_by(OutboxItem.created_at, OutboxItem.id)
        if kind is not None:
            stmt = stmt.where(OutboxItem.kind == kind)
        return list((await s.execute(stmt)).scalars())


async def delete_requests(ws: Workspace) -> list[TenantDataRequest]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(TenantDataRequest).where(TenantDataRequest.kind == "delete")
        return list((await s.execute(stmt)).scalars())


async def purge_timers(ws: Workspace) -> list[Timer]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.kind == "workspace.purge")
        return list((await s.execute(stmt)).scalars())


async def events(ws: Workspace, *types: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type.in_(types)).order_by(DomainEvent.id)
        return list((await s.execute(stmt)).scalars())


async def tenant_audits(ws: Workspace, summary: str) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(
            AuditLog.subject_type == "tenant", AuditLog.summary == summary
        )
        return list((await s.execute(stmt)).scalars())


async def ops_rows(
    sessions: async_sessionmaker[AsyncSession],
    target_id: str,
    action: str | None = None,
    actor: uuid.UUID | None = None,
) -> list[OpsAudit]:
    async with system_session(sessions) as s:
        stmt = select(OpsAudit).where(OpsAudit.target_id == target_id).order_by(OpsAudit.at)
        if action is not None:
            stmt = stmt.where(OpsAudit.action == action)
        if actor is not None:
            stmt = stmt.where(OpsAudit.actor_user_id == actor)
        return list((await s.execute(stmt)).scalars())
