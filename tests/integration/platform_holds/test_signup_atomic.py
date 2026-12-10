"""A sign-up decision and its `ops_audit` row stand or fall together (#796, ADR 0705).

Approve runs everything (first grant, welcome email, tenant audit and event, `ops_audit`) inside
the hold's own transaction through `in_txn`, so a failed audit write leaves the workspace pending.
Decline keeps the hold change and the deletion in separate transactions (the retry path pinned by
`test_decline_is_retryable_after_the_deletion_fails`); a failed audit write there rolls back the
deletion step and a retry completes it, with the email queued once."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.auth.fake import FakeOrganizationDirectory
from app.core import copy
from app.core.ai_credits import CreditEntryKind
from app.core.exceptions import NotFoundError
from app.models.outbox import OutboxItem
from app.repositories.platform_ops import PlatformOpsRepository
from app.repositories.reliability import OutboxRepository
from app.schemas.data_rights import DataRequestRead
from app.services.data_rights_service import DataRightsService
from app.services.platform_ops_service import PlatformOpsService
from tests.integration.ai_credits.support import entries
from tests.integration.billing.support import subscription
from tests.integration.ops.conftest import PersonFactory, make_person, staff_org
from tests.integration.platform_holds.signup_support import (
    SIGNUPS,
    delete_requests,
    events,
    operator,
    ops_rows,
    outbox,
    platform,
    purge_timers,
    set_switch,
    sign_up,
    switch_off,
    tenant_audits,
    tenant_row,
)
from tests.integration.test_create_workspace_api import directory

__all__ = ["directory", "make_person", "staff_org", "switch_off"]


def _fail_audit(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    real = PlatformOpsService.audit

    async def audit(repo: PlatformOpsRepository, **kw: Any) -> None:
        if kw["action"] == action:
            raise RuntimeError("ops_audit write failed")
        await real(repo, **kw)

    monkeypatch.setattr(PlatformOpsService, "audit", staticmethod(audit))


async def test_approve_audit_failure_changes_nothing(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    signup = await sign_up(client, directory, api_sessions)
    ws = signup.workspace
    url = f"{SIGNUPS}/{signup.tenant_id}/approve"
    with monkeypatch.context() as m:
        _fail_audit(m, "signup.approved")
        failed = await client.post(url, headers=op.headers(), json={"note": "ok"})
    assert failed.status_code == 500
    # Nothing changed: still pending, no ops_audit row, no email, no grant, no tenant rows.
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold == "pending_approval"
    assert await ops_rows(api_sessions, str(signup.tenant_id)) == []
    assert await outbox(ws, "notification.email") == []
    assert await subscription(ws) is None
    assert await entries(ws, CreditEntryKind.GRANT) == []
    assert await tenant_audits(ws, copy.SIGNUP_APPROVAL["approved_line"]) == []
    assert await events(ws, "workspace.signup_approved", "workspace.released") == []

    # The decision can be made again, and then everything is there once.
    r = await client.post(url, headers=op.headers(), json={"note": "ok"})
    assert r.status_code == 200, r.text
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold is None
    assert len(await ops_rows(api_sessions, str(signup.tenant_id), "signup.approved")) == 1
    assert len(await outbox(ws, "notification.email")) == 1
    assert len(await entries(ws, CreditEntryKind.GRANT)) == 1


async def test_approve_email_failure_rolls_back_the_release(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    signup = await sign_up(client, directory, api_sessions)

    async def boom(self: OutboxRepository, **kw: Any) -> None:
        raise RuntimeError("outbox down")

    with monkeypatch.context() as m:
        m.setattr(OutboxRepository, "enqueue", boom)
        failed = await client.post(
            f"{SIGNUPS}/{signup.tenant_id}/approve", headers=op.headers(), json={}
        )
    assert failed.status_code == 500
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold == "pending_approval"
    assert await ops_rows(api_sessions, str(signup.tenant_id)) == []
    assert await entries(signup.workspace, CreditEntryKind.GRANT) == []


async def test_decline_audit_failure_is_retried_to_completion(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    signup = await sign_up(client, directory, api_sessions)
    ws = signup.workspace
    url = f"{SIGNUPS}/{signup.tenant_id}/decline"
    with monkeypatch.context() as m:
        _fail_audit(m, "signup.declined")
        failed = await client.post(url, headers=op.headers(), json={"reason": "No"})
    assert failed.status_code == 500
    # The hold change and the email stand; the audit write and the deletion step share one
    # transaction: neither happened.
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold == "declined"
    assert len(await _mails(api_sessions, signup.email)) == 1
    assert await ops_rows(api_sessions, str(signup.tenant_id)) == []
    assert await delete_requests(ws) == []
    assert await purge_timers(ws) == []
    assert await tenant_audits(ws, copy.SIGNUP_APPROVAL["declined_line"]) == []
    assert await events(ws, "workspace.signup_declined") == []

    r = await client.post(url, headers=op.headers(), json={"reason": "No"})
    assert r.status_code == 200, r.text
    assert len(await ops_rows(api_sessions, str(signup.tenant_id), "signup.declined")) == 1
    assert len(await delete_requests(ws)) == 1
    assert len(await _mails(api_sessions, signup.email)) == 1  # once across both attempts


async def _mails(sessions: async_sessionmaker[AsyncSession], to: str) -> list[OutboxItem]:
    return [
        m for m in await outbox(platform(sessions), "operator.email") if m.payload.get("to") == to
    ]


async def test_decline_email_failure_is_retried(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The email enqueue fails right after the switch: the sign-up is `declined` with nothing
    else done; a retry queues the email once and schedules the deletion."""
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    signup = await sign_up(client, directory, api_sessions)
    ws = signup.workspace
    url = f"{SIGNUPS}/{signup.tenant_id}/decline"
    real = OutboxRepository.enqueue

    async def boom(self: OutboxRepository, **kw: Any) -> OutboxItem:
        raise RuntimeError("outbox down")

    with monkeypatch.context() as m:
        m.setattr(OutboxRepository, "enqueue", boom)
        failed = await client.post(url, headers=op.headers(), json={"reason": "No"})
    assert failed.status_code == 500
    assert real is OutboxRepository.enqueue
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold == "declined"
    assert await _mails(api_sessions, signup.email) == []
    assert await delete_requests(ws) == []
    assert await ops_rows(api_sessions, str(signup.tenant_id)) == []

    r = await client.post(url, headers=op.headers(), json={"reason": "No"})
    assert r.status_code == 200, r.text
    assert len(await _mails(api_sessions, signup.email)) == 1
    assert len(await delete_requests(ws)) == 1
    assert len(await ops_rows(api_sessions, str(signup.tenant_id), "signup.declined")) == 1


async def test_decline_race_loser_writes_nothing(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A retry that sees no deletion yet but loses the race to schedule it is a 409 and adds no
    second tenant audit, event or `ops_audit` row."""
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    signup = await sign_up(client, directory, api_sessions)
    ws = signup.workspace
    url = f"{SIGNUPS}/{signup.tenant_id}/decline"
    done = await client.post(url, headers=op.headers(), json={"reason": "No"})
    assert done.status_code == 200, done.text

    async def not_yet(self: DataRightsService) -> DataRequestRead:
        raise NotFoundError("no deletion yet")  # the loser's stale check

    with monkeypatch.context() as m:
        m.setattr(DataRightsService, "current_delete", not_yet)
        lost = await client.post(url, headers=op.headers(), json={"reason": "No"})
    assert lost.status_code == 409
    assert lost.json()["details"]["code"] == "signup_not_pending"
    assert len(await delete_requests(ws)) == 1
    assert len(await ops_rows(api_sessions, str(signup.tenant_id), "signup.declined")) == 1
    assert len(await events(ws, "workspace.signup_declined")) == 1
    assert len(await tenant_audits(ws, copy.SIGNUP_APPROVAL["declined_line"])) == 1
