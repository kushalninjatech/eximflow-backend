"""Send-time check for notification emails (ADR 0076, amendment 1).

A `notification.email` outbox item carries no approval: it is EximFlow telling a member of the
workspace about their own work. Its address was taken from membership data when it was queued;
before it is sent, the dispatcher asks this module again, inside the tenant's RLS transaction:

- who is it for: the notification's `recipient_id`, or the member of a daily digest;
- is that person still an active member (membership active, user active);
- is the payload's `to` still exactly their current email;
- for a notification about a record, may their role still read that kind of record.

Any "no" refuses the item for good (failed, not retried; audit + `outbox.failed` event). Nothing
here trusts the payload to name the recipient: the payload's address is only compared.

Amendment 2 (#890): a third kind, one report schedule run sent to one member recipient
(`subject_type="report_schedule_run"`, `subject_id` = the run, payload `user_id`). In order, the
first failure wins: the run's schedule exists (else `member_inactive`); the payload's `user_id` is
a non-external recipient of it (else `member_inactive`); the schedule is not archived (else
`report_schedule_archived`; a paused one still sends); the person is an active member
(`member_inactive`) whose email is still the payload's `to` (`member_email_changed`); every
attachment key is under `report-schedules/{run_id}` (else `attachment_not_allowed`). No
record-type read check: the file was rendered with the creator's access by design (ADR 0393).
Notification and digest emails never carry attachments (`attachment_not_allowed`).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from app.core.record_constants import (
    DIGEST_EMAIL_SUBJECT,
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
    REPORT_SCHEDULE_RUN_EMAIL_SUBJECT,
)
from app.core.subjects import SubjectType, spec_for
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.repositories.notification import NotificationRepository
from app.repositories.records import Member, MemberDirectory
from app.repositories.report_schedule import ReportScheduleRepository

MEMBER_INACTIVE = "member_inactive"
MEMBER_EMAIL_CHANGED = "member_email_changed"
MEMBER_NO_ACCESS = "member_no_access"
REPORT_SCHEDULE_ARCHIVED = "report_schedule_archived"
ATTACHMENT_NOT_ALLOWED = "attachment_not_allowed"


def is_member_email(item: OutboxItem) -> bool:
    return item.kind == NOTIFICATION_EMAIL_KIND


async def recipient_problem(repos: ApprovalRepositories, item: OutboxItem) -> str | None:
    """None when the email may go now; otherwise the outbox error code that refuses it."""
    if item.subject_type == REPORT_SCHEDULE_RUN_EMAIL_SUBJECT:
        return await _report_run_problem(repos, item)
    recipient, record_type = await _recipient(repos, item)
    if recipient is None:
        return MEMBER_INACTIVE
    member = (await MemberDirectory(repos.session).by_ids([recipient])).get(recipient)
    if member is None:
        return MEMBER_INACTIVE
    to = item.payload.get("to") if isinstance(item.payload, Mapping) else None
    if not isinstance(to, str) or to != member.email:
        return MEMBER_EMAIL_CHANGED
    if record_type is not None and not _may_read(member, record_type):
        return MEMBER_NO_ACCESS
    if _payload(item).get("attachments") not in (None, []):
        return ATTACHMENT_NOT_ALLOWED
    return None


def _payload(item: OutboxItem) -> Mapping[str, object]:
    return item.payload if isinstance(item.payload, Mapping) else {}


async def _report_run_problem(repos: ApprovalRepositories, item: OutboxItem) -> str | None:
    """The re-check for one report schedule run emailed to one member recipient (amendment 2)."""
    if item.subject_id is None:
        return MEMBER_INACTIVE
    run_id = item.subject_id
    schedule = await ReportScheduleRepository(repos.session).schedule_for_run(run_id)
    if schedule is None:
        return MEMBER_INACTIVE
    payload = _payload(item)
    try:
        user_id = uuid.UUID(str(payload["user_id"])) if "user_id" in payload else None
    except ValueError:
        user_id = None
    if user_id is None or not any(
        r.get("external") is False and r.get("user_id") == str(user_id)
        for r in schedule.recipients
        if isinstance(r, Mapping)
    ):
        return MEMBER_INACTIVE
    if schedule.archived_at is not None:
        return REPORT_SCHEDULE_ARCHIVED
    member = (await MemberDirectory(repos.session).by_ids([user_id])).get(user_id)
    if member is None:
        return MEMBER_INACTIVE
    to = payload.get("to")
    if not isinstance(to, str) or to != member.email:
        return MEMBER_EMAIL_CHANGED
    if not _keys_under(payload.get("attachments"), f"report-schedules/{run_id}"):
        return ATTACHMENT_NOT_ALLOWED
    return None


def _keys_under(attachments: object, prefix: str) -> bool:
    """No attachments, or a list whose every entry's `storage_key` starts with `prefix`."""
    if attachments is None:
        return True
    if not isinstance(attachments, list):
        return False
    return all(
        isinstance(a, Mapping)
        and isinstance(a.get("storage_key"), str)
        and str(a["storage_key"]).startswith(prefix)
        for a in attachments
    )


async def _recipient(
    repos: ApprovalRepositories, item: OutboxItem
) -> tuple[uuid.UUID | None, str | None]:
    """(the member it is for, the kind of record it is about) from our own rows."""
    if item.subject_id is None:
        return None, None
    if item.subject_type == DIGEST_EMAIL_SUBJECT:
        return item.subject_id, None
    if item.subject_type == NOTIFICATION_EMAIL_SUBJECT:
        row = await NotificationRepository(repos.session).get(item.subject_id)
        if row is None:
            return None, None
        return row.recipient_id, row.subject_type
    return None, None


def _may_read(member: Member, record_type: str) -> bool:
    try:
        spec = spec_for(SubjectType(record_type))
    except ValueError:
        return True  # approvals and exports: not a record kind (decided when produced)
    return spec.inherits_access or spec.read in member.permissions


# --- #98 web push (ADR 0432)
MEMBER_DEVICE_MOVED = "push_device_moved"


async def push_recipient_problem(
    notifications: NotificationRepository,
    members: MemberDirectory,
    *,
    user_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> str | None:
    """None when a push about this notification may go to a device registered by `user_id` now;
    otherwise the reason. The device must still belong to the notification's recipient (a browser
    another member signed in on is theirs now), who must still be an active member allowed to
    read the record it is about."""
    row = await notifications.get(notification_id)
    if row is None:
        return MEMBER_INACTIVE
    if row.recipient_id != user_id:
        return MEMBER_DEVICE_MOVED
    member = (await members.by_ids([user_id])).get(user_id)
    if member is None:
        return MEMBER_INACTIVE
    if row.subject_type is not None and not _may_read(member, row.subject_type):
        return MEMBER_NO_ACCESS
    return None


# --- end #98
