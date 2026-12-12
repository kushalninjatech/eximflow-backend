"""Report schedules (RPT-15, ADR 0393): a report (optionally a saved view of it) or a dashboard,
emailed daily, weekly or monthly at a local time. This module keeps the definitions and works out
`next_run_at`; the runner sends.

Recipients are members (their address taken from the member record) or plain email addresses; an
address that isn't an active member's is outside the company (`external`). Hard rule 2: a schedule
with any outside recipient waits in `pending_approval` for a person's `approve_report_schedule`
decision (never automatic). That approval stands (owner decision on #264): approved once, every
later run to exactly that target, format, outside recipients, subject and message sends with no
new approval, as long as `approved_fingerprint` equals the schedule's current fingerprint. A
change to any of those asks again (the pending approval, if any, is cancelled); a change to the
name, cadence or `skip_if_empty` doesn't. Member-only schedules are active at once (EximFlow
telling its own members, like notification emails).

Order of answers on a write: the schedule in this workspace (404), who may change it (403),
archived or in the wrong status (409), then the version (412/428).
"""

from __future__ import annotations

import builtins
import hashlib
import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from app.core import clock, copy
from app.core.access_policy import AccessPolicy
from app.core.approval_constants import ActionType, ApprovalStatus, AutomationKey
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.provenance import ContentProvenance, Provenance
from app.core.record_constants import ExportFormat
from app.core.report_constants import ReportKey
from app.core.reports import CATALOGUE, Report, available, may_open
from app.core.reports import page_of as report_page
from app.core.tenancy import TenantContext
from app.models.report_schedule import ReportSchedule, ScheduleStatus
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.dashboard import DashboardDefinitionRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.report_schedule import MemberContact, ReportScheduleRepository
from app.repositories.view import SavedViewRepository
from app.schemas.approval import ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.report_schedules import (
    DashboardTarget,
    ReportScheduleCreate,
    ReportScheduleRead,
    ReportScheduleUpdate,
    ReportTarget,
    ScheduleCadenceIn,
    ScheduleRecipientIn,
    ScheduleRunRead,
)
from app.services.approval_service import InternalDecision
from app.services.payments_support import pack_for
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.report_schedule_cadence import (
    LAST_DAY,
    Cadence,
    CadenceError,
    ScheduleFrequency,
    next_run,
    parse_cadence,
    valid_timezone,
)
from app.services.report_schedule_runner import ReportScheduleRunner, arm_schedule, run_read
from app.services.report_service import pack_terms
from app.services.subject_access import ensure_not_archived

SUBJECT = "report_schedule"
ACTION = ActionType.APPROVE_REPORT_SCHEDULE
# Formats a dashboard is sent in (a dashboard has no single table to put in a CSV).
DASHBOARD_FORMATS = frozenset({ExportFormat.XLSX, ExportFormat.PDF})
# What a person approves for outside recipients (ADR 0393); the rest can change freely.
APPROVED_FIELDS = ("target", "format", "external_emails", "subject", "message")
# "Send now" (#281): at most 5 an hour per schedule.
SEND_NOW_PER_HOUR = 5
SEND_NOW_WINDOW = timedelta(hours=1)


class ScheduleApprovals(Protocol):
    """The parts of `ApprovalService` a schedule uses (hard rule 2: outside recipients go
    through Approvals)."""

    async def propose(self, data: ProposalCreate) -> ProposalOutcome: ...

    async def close_pending(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        action_type: ActionType,
        *,
        actor: CurrentUser | None,
        done: bool,
        reason: str,
    ) -> builtins.list[uuid.UUID]: ...


@dataclass(frozen=True)
class ScheduleRepositories:
    schedules: ReportScheduleRepository
    dashboards: DashboardDefinitionRepository
    saved_views: SavedViewRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository
    timers: TimerRepository | None = None


# ---------------------------------------------------------------- pure helpers


def _text(value: str | None) -> str | None:
    """Blank subject or message is no subject or message."""
    if value is None:
        return None
    return value if value.strip() else None


def external_emails(recipients: Sequence[Mapping[str, Any]]) -> builtins.list[str]:
    return sorted({str(r["email"]).lower() for r in recipients if r.get("external")})


def fingerprint(
    target: Mapping[str, Any],
    fmt: str,
    recipients: Sequence[Mapping[str, Any]],
    subject: str | None,
    message: str | None,
) -> str:
    """sha256 of what a person approves for outside recipients: the target, the format, the
    sorted outside addresses, the subject and the message (ADR 0393)."""
    data = {
        "target": dict(target),
        "format": fmt,
        "external_emails": external_emails(recipients),
        "subject": _text(subject),
        "message": _text(message),
    }
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def schedule_fingerprint(schedule: ReportSchedule) -> str:
    return fingerprint(
        schedule.target, schedule.format, schedule.recipients, schedule.subject, schedule.message
    )


def cadence_of(schedule: ReportSchedule) -> Cadence:
    return parse_cadence(schedule.cadence)


def describe_cadence(c: Cadence) -> str:
    time = c.time.strftime("%H:%M")
    if c.frequency is ScheduleFrequency.DAILY:
        return copy.REPORT_SCHEDULES["cadence_daily"].format(time=time, timezone=c.timezone)
    if c.frequency is ScheduleFrequency.WEEKLY:
        days = ", ".join(copy.REPORT_SCHEDULE_WEEKDAYS[d] for d in c.weekdays)
        return copy.REPORT_SCHEDULES["cadence_weekly"].format(
            days=days, time=time, timezone=c.timezone
        )
    if c.day_of_month == LAST_DAY:
        return copy.REPORT_SCHEDULES["cadence_month_end"].format(time=time, timezone=c.timezone)
    return copy.REPORT_SCHEDULES["cadence_monthly"].format(
        day=c.day_of_month, time=time, timezone=c.timezone
    )


def _fields(schedule: ReportSchedule) -> dict[str, Any]:
    """What a schedule's history shows (field-level, ADR 0075). The message is recorded as
    changed, never copied (it is a body)."""
    return {
        "name": schedule.name,
        "target": schedule.target,
        "cadence": schedule.cadence,
        "format": schedule.format,
        "recipients": schedule.recipients,
        "subject": schedule.subject,
        "skip_if_empty": schedule.skip_if_empty,
        "status": schedule.status,
        "approval_id": jsonable(schedule.approval_id),
        "next_run_at": jsonable(schedule.next_run_at),
    }


def _history(
    before: dict[str, Any], schedule: ReportSchedule, message_before: str | None
) -> dict[str, dict[str, Any]]:
    diff = changes_between(before, _fields(schedule), fields=set(before))
    if _text(message_before) != _text(schedule.message):
        diff["message"] = {"changed": True}
    return diff


def _target_read(target: Mapping[str, Any]) -> ReportTarget | DashboardTarget:
    if target.get("kind") == "dashboard":
        return DashboardTarget.model_validate(target)
    return ReportTarget.model_validate(target)


def read_of(schedule: ReportSchedule, rejection_reason: str | None = None) -> ReportScheduleRead:
    return ReportScheduleRead.model_validate(
        {
            "id": schedule.id,
            "name": schedule.name,
            "target": _target_read(schedule.target),
            "cadence": schedule.cadence,
            "format": schedule.format,
            "recipients": schedule.recipients,
            "subject": schedule.subject,
            "message": schedule.message,
            "skip_if_empty": schedule.skip_if_empty,
            "status": schedule.status,
            "approval_id": schedule.approval_id,
            "rejection_reason": schedule.rejection_reason or rejection_reason,
            "next_run_at": schedule.next_run_at,
            "last_run_at": schedule.last_run_at,
            "last_run_status": schedule.last_run_status,
            "created_by": schedule.created_by,
            "created_at": schedule.created_at,
            "updated_at": schedule.updated_at,
            "archived_at": schedule.archived_at,
            "version": schedule.version,
        }
    )


async def record(
    ctx: TenantContext,
    audit: AuditRepository,
    events: EventRepository,
    schedule: ReportSchedule,
    *,
    action: AuditAction,
    event: str,
    summary: str,
    changes: dict[str, Any] | None,
    payload: dict[str, Any] | None = None,
) -> None:
    await audit.record(
        ctx,
        action=action,
        subject_type=SUBJECT,
        subject_id=schedule.id,
        summary=copy.REPORT_SCHEDULES[summary].format(name=schedule.name),
        changes=changes,
    )
    await events.append(
        ctx,
        type=f"report_schedule.{event}",
        subject_type=SUBJECT,
        subject_id=schedule.id,
        payload={"name": schedule.name, "status": schedule.status, **(payload or {})},
    )


def _schedule_next(schedule: ReportSchedule) -> None:
    """`next_run_at` follows the status: only a live, active schedule has one."""
    if schedule.status == ScheduleStatus.ACTIVE.value and schedule.archived_at is None:
        schedule.next_run_at = next_run(cadence_of(schedule), clock.now())
    else:
        schedule.next_run_at = None


# ---------------------------------------------------------------- the service


class ReportScheduleService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ScheduleRepositories,
        approvals: ScheduleApprovals | None,
        *,
        permissions: frozenset[Permission],
        policy: AccessPolicy | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._approvals = approvals
        self._permissions = permissions
        self._policy = policy if policy is not None else AccessPolicy.build(permissions)

    @property
    def _user(self) -> uuid.UUID:
        if self._ctx.actor_id is None:  # pragma: no cover - requests always carry a user
            raise UnauthorizedError("Sign in to continue.")
        return self._ctx.actor_id

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        *,
        report_key: str | None = None,
        dashboard_id: uuid.UUID | None = None,
        status: ScheduleStatus | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[ReportScheduleRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._r.schedules.search(
            report_key=report_key,
            dashboard_id=dashboard_id,
            status=status.value if status else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, schedule_id: uuid.UUID) -> ReportScheduleRead:
        return (await self._reads([await self._find(schedule_id)]))[0]

    async def _reads(self, rows: Sequence[ReportSchedule]) -> builtins.list[ReportScheduleRead]:
        """The reason of a rejection is the approval's (a person gives it when rejecting): read
        for a page of schedules in one statement."""
        wanted = [
            s.approval_id
            for s in rows
            if s.status == ScheduleStatus.REJECTED.value
            and s.rejection_reason is None
            and s.approval_id is not None
        ]
        reasons = await self._r.schedules.rejection_reasons(wanted) if wanted else {}
        return [read_of(s, reasons.get(s.approval_id) if s.approval_id else None) for s in rows]

    # ---------------------------------------------------------------- writes

    async def create(self, data: ReportScheduleCreate) -> ReportScheduleRead:
        target, label = await self._target(data.target)
        self._check_format(target, data.format)
        cadence = await self._cadence(data.cadence)
        recipients = await self._recipients(data.recipients)
        schedule = await self._r.schedules.add(
            ReportSchedule(
                tenant_id=self._ctx.tenant_id,
                created_by=self._user,
                updated_by=self._user,
                name=data.name,
                target=target,
                cadence=cadence.as_json(),
                format=data.format.value,
                recipients=recipients,
                subject=_text(data.subject),
                message=_text(data.message),
                skip_if_empty=data.skip_if_empty,
                status=ScheduleStatus.ACTIVE.value,
            )
        )
        if external_emails(recipients):
            await self._ask(schedule, label, cadence)
        _schedule_next(schedule)
        await self._r.schedules.flush()
        if self._r.timers is not None:
            await arm_schedule(self._r.timers, schedule, cancel_others=True)
        await self._r.schedules.refresh(schedule)
        fields = _fields(schedule)
        await record(
            self._ctx,
            self._r.audit,
            self._r.events,
            schedule,
            action=AuditAction.CREATE,
            event="created",
            summary="audit_created",
            changes=changes_between({}, fields, fields=set(fields)),
            payload={"approval_id": jsonable(schedule.approval_id)},
        )
        return read_of(schedule)

    async def update(
        self, schedule_id: uuid.UUID, data: ReportScheduleUpdate, *, expected_version: int
    ) -> ReportScheduleRead:
        schedule = await self._writable(schedule_id)
        ensure_not_archived(schedule.archived_at)
        ensure_version(expected_version, schedule.version)
        sent = data.model_fields_set
        before, message_before = _fields(schedule), schedule.message
        before_fp = schedule_fingerprint(schedule)
        before_cadence = dict(schedule.cadence)
        label: str | None = None

        if "name" in sent and data.name is not None:
            schedule.name = data.name
        if "target" in sent and data.target is not None:
            schedule.target, label = await self._target(data.target)
        if "format" in sent and data.format is not None:
            schedule.format = data.format.value
        if {"target", "format"} & sent:
            self._check_format(schedule.target, ExportFormat(schedule.format))
        if "cadence" in sent and data.cadence is not None:
            schedule.cadence = (await self._cadence(data.cadence)).as_json()
        if "recipients" in sent and data.recipients is not None:
            schedule.recipients = await self._recipients(data.recipients)
        if "subject" in sent:
            schedule.subject = _text(data.subject)
        if "message" in sent:
            schedule.message = _text(data.message)
        if "skip_if_empty" in sent and data.skip_if_empty is not None:
            schedule.skip_if_empty = data.skip_if_empty

        await self._settle_approval(schedule, before_fp, before_cadence, label)
        _schedule_next(schedule)
        diff = _history(before, schedule, message_before)
        if diff:
            schedule.version += 1
            schedule.updated_by = self._user
            await self._r.schedules.flush()
            if self._r.timers is not None:
                await arm_schedule(self._r.timers, schedule, cancel_others=True)
            await self._r.schedules.refresh(schedule)
            await record(
                self._ctx,
                self._r.audit,
                self._r.events,
                schedule,
                action=AuditAction.UPDATE,
                event="updated",
                summary="audit_updated",
                changes=diff,
                payload={"fields": sorted(diff), "approval_id": jsonable(schedule.approval_id)},
            )
        return (await self._reads([schedule]))[0]

    async def pause(self, schedule_id: uuid.UUID, *, expected_version: int) -> ReportScheduleRead:
        schedule = await self._writable(schedule_id)
        ensure_not_archived(schedule.archived_at)
        if schedule.status != ScheduleStatus.ACTIVE.value:
            raise ConflictError(
                copy.REPORT_SCHEDULES["not_active"],
                details={"code": "schedule_not_active", "status": schedule.status},
            )
        ensure_version(expected_version, schedule.version)
        return await self._move(schedule, ScheduleStatus.PAUSED, "paused")

    async def resume(self, schedule_id: uuid.UUID, *, expected_version: int) -> ReportScheduleRead:
        schedule = await self._writable(schedule_id)
        ensure_not_archived(schedule.archived_at)
        if schedule.status == ScheduleStatus.REJECTED.value:
            raise ConflictError(
                copy.REPORT_SCHEDULES["schedule_rejected"], details={"code": "schedule_rejected"}
            )
        if schedule.status != ScheduleStatus.PAUSED.value:
            raise ConflictError(
                copy.REPORT_SCHEDULES["not_paused"],
                details={"code": "schedule_not_paused", "status": schedule.status},
            )
        ensure_version(expected_version, schedule.version)
        return await self._move(schedule, ScheduleStatus.ACTIVE, "resumed")

    async def archive(self, schedule_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive (ADR 0074): it stops running; its status and any pending approval stay, so a
        restore picks up where it was."""
        schedule = await self._writable(schedule_id)
        ensure_not_archived(schedule.archived_at)
        ensure_version(expected_version, schedule.version)
        await self._set_archived(schedule, archived=True)

    async def restore(self, schedule_id: uuid.UUID, *, expected_version: int) -> ReportScheduleRead:
        schedule = await self._writable(schedule_id)
        if schedule.archived_at is None:
            raise ConflictError(
                copy.REPORT_SCHEDULES["not_archived"], details={"code": "not_archived"}
            )
        ensure_version(expected_version, schedule.version)
        await self._set_archived(schedule, archived=False)
        return (await self._reads([schedule]))[0]

    async def _move(
        self, schedule: ReportSchedule, to: ScheduleStatus, event: str
    ) -> ReportScheduleRead:
        before = _fields(schedule)
        schedule.status = to.value
        _schedule_next(schedule)
        schedule.version += 1
        schedule.updated_by = self._user
        await self._r.schedules.flush()
        if self._r.timers is not None:
            await arm_schedule(self._r.timers, schedule, cancel_others=True)
        await self._r.schedules.refresh(schedule)
        await record(
            self._ctx,
            self._r.audit,
            self._r.events,
            schedule,
            action=AuditAction.UPDATE,
            event=event,
            summary=f"audit_{event}",
            changes=changes_between(before, _fields(schedule), fields=set(before)),
        )
        return read_of(schedule)

    async def _set_archived(self, schedule: ReportSchedule, *, archived: bool) -> None:
        before = _fields(schedule)
        archived_before = jsonable(schedule.archived_at)
        schedule.archived_at = clock.now() if archived else None
        _schedule_next(schedule)
        schedule.version += 1
        schedule.updated_by = self._user
        await self._r.schedules.flush()
        if self._r.timers is not None:
            await arm_schedule(self._r.timers, schedule, cancel_others=True)
        await self._r.schedules.refresh(schedule)
        changes = changes_between(before, _fields(schedule), fields=set(before))
        changes["archived_at"] = {"from": archived_before, "to": jsonable(schedule.archived_at)}
        await record(
            self._ctx,
            self._r.audit,
            self._r.events,
            schedule,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            event="archived" if archived else "restored",
            summary="audit_archived" if archived else "audit_restored",
            changes=changes,
        )

    # ---------------------------------------------------------------- approval (hard rule 2)

    async def _settle_approval(
        self,
        schedule: ReportSchedule,
        before_fp: str,
        before_cadence: dict[str, Any],
        label: str | None,
    ) -> None:
        """After an edit: ask again, keep, or drop the approval for outside recipients. A
        pending approval also follows a new cadence (its summary and payload name the cadence
        the person approves), though the cadence is not part of what stands once approved."""
        status = ScheduleStatus(schedule.status)
        current = schedule_fingerprint(schedule)
        if not external_emails(schedule.recipients):
            # Members only: nothing to approve. A pending approval is no longer needed.
            if status is ScheduleStatus.PENDING_APPROVAL:
                await self._cancel_pending(schedule, copy.REPORT_SCHEDULES["no_longer_needed"])
            if status in (ScheduleStatus.PENDING_APPROVAL, ScheduleStatus.REJECTED):
                schedule.status = ScheduleStatus.ACTIVE.value
                schedule.approval_id = None
                schedule.rejection_reason = None
            return
        if status in (ScheduleStatus.ACTIVE, ScheduleStatus.PAUSED):
            changed = current != schedule.approved_fingerprint
        elif status is ScheduleStatus.PENDING_APPROVAL:
            changed = current != before_fp or schedule.cadence != before_cadence
        else:  # rejected: what was asked for changed
            changed = current != before_fp
        if not changed:
            return
        if status is ScheduleStatus.PENDING_APPROVAL:
            await self._cancel_pending(schedule, copy.REPORT_SCHEDULES["superseded"])
        await self._ask(schedule, label or await self._label(schedule.target), cadence_of(schedule))

    async def _cancel_pending(self, schedule: ReportSchedule, reason: str) -> None:
        await self._proposer().close_pending(
            SUBJECT, schedule.id, ACTION, actor=None, done=False, reason=reason
        )

    def _proposer(self) -> ScheduleApprovals:
        if self._approvals is None:  # pragma: no cover - wired in deps
            raise RuntimeError("ReportScheduleService needs an ApprovalService for approvals")
        return self._approvals

    async def _ask(self, schedule: ReportSchedule, label: str, cadence: Cadence) -> None:
        """Propose `approve_report_schedule` (never automatic): the schedule waits for it."""
        emails = external_emails(schedule.recipients)
        when = describe_cadence(cadence)
        listed = ", ".join(emails)
        fp = schedule_fingerprint(schedule)
        outcome = await self._proposer().propose(
            ProposalCreate(
                automation=AutomationKey.PURSER,
                action_type=ACTION,
                summary=copy.REPORT_SCHEDULES["approval_summary"].format(
                    target=label, cadence=when, emails=listed
                )[:300],
                subject_type=SUBJECT,
                subject_id=schedule.id,
                payload={
                    "target": dict(schedule.target),
                    "format": schedule.format,
                    "external_emails": list(emails),
                    "cadence": dict(schedule.cadence),
                    "fingerprint": fp,
                },
                reasoning=Reasoning(
                    trigger=copy.REPORT_SCHEDULES["approval_trigger"].format(
                        name=schedule.name, target=label, cadence=when
                    )[:2000],
                    reasoning=copy.REPORT_SCHEDULES["approval_reasoning"].format(
                        emails=listed, format=schedule.format.upper()
                    )[:2000],
                    if_approved=copy.REPORT_SCHEDULES["approval_if_approved"],
                ),
                # A person set it up and chose the words.
                trigger_provenance=Provenance.PERSON,
                content_provenance=ContentProvenance.PERSON,
            )
        )
        if outcome.approval.status is not ApprovalStatus.PENDING:  # pragma: no cover
            # Never automatic (NEVER_AUTOMATIC, and the database CHECKs): defensive only.
            raise ConflictError(copy.REPORT_SCHEDULES["schedule_changed"])
        schedule.status = ScheduleStatus.PENDING_APPROVAL.value
        schedule.approval_id = outcome.approval.id
        schedule.rejection_reason = None

    # ---------------------------------------------------------------- validation

    async def _target(self, target: ReportTarget | DashboardTarget) -> tuple[dict[str, Any], str]:
        """The stored target and how it reads in an approval. The caller must be able to read
        it: a report their role opens, a dashboard they can see."""
        if isinstance(target, DashboardTarget):
            dashboard = await self._r.dashboards.get_visible(target.dashboard_id, self._user)
            if dashboard is None and await self._r.schedules.live_dashboard_exists(
                target.dashboard_id
            ):
                # Another member's personal dashboard.
                raise PermissionDeniedError(
                    copy.REPORT_SCHEDULES["target_not_readable"].format(
                        target=copy.REPORT_SCHEDULES["target_dashboard_other"]
                    ),
                    details={"code": "target_not_readable"},
                )
            if dashboard is None or dashboard.archived_at is not None:
                raise NotFoundError(
                    copy.REPORT_SCHEDULES["dashboard_not_found"],
                    details={"code": "dashboard_not_found"},
                )
            return (
                {"kind": "dashboard", "dashboard_id": str(dashboard.id)},
                copy.REPORT_SCHEDULES["target_dashboard"].format(dashboard=dashboard.name),
            )
        report = await self._report(target.report_key)
        label = copy.REPORT_SCHEDULES["target_report"].format(report=report.title)
        if not may_open(report, self._permissions):
            raise PermissionDeniedError(
                copy.REPORT_SCHEDULES["target_not_readable"].format(target=label),
                details={"code": "target_not_readable", "report_key": report.key.value},
            )
        if target.saved_view_id is not None:
            view = await self._r.saved_views.get_visible(target.saved_view_id, self._user)
            if view is None or view.page != report_page(report.key):
                raise UnprocessableError(
                    copy.REPORT_SCHEDULES["saved_view_mismatch"].format(report=report.title),
                    details={"code": "saved_view_mismatch"},
                )
        return (
            {
                "kind": "report",
                "report_key": report.key.value,
                "saved_view_id": str(target.saved_view_id) if target.saved_view_id else None,
            },
            label,
        )

    async def _report(self, key: str) -> Report:
        try:
            report = CATALOGUE[ReportKey(key)]
        except (KeyError, ValueError):
            report = None
        if report is None or not available(
            report, pack_terms(pack_for(await self._r.tenants.get(self._ctx.tenant_id)))
        ):
            raise UnprocessableError(
                copy.REPORT_SCHEDULES["unknown_report"].format(report=key),
                details={"code": "unknown_report", "report_key": key},
            )
        return report

    async def _label(self, target: Mapping[str, Any]) -> str:
        if target.get("kind") == "dashboard":
            dashboard = await self._r.dashboards.get_visible(
                uuid.UUID(str(target["dashboard_id"])), self._user
            )
            name = dashboard.name if dashboard else str(target["dashboard_id"])
            return copy.REPORT_SCHEDULES["target_dashboard"].format(dashboard=name)
        key = str(target.get("report_key"))
        try:
            title = CATALOGUE[ReportKey(key)].title
        except (KeyError, ValueError):
            title = key
        return copy.REPORT_SCHEDULES["target_report"].format(report=title)

    @staticmethod
    def _check_format(target: Mapping[str, Any], fmt: ExportFormat) -> None:
        if target.get("kind") == "dashboard" and fmt not in DASHBOARD_FORMATS:
            raise UnprocessableError(
                copy.REPORT_SCHEDULES["format_not_supported"],
                details={"code": "format_not_supported", "format": fmt.value},
            )

    async def _cadence(self, raw: ScheduleCadenceIn) -> Cadence:
        data: dict[str, object] = raw.model_dump()
        if not data.get("timezone"):
            data["timezone"] = await self._default_timezone()
        try:
            return parse_cadence(data)
        except CadenceError as exc:
            raise UnprocessableError(
                copy.REPORT_SCHEDULES["cadence_invalid"].format(problem=exc.message),
                details={"code": "cadence_invalid", "field": exc.field},
            ) from exc

    async def _default_timezone(self) -> str:
        """The creator's own time zone (their profile), else the workspace's, else UTC."""
        mine = await self._r.schedules.user_timezone(self._user)
        if mine and valid_timezone(mine):
            return mine
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        if tenant is not None and valid_timezone(tenant.timezone):
            return tenant.timezone
        return "UTC"

    async def _recipients(
        self, recipients: Sequence[ScheduleRecipientIn]
    ) -> builtins.list[dict[str, Any]]:
        """Members by id (address from their member record, never from the request), or email
        addresses: an active member's address counts as that member, any other is outside the
        company. The same address twice is listed once."""
        for r in recipients:
            if r.user_id is None and r.email is None:
                raise UnprocessableError(
                    copy.REPORT_SCHEDULES["recipient_needs_address"],
                    details={"code": "recipient_needs_address"},
                )
        ids = [r.user_id for r in recipients if r.user_id is not None]
        by_id = await self._r.schedules.active_members_by_ids(ids)
        missing = [str(i) for i in ids if i not in by_id]
        if missing:
            raise UnprocessableError(
                copy.REPORT_SCHEDULES["recipient_not_member"],
                details={"code": "recipient_not_member", "user_ids": missing},
            )
        emails = [r.email for r in recipients if r.user_id is None and r.email is not None]
        by_email = await self._r.schedules.active_members_by_emails(emails)
        out: builtins.list[dict[str, Any]] = []
        seen: set[str] = set()
        for r in recipients:
            member: MemberContact | None = (
                by_id[r.user_id] if r.user_id is not None else by_email.get(str(r.email).lower())
            )
            email = member.email.lower() if member is not None else str(r.email).lower()
            if email in seen:
                continue
            seen.add(email)
            out.append(
                {
                    "user_id": str(member.user_id) if member is not None else None,
                    "email": email,
                    "name": member.name if member is not None else None,
                    "external": member is None,
                }
            )
        return out

    # ---------------------------------------------------------------- access

    async def _find(self, schedule_id: uuid.UUID, *, lock: bool = False) -> ReportSchedule:
        schedule = await self._r.schedules.get(schedule_id, lock=lock)
        if schedule is None:
            raise NotFoundError(
                copy.REPORT_SCHEDULES["not_found"],
                context={"report_schedule_id": str(schedule_id)},
            )
        return schedule

    async def _writable(self, schedule_id: uuid.UUID) -> ReportSchedule:
        """Locked, and the caller's to change: its creator, or a workspace admin."""
        schedule = await self._find(schedule_id, lock=True)
        if schedule.created_by != self._user and Permission.SETTINGS_MANAGE not in (
            self._permissions
        ):
            raise PermissionDeniedError(
                copy.REPORT_SCHEDULES["change_not_allowed"],
                details={"code": "schedule_change_not_allowed"},
            )
        return schedule

    # --- #281 schedule runs
    async def send_now(
        self, schedule_id: uuid.UUID, runner: ReportScheduleRunner
    ) -> ScheduleRunRead:
        """A person's "Send now": run it in this request (`manual`), never moving
        `next_run_at`. Order: 404, 403, 409 `schedule_not_sendable`, 429 `send_now_limited` (5
        an hour, counted from the run log under the schedule's lock)."""
        from app.core.copy.report_schedule_runs import REPORT_SCHEDULE_RUNS
        from app.core.exceptions import TooManyRequestsError

        schedule = await self._writable(schedule_id)
        if schedule.archived_at is not None or schedule.status in (
            ScheduleStatus.PENDING_APPROVAL.value,
            ScheduleStatus.REJECTED.value,
        ):
            raise ConflictError(
                REPORT_SCHEDULE_RUNS["not_sendable"],
                details={"code": "schedule_not_sendable", "status": schedule.status},
            )
        now = clock.now()
        recent = await self._r.schedules.manual_runs_since(schedule.id, now - SEND_NOW_WINDOW)
        if len(recent) >= SEND_NOW_PER_HOUR:
            oldest = recent[-SEND_NOW_PER_HOUR]
            wait = math.ceil((oldest + SEND_NOW_WINDOW - now).total_seconds())
            raise TooManyRequestsError(
                REPORT_SCHEDULE_RUNS["send_now_limited"].format(minutes=max(1, -(-wait // 60))),
                retry_after_s=wait,
                details={"code": "send_now_limited"},
            )
        return await runner.run_manual(schedule)

    async def runs(
        self, schedule_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> Page[ScheduleRunRead]:
        """The run log, newest first."""
        schedule = await self._find(schedule_id)
        rows, next_cursor = await self._r.schedules.list_runs(
            schedule.id, cursor=cursor, limit=limit
        )
        return Page(items=[run_read(r) for r in rows], next_cursor=next_cursor)

    # --- end #281


# ---------------------------------------------------------------- the approval's applier


class ReportScheduleApprovalApplier:
    """`ApprovalApplier` for `approve_report_schedule`, in the approval's transaction.

    Approved: the schedule becomes `active` with its `next_run_at`, and `approved_fingerprint`
    records what was approved. Refused (409 `schedule_changed`, the approval stays pending) when
    the schedule no longer waits for this approval or its target, format, outside recipients,
    subject or message changed since it was asked for. Rejected: the schedule waiting for this
    approval becomes `rejected`; the person's reason is the approval's."""

    def __init__(
        self,
        ctx: TenantContext,
        schedules: ReportScheduleRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        timers: TimerRepository | None = None,
    ) -> None:
        self._ctx = ctx
        self._schedules = schedules
        self._audit = audit
        self._events = events
        self._timers = timers

    async def apply(self, decision: InternalDecision, actor: CurrentUser) -> None:
        schedule = (
            await self._schedules.get(decision.subject_id, lock=True)
            if decision.subject_id is not None and decision.subject_type == SUBJECT
            else None
        )
        waiting = (
            schedule is not None
            and schedule.status == ScheduleStatus.PENDING_APPROVAL.value
            and schedule.approval_id == decision.approval_id
        )
        if not decision.approved:
            if waiting:
                assert schedule is not None
                await self._decide(schedule, ScheduleStatus.REJECTED, actor)
            return
        if (
            not waiting
            or schedule is None
            or decision.payload.get("fingerprint") != schedule_fingerprint(schedule)
        ):
            raise ConflictError(
                copy.REPORT_SCHEDULES["schedule_changed"], details={"code": "schedule_changed"}
            )
        schedule.approved_fingerprint = schedule_fingerprint(schedule)
        await self._decide(schedule, ScheduleStatus.ACTIVE, actor)

    async def _decide(
        self, schedule: ReportSchedule, to: ScheduleStatus, actor: CurrentUser
    ) -> None:
        before = _fields(schedule)
        schedule.status = to.value
        schedule.rejection_reason = None
        _schedule_next(schedule)
        schedule.version += 1
        schedule.updated_by = actor.user_id
        await self._schedules.flush()
        if self._timers is not None:
            await arm_schedule(self._timers, schedule, cancel_others=True)
        approved = to is ScheduleStatus.ACTIVE
        await record(
            self._ctx,
            self._audit,
            self._events,
            schedule,
            action=AuditAction.APPROVE if approved else AuditAction.REJECT,
            event="approved" if approved else "rejected",
            summary="audit_approved" if approved else "audit_rejected",
            changes=changes_between(before, _fields(schedule), fields=set(before)),
            payload={"approval_id": jsonable(schedule.approval_id)},
        )
