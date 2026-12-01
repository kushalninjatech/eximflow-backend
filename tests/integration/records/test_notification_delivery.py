"""Notification emails are re-checked when they are sent (ADR 0076, amendment 1): they carry no
approval, so the dispatcher re-resolves the member from our own rows and refuses, for good, an email
to someone who left, changed their address, or can no longer see the record."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import NotificationEmailSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.constants import Role
from app.core.record_constants import (
    DIGEST_EMAIL_SUBJECT,
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
)
from app.db.session import tenant_session
from app.repositories.reliability import OutboxRepository
from app.services.outbox_dispatcher import DispatchReport, OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.integration.payments.support import receivable
from tests.integration.records.conftest import API, ctx_for, member_id, ok, party, rows

pytestmark = pytest.mark.asyncio


async def _sql(ws: Workspace, sql: str, **params: Any) -> None:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await s.execute(text(sql), params)


async def _assign(
    client: httpx.AsyncClient, ws: Workspace, subject_type: str, subject_id: str, user: uuid.UUID
) -> uuid.UUID:
    """Assign a task to `user`; returns the id of the queued notification email."""
    await ok(
        await client.post(
            f"{API}/tasks",
            json={
                "subject_type": subject_type,
                "subject_id": subject_id,
                "title": "Check the draft",
                "assignee_user_id": str(user),
            },
            headers=ws.headers(),
        ),
        201,
    )
    # Only the assignment: issuing a PI also drafts its document, whose approval may notify too.
    [(item_id,)] = await rows(
        ws,
        "SELECT o.id FROM outbox o JOIN notifications n ON n.id = o.subject_id"
        " WHERE o.kind = :k AND n.recipient_id = :u AND n.kind = 'task_assigned'",
        k=NOTIFICATION_EMAIL_KIND,
        u=user,
    )
    return uuid.UUID(str(item_id))


async def _dispatch(ws: Workspace) -> tuple[DispatchReport, FakeSystemMailer]:
    mailer = FakeSystemMailer()
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        actions={NOTIFICATION_EMAIL_KIND: NotificationEmailSender(mailer)},
    )
    return await dispatcher.dispatch_tenant(ws.tenant_id), mailer


async def _refused(ws: Workspace, item_id: uuid.UUID, code: str) -> None:
    """Failed for good with `code`, with an audit line and an `outbox.failed` event."""
    [(status, error)] = await rows(
        ws, "SELECT status, last_error FROM outbox WHERE id = :id", id=item_id
    )
    assert (status, error) == ("failed", code)
    audit = await rows(
        ws, "SELECT changes->'error'->>'to' FROM audit_log WHERE subject_id = :id", id=item_id
    )
    assert (code,) in audit
    events = await rows(
        ws, "SELECT payload->>'reason' FROM domain_events WHERE subject_id = :id", id=item_id
    )
    assert len(events) == 1
    assert events[0][0].startswith("Not sent:")
    # Not retried: a later run sends nothing.
    again, mailer = await _dispatch(ws)
    assert (again.claimed, mailer.sent) == (0, {})


async def test_an_email_to_a_current_member_is_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    item = await _assign(client, ws, "party", p["id"], ops_id)
    report, mailer = await _dispatch(ws)
    assert report.outcomes[item] == "sent"
    [(email,)] = await rows(ws, "SELECT email FROM users WHERE id = :u", u=ops_id)
    assert [e.to for e in mailer.sent.values()] == [email]


async def test_a_member_removed_before_sending_gets_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    item = await _assign(client, ws, "party", p["id"], ops_id)
    await _sql(ws, "UPDATE memberships SET status = 'disabled' WHERE user_id = :u", u=ops_id)
    report, mailer = await _dispatch(ws)
    assert report.outcomes[item] == "failed"
    assert mailer.sent == {}
    await _refused(ws, item, "member_inactive")


async def test_a_changed_email_address_gets_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    item = await _assign(client, ws, "party", p["id"], ops_id)
    await _sql(
        ws,
        "UPDATE users SET email = :e WHERE id = :u",
        e=f"moved-{uuid.uuid4().hex[:6]}@example.test",
        u=ops_id,
    )
    report, mailer = await _dispatch(ws)
    assert report.outcomes[item] == "failed"
    assert mailer.sent == {}
    await _refused(ws, item, "member_email_changed")


async def test_a_member_who_lost_access_to_the_record_gets_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    finance_id = await member_id(ws, finance)
    inv = (await receivable(client, ws)).invoice["id"]
    item = await _assign(client, ws, "invoice", inv, finance_id)
    # Moved to operations: no finance access any more, so no email about an invoice. (Issuing
    # the order's PI drafted its document, whose finalize approval may still mail approvers.)
    await _sql(ws, "UPDATE memberships SET role = 'operations' WHERE user_id = :u", u=finance_id)
    [(notification_id,)] = await rows(ws, "SELECT subject_id FROM outbox WHERE id = :i", i=item)
    report, mailer = await _dispatch(ws)
    assert report.outcomes[item] == "failed"
    assert f"notification:{notification_id}" not in mailer.sent
    await _refused(ws, item, "member_no_access")


async def test_an_address_the_member_does_not_own_is_never_mailed(ws: Workspace) -> None:
    """The payload's `to` is only compared with the member's address, never trusted: an item
    pointing a member's digest at another address, or naming no member, is refused."""
    outsider = f"outsider-{uuid.uuid4().hex[:6]}@example.test"
    now = clock.now()
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        outbox = OutboxRepository(s)
        forged = await outbox.enqueue(
            tenant_id=ws.tenant_id,
            kind=NOTIFICATION_EMAIL_KIND,
            payload={"to": outsider, "subject": "Digest", "body_text": "x", "summary": "Digest"},
            idempotency_key=f"digest:{ws.owner_id}:forged",
            now=now,
            subject_type=DIGEST_EMAIL_SUBJECT,
            subject_id=ws.owner_id,
        )
        orphan = await outbox.enqueue(
            tenant_id=ws.tenant_id,
            kind=NOTIFICATION_EMAIL_KIND,
            payload={"to": outsider, "subject": "x", "body_text": "x", "summary": "x"},
            idempotency_key=f"notification:{uuid.uuid4()}",
            now=now,
            subject_type=NOTIFICATION_EMAIL_SUBJECT,
            subject_id=uuid.uuid4(),
        )
        forged_id, orphan_id = forged.id, orphan.id
    report, mailer = await _dispatch(ws)
    assert mailer.sent == {}
    assert report.outcomes == {forged_id: "failed", orphan_id: "failed"}
    await _refused(ws, forged_id, "member_email_changed")
    await _refused(ws, orphan_id, "member_inactive")


async def test_a_digest_to_a_current_member_is_sent(ws: Workspace) -> None:
    [(email,)] = await rows(ws, "SELECT email FROM users WHERE id = :u", u=ws.owner_id)
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        item = await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id,
            kind=NOTIFICATION_EMAIL_KIND,
            payload={"to": email, "subject": "Digest", "body_text": "x", "summary": "Digest"},
            idempotency_key=f"digest:{ws.owner_id}:today",
            now=clock.now(),
            subject_type=DIGEST_EMAIL_SUBJECT,
            subject_id=ws.owner_id,
        )
        item_id = item.id
    report, mailer = await _dispatch(ws)
    assert report.outcomes == {item_id: "sent"}
    assert [e.to for e in mailer.sent.values()] == [email]
