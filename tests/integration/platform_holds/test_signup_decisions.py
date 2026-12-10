"""Approving and declining sign-ups (#713, ADR 0705): approve releases the hold, grants the first
1,500 credits of the month it runs in (never the next period's), welcomes the creator through the
workspace's outbox; decline holds `declined`, schedules the data-rights deletion, emails through
the platform workspace's outbox; both leave `ops_audit`, tenant audit and events, and refuse a
workspace that isn't pending; another workspace is never touched."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.auth.fake import FakeOrganizationDirectory
from app.core import clock, copy
from app.core.ai_credits import CreditEntryKind
from app.core.ai_usage import format_period, period_of
from app.core.config import get_settings
from app.core.platform_ops_constants import PLATFORM_TENANT_ID
from app.schemas.data_rights import DataRequestRead
from app.services.data_rights_service import DataRightsService
from tests.integration.ai_credits.support import balance, entries
from tests.integration.billing.support import cycle, subscription
from tests.integration.ops.conftest import PersonFactory, make_person, staff_org
from tests.integration.platform_holds.signup_support import (
    API,
    SIGNUPS,
    Operator,
    Signup,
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

D = Decimal
SECRET = "Looks like a spam ring (internal)"


async def _pending(
    client: httpx.AsyncClient,
    directory: FakeOrganizationDirectory,
    sessions: async_sessionmaker[AsyncSession],
    op: Operator,
) -> Signup:
    await set_switch(client, op, True)
    return await sign_up(client, directory, sessions)


async def test_approve_activates_grants_and_welcomes(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    signup = await _pending(client, directory, api_sessions, op)
    ws = signup.workspace
    assert await subscription(ws) is None

    r = await client.post(
        f"{SIGNUPS}/{signup.tenant_id}/approve", headers=op.headers(), json={"note": "Looks fine"}
    )
    assert r.status_code == 200, r.text
    read = r.json()
    assert read["status"] == "active"
    assert read["decision_note"] == "Looks fine"
    assert read["decided_at"] is not None
    assert read["creator_email"] == signup.email

    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold is None
    # The first grant: this month's, on the early-access plan, once.
    sub = await subscription(ws)
    assert sub is not None
    assert sub.plan_code == "early_access"
    (grant,) = await entries(ws, CreditEntryKind.GRANT)
    month = format_period(period_of(clock.now(), "UTC"))
    assert grant.source_key == f"grant:early_access:{month}"
    assert await balance(ws) == D(1500)
    # The welcome email, in the workspace's outbox, to the creator.
    (mail,) = await outbox(ws, "notification.email")
    assert mail.payload["to"] == signup.email
    assert mail.payload["subject"] == "Your EximFlow workspace is ready"
    assert "1,500 AI credits a month" in mail.payload["body_text"]
    assert mail.status == "pending"
    assert mail.subject_id == ws.owner_id
    # Audit and events: the tenant's own, with no operator identity; the operator's in ops_audit.
    assert len(await tenant_audits(ws, copy.SIGNUP_APPROVAL["approved_line"])) == 1
    assert len(await events(ws, "workspace.signup_approved")) == 1
    assert len(await events(ws, "workspace.released")) == 1
    [audit] = await ops_rows(api_sessions, str(signup.tenant_id), "signup.approved")
    assert audit.actor_user_id == op.person.user_id
    assert audit.details == {"note": "Looks fine"}
    # Members reach the app now; the monthly job adds nothing.
    assert (await client.get(f"{API}/parties", headers=signup.headers())).status_code == 200
    again = await cycle(ws)
    assert again.granted == 0
    assert len(await entries(ws, CreditEntryKind.GRANT)) == 1
    # Approving twice is a conflict and changes nothing.
    twice = await client.post(
        f"{SIGNUPS}/{signup.tenant_id}/approve", headers=op.headers(), json={}
    )
    assert twice.status_code == 409
    assert twice.json()["details"]["code"] == "signup_not_pending"
    assert len(await entries(ws, CreditEntryKind.GRANT)) == 1


async def test_approve_in_a_later_month_grants_that_month(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    """Pending skips the plan and the monthly job, so approval after a month change still posts
    the grant of the month it happens in (not the next one)."""
    op = await operator(make_person, staff_org)
    signup = await _pending(client, directory, api_sessions, op)
    ws = signup.workspace
    later = clock.now() + timedelta(days=45)
    # The hourly job during the wait posts nothing and writes no subscription.
    with clock.frozen_at(later):
        skipped = await cycle(ws)
    assert skipped.skipped == "held"
    assert skipped.granted == 0
    assert await subscription(ws) is None
    with clock.frozen_at(later):
        r = await client.post(
            f"{SIGNUPS}/{signup.tenant_id}/approve", headers=op.headers(), json={}
        )
    assert r.status_code == 200, r.text
    (grant,) = await entries(ws, CreditEntryKind.GRANT)
    assert grant.source_key == f"grant:early_access:{format_period(period_of(later, 'UTC'))}"
    assert await balance(ws) == D(1500)


async def test_decline_holds_schedules_deletion_and_emails(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    signup = await _pending(client, directory, api_sessions, op)
    ws = signup.workspace
    r = await client.post(
        f"{SIGNUPS}/{signup.tenant_id}/decline", headers=op.headers(), json={"reason": SECRET}
    )
    assert r.status_code == 200, r.text
    read = r.json()
    assert read["status"] == "declined"
    assert read["decision_note"] == SECRET
    grace = timedelta(days=get_settings().workspace_delete_grace_days)

    tenant = await tenant_row(api_sessions, signup.tenant_id)
    assert tenant.platform_hold == "declined"
    assert tenant.platform_hold_reason == SECRET
    # Deletion is scheduled, never synchronous: a delete request, the purge timer, nothing gone.
    (request,) = await delete_requests(ws)
    assert request.status == "scheduled"
    assert request.requested_by is None
    assert request.scheduled_for is not None
    assert abs((request.scheduled_for - (clock.now() + grace)).total_seconds()) < 120
    assert read["deletion_scheduled_for"] is not None
    (timer,) = await purge_timers(ws)
    assert timer.due_at == request.scheduled_for
    assert tenant.status == "active"
    # The decline email goes through the platform workspace's outbox, not the held one.
    assert await outbox(ws) == []
    # The platform outbox is shared by every test: keep only this sign-up's mail.
    (mail,) = [
        m
        for m in await outbox(platform(api_sessions), "operator.email")
        if m.payload.get("to") == signup.email
    ]
    assert mail.payload["subject"] == "About your EximFlow sign-up"
    assert SECRET in mail.payload["body_text"]
    assert get_settings().support_inbox_address in mail.payload["body_text"]
    assert mail.tenant_id == PLATFORM_TENANT_ID
    # Audit, events and ops_audit; the reason is internal to the tenant's rows.
    assert len(await tenant_audits(ws, copy.SIGNUP_APPROVAL["declined_line"])) == 1
    assert len(await events(ws, "workspace.signup_declined")) == 1
    for event in await events(ws, "workspace.held", "workspace.signup_declined"):
        assert SECRET not in str(event.payload)
    [audit] = await ops_rows(api_sessions, str(signup.tenant_id), "signup.declined")
    assert audit.actor_user_id == op.person.user_id
    assert audit.details["reason"] == SECRET
    # Members are refused with the declined code; an entry in the `declined` list.
    refused = await client.get(f"{API}/parties", headers=signup.headers())
    assert refused.status_code == 403
    assert refused.json()["details"]["code"] == "workspace_declined"
    assert SECRET not in refused.text
    assert await balance(ws) is None
    # Declining twice, or approving a declined sign-up, is a conflict.
    for action, payload in (("decline", {"reason": "again"}), ("approve", {})):
        again = await client.post(
            f"{SIGNUPS}/{signup.tenant_id}/{action}", headers=op.headers(), json=payload
        )
        assert again.status_code == 409
        assert again.json()["details"]["code"] == "signup_not_pending"
    assert len(await delete_requests(ws)) == 1


async def test_not_pending_409(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    active = await sign_up(client, directory, api_sessions)  # switch off: never pending
    for action, payload in (("approve", {}), ("decline", {"reason": "No"})):
        r = await client.post(
            f"{SIGNUPS}/{active.tenant_id}/{action}", headers=op.headers(), json=payload
        )
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "signup_not_pending"
    assert (await tenant_row(api_sessions, active.tenant_id)).platform_hold is None
    assert await delete_requests(active.workspace) == []
    assert await ops_rows(api_sessions, str(active.tenant_id)) == []
    # A decline needs a reason, and a note is at most 500 characters.
    pending = await _pending(client, directory, api_sessions, op)
    for url, payload in (
        (f"{SIGNUPS}/{pending.tenant_id}/decline", {}),
        (f"{SIGNUPS}/{pending.tenant_id}/decline", {"reason": ""}),
        (f"{SIGNUPS}/{pending.tenant_id}/decline", {"reason": "x" * 501}),
        (f"{SIGNUPS}/{pending.tenant_id}/approve", {"note": "x" * 501}),
    ):
        assert (await client.post(url, headers=op.headers(), json=payload)).status_code == 422
    assert (await tenant_row(api_sessions, pending.tenant_id)).platform_hold == "pending_approval"


async def test_decision_on_a_not_b(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    b = await sign_up(client, directory, api_sessions)  # active (the switch is off)
    c = await sign_up(client, directory, api_sessions)
    a = await _pending(client, directory, api_sessions, op)
    r = await client.post(f"{SIGNUPS}/{a.tenant_id}/approve", headers=op.headers(), json={})
    assert r.status_code == 200, r.text
    assert await balance(a.workspace) == D(1500)
    await set_switch(client, op, True)
    d = await sign_up(client, directory, api_sessions)
    e = await sign_up(client, directory, api_sessions)
    r = await client.post(
        f"{SIGNUPS}/{d.tenant_id}/decline", headers=op.headers(), json={"reason": "No"}
    )
    assert r.status_code == 200, r.text
    # E still waits; B and C are as they were; D's decision wrote nothing to E.
    assert (await tenant_row(api_sessions, e.tenant_id)).platform_hold == "pending_approval"
    assert await delete_requests(e.workspace) == []
    assert await balance(e.workspace) is None
    for other in (b, c):
        assert (await tenant_row(api_sessions, other.tenant_id)).platform_hold is None
        assert len(await entries(other.workspace, CreditEntryKind.GRANT)) == 1
        assert await outbox(other.workspace, "notification.email") == []
        assert await ops_rows(api_sessions, str(other.tenant_id)) == []
    assert await ops_rows(api_sessions, str(e.tenant_id)) == []


async def test_unknown_or_platform_404(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    from tests.integration.conftest import provision_workspace

    op = await operator(make_person, staff_org)
    staffed = await provision_workspace(api_sessions, early_access=True)
    for target in (uuid.uuid4(), PLATFORM_TENANT_ID, staffed.tenant_id):
        for action, payload in (("approve", {}), ("decline", {"reason": "No"})):
            r = await client.post(
                f"{SIGNUPS}/{target}/{action}", headers=op.headers(), json=payload
            )
            assert r.status_code == 404, (target, action, r.text)
            assert r.json()["details"]["code"] == "workspace_not_found"
    assert (await tenant_row(api_sessions, staffed.tenant_id)).platform_hold is None
    assert await delete_requests(staffed) == []


async def test_decline_is_retryable_after_the_deletion_fails(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    op = await operator(make_person, staff_org)
    signup = await _pending(client, directory, api_sessions, op)
    ws = signup.workspace
    real = DataRightsService.schedule_delete_by_platform
    calls = {"n": 0}

    async def flaky(self: DataRightsService, reason: str) -> DataRequestRead:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient database error")
        return await real(self, reason)

    monkeypatch.setattr(DataRightsService, "schedule_delete_by_platform", flaky)
    url = f"{SIGNUPS}/{signup.tenant_id}/decline"
    failed = await client.post(url, headers=op.headers(), json={"reason": SECRET})
    assert failed.status_code == 500
    # The hold changed, nothing else did.
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold == "declined"
    assert await delete_requests(ws) == []
    assert await ops_rows(api_sessions, str(signup.tenant_id), "signup.declined") == []

    r = await client.post(url, headers=op.headers(), json={"reason": SECRET})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "declined"
    assert r.json()["deletion_scheduled_for"] is not None
    (request,) = await delete_requests(ws)
    assert request.status == "scheduled"
    assert len(await purge_timers(ws)) == 1
    assert len(await ops_rows(api_sessions, str(signup.tenant_id), "signup.declined")) == 1
    assert len(await events(ws, "workspace.signup_declined")) == 1
    assert len(await outbox(platform(api_sessions), "operator.email")) >= 1
    # Declined and scheduled: a third decline is the usual conflict.
    again = await client.post(url, headers=op.headers(), json={"reason": SECRET})
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "signup_not_pending"
    assert len(await delete_requests(ws)) == 1
