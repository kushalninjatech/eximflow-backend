"""A report schedule run emailed to one member recipient with its stored file attached (#890,
ADR 0076 amendment 2): the dispatcher re-checks, at send time, that the person is still a
non-external member recipient of a live schedule with the same address, and that every attached
key belongs to that run. Refusals fail for good. All data is synthetic."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.clients.mailer.base import SystemEmail
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import NotificationEmailSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import Role
from app.core.record_constants import (
    DIGEST_EMAIL_SUBJECT,
    NOTIFICATION_EMAIL_KIND,
    REPORT_SCHEDULE_RUN_EMAIL_SUBJECT,
)
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.report_schedule import ReportScheduleRun
from app.repositories.reliability import OutboxRepository
from app.services.outbox_dispatcher import DispatchReport, OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import ctx_for, member_id, party, rows
from tests.integration.reports.test_report_schedules_api import make, sql, user_id

pytestmark = pytest.mark.asyncio

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILE = b"PK\x03\x04synthetic order book"


class CountingStorage(FakeStorage):
    """FakeStorage that remembers every read and size lookup (tenant-scoped key)."""

    def __init__(self, inner: FakeStorage) -> None:
        super().__init__()
        self.objects = inner.objects
        self.reads: list[str] = []

    async def get(self, ctx: TenantContext, key: str) -> bytes:
        self.reads.append(f"{ctx.tenant_id}/{key}")
        return await super().get(ctx, key)

    async def size(self, ctx: TenantContext, key: str) -> int | None:
        self.reads.append(f"size:{ctx.tenant_id}/{key}")
        return await super().size(ctx, key)


async def _dispatch(ws: Workspace, storage: FakeStorage) -> tuple[DispatchReport, FakeSystemMailer]:
    mailer = FakeSystemMailer()
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        actions={NOTIFICATION_EMAIL_KIND: NotificationEmailSender(mailer, storage=lambda: storage)},
    )
    return await dispatcher.dispatch_tenant(ws.tenant_id), mailer


async def _refused(ws: Workspace, storage: FakeStorage, item_id: uuid.UUID, code: str) -> None:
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
    again, mailer = await _dispatch(ws, storage)
    assert (again.claimed, mailer.sent) == (0, {})


async def _exec(ws: Workspace, statement: str, **params: Any) -> None:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


def _run_emails(mailer: FakeSystemMailer) -> list[SystemEmail]:
    """What was mailed for the items this file enqueues (other emails, e.g. an approval's, may
    go in the same dispatch)."""
    return [e for k, e in mailer.sent.items() if k.startswith("report_schedule_run:")]


async def _email(ws: Workspace, uid: str) -> str:
    [(email,)] = await sql(ws, "SELECT email FROM users WHERE id = :u", u=uid)
    return str(email)


async def _schedule(
    client: httpx.AsyncClient, ws: Workspace, *, external: bool = False
) -> tuple[str, str]:
    """A schedule with one SALES member recipient (plus an outside address when `external`);
    returns (schedule id, the member's user id)."""
    sales = await ws.add_member(Role.SALES)
    uid = await user_id(ws, sales)
    recipients: list[dict[str, Any]] = [{"user_id": uid}]
    if external:
        recipients.append({"email": f"outside-{uuid.uuid4().hex[:6]}@example.test"})
    made = await make(client, ws.headers(), recipients)
    return made["id"], uid


async def _run(ws: Workspace, schedule_id: str) -> uuid.UUID:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        run = ReportScheduleRun(
            tenant_id=ws.tenant_id,
            schedule_id=uuid.UUID(schedule_id),
            ran_at=clock.now(),
            status="sent",
            recipient_count=1,
            trigger="manual",
        )
        s.add(run)
        await s.flush()
        return run.id


async def _enqueue(
    ws: Workspace,
    *,
    run_id: uuid.UUID,
    to: str,
    user: str | None,
    keys: list[str] | None = None,
    subject_type: str = REPORT_SCHEDULE_RUN_EMAIL_SUBJECT,
    subject_id: uuid.UUID | None = None,
) -> uuid.UUID:
    payload: dict[str, Any] = {
        "to": to,
        "subject": "Weekly order book",
        "body_text": "Your scheduled report is attached.",
        "summary": "Email Weekly order book to a member",
    }
    if user is not None:
        payload["user_id"] = user
    if keys is not None:
        payload["attachments"] = [
            {"storage_key": k, "file_name": "order-book-2026-12-03.xlsx", "mime_type": XLSX}
            for k in keys
        ]
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        item = await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id,
            kind=NOTIFICATION_EMAIL_KIND,
            payload=payload,
            idempotency_key=f"report_schedule_run:{run_id}:{user}:{uuid.uuid4().hex[:6]}",
            now=clock.now(),
            subject_type=subject_type,
            subject_id=subject_id or run_id,
        )
        return item.id


async def _put(storage: FakeStorage, ws: Workspace, key: str) -> None:
    await storage.put(ctx_for(ws), key, FILE, XLSX)


async def test_ac5_run_email_to_a_member_recipient_is_sent_with_its_file(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    schedule_id, uid = await _schedule(client, ws)
    email = await _email(ws, uid)
    run_id = await _run(ws, schedule_id)
    key = f"report-schedules/{run_id}.xlsx"
    await _put(storage, ws, key)
    item = await _enqueue(ws, run_id=run_id, to=email, user=uid, keys=[key])
    report, mailer = await _dispatch(ws, storage)
    assert report.outcomes[item] == "sent"
    [(status,)] = await rows(ws, "SELECT status FROM outbox WHERE id = :i", i=item)
    assert status == "sent"
    [sent] = _run_emails(mailer)
    assert sent.to == email
    assert [(a.file_name, a.mime_type, a.data) for a in sent.attachments] == [
        ("order-book-2026-12-03.xlsx", XLSX, FILE)
    ]
    # A paused schedule's run still goes ("Send now" works on paused schedules).
    await _exec(ws, "UPDATE report_schedules SET status = 'paused' WHERE id = :i", i=schedule_id)
    paused_run = await _run(ws, schedule_id)
    paused_key = f"report-schedules/{paused_run}.xlsx"
    await _put(storage, ws, paused_key)
    paused_item = await _enqueue(ws, run_id=paused_run, to=email, user=uid, keys=[paused_key])
    report, mailer = await _dispatch(ws, storage)
    assert report.outcomes[paused_item] == "sent"
    assert [e.attachments[0].data for e in _run_emails(mailer)] == [FILE]


async def test_ac6_not_a_member_recipient(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    schedule_id, uid = await _schedule(client, ws, external=True)
    email = await _email(ws, uid)
    run_id = await _run(ws, schedule_id)
    key = f"report-schedules/{run_id}.xlsx"
    await _put(storage, ws, key)
    # Another active member of the workspace who is not on the schedule.
    stranger = await user_id(ws, await ws.add_member(Role.SALES))
    [external] = [
        r
        for (recipients,) in await sql(
            ws, "SELECT recipients FROM report_schedules WHERE id = :i", i=schedule_id
        )
        for r in (recipients if isinstance(recipients, list) else json.loads(recipients))
        if r["external"]
    ]
    assert external["user_id"] is None
    cases = {
        "no_run": dict(run_id=uuid.uuid4(), to=email, user=uid, keys=[key]),
        "no_user_id": dict(run_id=run_id, to=email, user=None, keys=[key]),
        "malformed_user_id": dict(run_id=run_id, to=email, user="not-a-uuid", keys=[key]),
        "not_a_recipient": dict(
            run_id=run_id, to=await _email(ws, stranger), user=stranger, keys=[key]
        ),
        # The outside entry has no user id: naming the owner with the outside address fails.
        "external_entry": dict(
            run_id=run_id, to=external["email"], user=str(ws.owner_id), keys=[key]
        ),
    }
    items = {name: await _enqueue(ws, **kw) for name, kw in cases.items()}  # type: ignore[arg-type]
    report, mailer = await _dispatch(ws, storage)
    assert _run_emails(mailer) == []
    assert {report.outcomes[i] for i in items.values()} == {"failed"}
    for item in items.values():
        await _refused(ws, storage, item, "member_inactive")


async def test_ac6_member_changed(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    schedule_id, uid = await _schedule(client, ws)
    email = await _email(ws, uid)
    run_id = await _run(ws, schedule_id)
    key = f"report-schedules/{run_id}.xlsx"
    await _put(storage, ws, key)
    moved = await _enqueue(ws, run_id=run_id, to=f"old-{email}", user=uid, keys=[key])
    report, mailer = await _dispatch(ws, storage)
    assert (report.outcomes[moved], _run_emails(mailer)) == ("failed", [])
    await _refused(ws, storage, moved, "member_email_changed")
    # Removed from the workspace since: no email, whatever the payload says.
    removed = await _enqueue(ws, run_id=run_id, to=email, user=uid, keys=[key])
    await _exec(ws, "UPDATE memberships SET status = 'disabled' WHERE user_id = :u", u=uid)
    report, mailer = await _dispatch(ws, storage)
    assert (report.outcomes[removed], _run_emails(mailer)) == ("failed", [])
    await _refused(ws, storage, removed, "member_inactive")


async def test_ac6_archived_schedule(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    schedule_id, uid = await _schedule(client, ws)
    email = await _email(ws, uid)
    run_id = await _run(ws, schedule_id)
    key = f"report-schedules/{run_id}.xlsx"
    await _put(storage, ws, key)
    item = await _enqueue(ws, run_id=run_id, to=email, user=uid, keys=[key])
    await _exec(ws, "UPDATE report_schedules SET archived_at = now() WHERE id = :i", i=schedule_id)
    report, mailer = await _dispatch(ws, storage)
    assert (report.outcomes[item], _run_emails(mailer)) == ("failed", [])
    await _refused(ws, storage, item, "report_schedule_archived")


async def test_ac6_foreign_attachment_key(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    schedule_id, uid = await _schedule(client, ws)
    email = await _email(ws, uid)
    run_id, other_run = await _run(ws, schedule_id), await _run(ws, schedule_id)
    # The other run's file exists, and still may not ride on this run's email.
    other_key = f"report-schedules/{other_run}.xlsx"
    await _put(storage, ws, other_key)
    item = await _enqueue(ws, run_id=run_id, to=email, user=uid, keys=[other_key])
    report, mailer = await _dispatch(ws, storage)
    assert (report.outcomes[item], _run_emails(mailer)) == ("failed", [])
    await _refused(ws, storage, item, "attachment_not_allowed")


async def test_ac6_attachments_on_other_subjects(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    key = f"report-schedules/{uuid.uuid4()}.xlsx"
    await _put(storage, ws, key)
    owner_email = await _email(ws, str(ws.owner_id))
    digest = await _enqueue(
        ws,
        run_id=ws.owner_id,
        to=owner_email,
        user=None,
        keys=[key],
        subject_type=DIGEST_EMAIL_SUBJECT,
        subject_id=ws.owner_id,
    )
    # A real task-assignment notification email, with a file slipped into its payload.
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    r = await client.post(
        "/api/v1/tasks",
        json={
            "subject_type": "party",
            "subject_id": p["id"],
            "title": "Check the draft",
            "assignee_user_id": str(ops_id),
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    [(notification_item,)] = await rows(
        ws,
        "SELECT o.id FROM outbox o JOIN notifications n ON n.id = o.subject_id"
        " WHERE o.kind = :k AND n.recipient_id = :u AND n.kind = 'task_assigned'",
        k=NOTIFICATION_EMAIL_KIND,
        u=ops_id,
    )
    await _exec(
        ws,
        "UPDATE outbox SET payload = payload || jsonb_build_object('attachments',"
        " jsonb_build_array(jsonb_build_object('storage_key', CAST(:k AS text),"
        " 'file_name', 'a.xlsx', 'mime_type', 'text/csv'))) WHERE id = :i",
        k=key,
        i=notification_item,
    )
    report, mailer = await _dispatch(ws, storage)
    assert report.outcomes[digest] == "failed"
    assert report.outcomes[notification_item] == "failed"
    assert _run_emails(mailer) == []
    assert all(not e.attachments for e in mailer.sent.values())
    await _refused(ws, storage, digest, "attachment_not_allowed")
    await _refused(ws, storage, notification_item, "attachment_not_allowed")


async def test_ac7_another_workspaces_run_is_never_resolved(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, storage: FakeStorage
) -> None:
    schedule_id, uid = await _schedule(client, ws)
    email = await _email(ws, uid)
    run_id = await _run(ws, schedule_id)
    key = f"report-schedules/{run_id}.xlsx"
    await _put(storage, ws, key)
    counting = CountingStorage(storage)
    # Tenant B's outbox names tenant A's run, recipient, address and key.
    item = await _enqueue(other_ws, run_id=run_id, to=email, user=uid, keys=[key])
    report, mailer = await _dispatch(other_ws, counting)
    assert (report.outcomes[item], _run_emails(mailer)) == ("failed", [])
    assert counting.reads == []
    await _refused(other_ws, counting, item, "member_inactive")
    # Tenant A's own copy of the file is untouched, and A's outbox holds nothing of it.
    assert await storage.get(ctx_for(ws), key) == FILE
    assert await rows(ws, "SELECT id FROM outbox WHERE id = :i", i=item) == []
