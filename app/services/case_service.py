"""Cases (BM-168): complaints and requests from a buyer or supplier tracked to resolution.

A case is a record, not an action: nothing is sent to the party from here (replies go through the
message composer on the linked conversation, approval rules apply). Reads need `trade:read`, writes
`trade:write`. Statuses move along `CASE_TRANSITIONS`; resolving needs a note; reopening clears
`resolved_at` and `closed_at`. `due_at` is the response target of the case's priority (workspace
settings, `case_settings`) counted from creation, from a priority change or from a reopening, and
an overdue timer (`case_timers`) alerts the owner once when it passes while the case is unresolved.

Every write records an audit entry and a domain event in the same transaction.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.constants import (
    CASE_ACTIVE_STATUSES,
    CASE_LINK_TYPES,
    CASE_SERIES,
    CASE_SUBJECT,
    CASE_TRANSITIONS,
    DEFAULT_CASE_RESPONSE_HOURS,
    ActorType,
    AuditAction,
    CaseCategory,
    CasePriority,
    CaseSource,
    CaseStatus,
)
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.case import Case, CaseLink, CaseSettings
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.case import CaseRepository, CaseSettingsRepository
from app.repositories.reliability import TimerRepository
from app.schemas.case import (
    CaseCreate,
    CaseFromThread,
    CaseLinkCreate,
    CaseLinkRead,
    CaseRead,
    CaseSettingsRead,
    CaseSettingsUpdate,
    CaseTransition,
    CaseUpdate,
)
from app.schemas.pagination import Page
from app.services.calendars.business_days import CountryCalendar, calendar_for
from app.services.case_timers import is_overdue, sync_overdue_timer
from app.services.numbering_service import NumberingService
from app.services.record_support import ensure_can_see_archived

SUBJECT = CASE_SUBJECT
THREAD_LINK = "message_thread"
_AUDITED = (
    "party_id",
    "category",
    "priority",
    "subject",
    "description",
    "owner_id",
    "status",
    "resolution_note",
    "due_at",
    "resolved_at",
    "closed_at",
)


# ================================================================ pure rules


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def compute_due_at(
    start: datetime,
    hours: int,
    *,
    tz: str = "UTC",
    working_days: Collection[int] | None = None,
    calendar: CountryCalendar | None = None,
) -> datetime:
    """`start` plus `hours` of response time, in UTC.

    Time that falls on a non-working local day (in the workspace's time zone `tz`) doesn't count.
    `calendar` is the workspace country's business-day calendar (pack weekend and public
    holidays, ADR 0280); without it, `working_days` are weekday numbers (Monday is 0). With
    neither, every day counts and this is `start + hours`.
    """
    if calendar is None and not working_days:
        return start.astimezone(UTC) + timedelta(hours=hours)
    zone = _zone(tz)
    days = set(working_days or ())

    def working(day: date) -> bool:
        return calendar.is_business_day(day) if calendar is not None else day.weekday() in days

    remaining = timedelta(hours=hours)
    local = start.astimezone(zone)
    while True:
        next_midnight = datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=zone)
        if not working(local.date()):
            local = next_midnight
            continue
        available = next_midnight.astimezone(UTC) - local.astimezone(UTC)
        if remaining <= available:
            return local.astimezone(UTC) + remaining
        remaining -= available
        local = next_midnight


def transition_allowed(status: str, to: str) -> bool:
    return CaseStatus(to) in CASE_TRANSITIONS[CaseStatus(status)]


def hours_for(priority: str, stored: dict[str, Any]) -> int:
    value = stored.get(priority)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return DEFAULT_CASE_RESPONSE_HOURS[priority]


def _unprocessable(code: str, **params: object) -> UnprocessableError:
    return UnprocessableError(copy.CASES[code].format(**params), details={"code": code})


def _conflict(code: str, **params: object) -> ConflictError:
    return ConflictError(copy.CASES[code].format(**params), details={"code": code})


def _not_found(code: str) -> NotFoundError:
    return NotFoundError(copy.CASES[code], details={"code": code})


def _snapshot(c: Case) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(c, name)
        out[name] = value if value is None or isinstance(value, str) else str(value)
    return out


@dataclass(frozen=True)
class CaseRepositories:
    cases: CaseRepository
    settings: CaseSettingsRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository


class CaseService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: CaseRepositories,
        numbering: NumberingService,
        *,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._permissions = permissions

    # ================================================================ checks

    async def _check_owner(self, owner_id: uuid.UUID | None) -> None:
        """An active member who can act on the case (`trade:write`): they get the deadline alert."""
        if owner_id is None:
            return
        can_write = await self._r.cases.member_can_write(owner_id)
        if can_write is None:
            raise _not_found("owner_not_found")
        if not can_write:
            raise _unprocessable("owner_cannot_write")

    async def _default_owner(self, owner_id: uuid.UUID | None) -> uuid.UUID | None:
        if owner_id is None and self._ctx.actor_type is ActorType.HUMAN:
            return self._ctx.actor_id
        await self._check_owner(owner_id)
        return owner_id

    async def _hours(self, priority: str) -> int:
        row = await self._r.settings.current()
        return hours_for(priority, row.response_hours if row else {})

    async def _due(self, priority: str, start: datetime) -> datetime:
        tz, country = await self._r.cases.locale(self._ctx.tenant_id)
        calendar = calendar_for(country, start.astimezone(_zone(tz)).date())
        return compute_due_at(start, await self._hours(priority), tz=tz, calendar=calendar)

    async def _check_link(self, subject_type: str, subject_id: uuid.UUID) -> None:
        if subject_type not in CASE_LINK_TYPES or not await self._r.cases.subject_exists(
            subject_type, subject_id
        ):
            raise _unprocessable("link_subject_not_found", kind=subject_type.replace("_", " "))

    async def _writable(self, case_id: uuid.UUID) -> Case:
        """Order of answers (ADR 0074): 404, archived, closed (409), then the version."""
        case = await self._r.cases.get_one(case_id, lock=True)
        if case is None:
            raise _not_found("not_found")
        if case.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        return case

    @staticmethod
    def _not_closed(case: Case) -> None:
        if case.status == CaseStatus.CLOSED:
            raise _conflict("case_closed")

    # ================================================================ writes

    async def create(self, data: CaseCreate) -> CaseRead:
        if await self._r.cases.party(data.party_id) is None:
            raise _not_found("party_not_found")
        for link in data.links:
            await self._check_link(link.subject_type, link.subject_id)
        owner_id = await self._default_owner(data.owner_id)
        case = await self._new(
            party_id=data.party_id,
            category=data.category,
            priority=data.priority,
            subject=data.subject,
            description=data.description,
            owner_id=owner_id,
            source=CaseSource.MANUAL,
            thread_id=None,
        )
        for link in data.links:
            await self._attach(case, link)
        return await self._fresh(case)

    async def create_from_thread(self, thread_id: uuid.UUID, data: CaseFromThread) -> CaseRead:
        """Open a case from an inbox conversation: the conversation stays linked and its party
        becomes the case's party. The thread row is locked so two requests can't both win."""
        thread = await self._r.cases.thread(thread_id, lock=True)
        if thread is None:
            raise NotFoundError(
                copy.INBOX["thread_not_found"], context={"thread_id": str(thread_id)}
            )
        if await self._r.cases.for_thread(thread_id) is not None:
            raise _conflict("thread_already_has_case")
        if thread.party_id is None:
            raise _conflict("no_party")
        subject = data.subject or (thread.subject or "").strip()[:200] or copy.CASES["no_subject"]
        owner_id = await self._default_owner(None)
        case = await self._new(
            party_id=thread.party_id,
            category=data.category,
            priority=data.priority,
            subject=subject,
            description=None,
            owner_id=owner_id,
            source=CaseSource.INBOX,
            thread_id=thread.id,
        )
        await self._attach(case, CaseLinkCreate(subject_type=THREAD_LINK, subject_id=thread.id))
        if thread.order_id is not None:
            await self._attach(
                case, CaseLinkCreate(subject_type="sales_order", subject_id=thread.order_id)
            )
        if thread.shipment_id is not None:
            await self._attach(
                case, CaseLinkCreate(subject_type="shipment", subject_id=thread.shipment_id)
            )
        return await self._fresh(case)

    async def _new(
        self,
        *,
        party_id: uuid.UUID,
        category: CaseCategory,
        priority: CasePriority,
        subject: str,
        description: str | None,
        owner_id: uuid.UUID | None,
        source: CaseSource,
        thread_id: uuid.UUID | None,
    ) -> Case:
        now = clock.now()
        case = Case(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            ref=await self._numbering.next(CASE_SERIES),
            party_id=party_id,
            category=category.value,
            priority=priority.value,
            subject=subject,
            description=description,
            owner_id=owner_id,
            source=source.value,
            message_thread_id=thread_id,
            status=CaseStatus.OPEN.value,
            due_at=await self._due(priority.value, now),
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        case = await self._r.cases.add(case)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=case.id,
            summary=copy.CASES["created"].format(ref=case.ref, subject=case.subject)[:500],
            changes=changes_between({}, _snapshot(case)),
        )
        await self._event(case, "case.created", category=case.category, priority=case.priority)
        await sync_overdue_timer(self._r.timers, case)
        return case

    async def _attach(self, case: Case, link: CaseLinkCreate) -> CaseLink | None:
        if await self._r.cases.find_link(case.id, link.subject_type, link.subject_id):
            return None
        return await self._r.cases.add_link(
            CaseLink(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                case_id=case.id,
                subject_type=link.subject_type,
                subject_id=link.subject_id,
            )
        )

    async def update(
        self, case_id: uuid.UUID, data: CaseUpdate, *, expected_version: int
    ) -> CaseRead:
        case = await self._writable(case_id)
        self._not_closed(case)
        ensure_version(expected_version, case.version)
        sent = data.model_fields_set
        before = _snapshot(case)
        if "category" in sent and data.category is not None:
            case.category = data.category.value
        if "subject" in sent and data.subject is not None:
            case.subject = data.subject
        if "description" in sent:
            case.description = data.description
        if "owner_id" in sent:
            await self._check_owner(data.owner_id)
            case.owner_id = data.owner_id
        if "priority" in sent and data.priority is not None and data.priority != case.priority:
            case.priority = data.priority.value
            if case.status in CASE_ACTIVE_STATUSES:
                case.due_at = await self._due(case.priority, clock.now())
        changes = changes_between(before, _snapshot(case))
        if not changes:
            return await self._fresh(case)
        case.version += 1
        case.updated_by = self._ctx.actor_id
        await self._r.cases.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=case.id,
            summary=copy.CASES["updated"].format(ref=case.ref),
            changes=changes,
        )
        await self._event(case, "case.updated", fields=sorted(changes))
        await sync_overdue_timer(self._r.timers, case)
        return await self._fresh(case)

    async def transition(
        self, case_id: uuid.UUID, data: CaseTransition, *, expected_version: int
    ) -> CaseRead:
        case = await self._writable(case_id)
        if not transition_allowed(case.status, data.to):
            raise ConflictError(
                copy.CASES["transition_not_allowed"].format(
                    status=copy.CASE_STATUS_LABELS[case.status].lower(),
                    to=copy.CASE_STATUS_LABELS[data.to.value].lower(),
                ),
                details={
                    "code": "transition_not_allowed",
                    "from": case.status,
                    "to": data.to.value,
                },
            )
        note = (data.resolution_note or "").strip() or None
        if data.to is CaseStatus.RESOLVED and note is None:
            raise _unprocessable("resolution_note_required")
        ensure_version(expected_version, case.version)
        before = _snapshot(case)
        previous = case.status
        now = clock.now()
        case.status = data.to.value
        if data.to is CaseStatus.RESOLVED:
            case.resolution_note = note
            case.resolved_at = now
        elif data.to is CaseStatus.CLOSED:
            case.closed_at = now
        elif data.to is CaseStatus.REOPENED:
            case.resolved_at = None
            case.closed_at = None
            case.due_at = await self._due(case.priority, now)
        case.version += 1
        case.updated_by = self._ctx.actor_id
        await self._r.cases.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=case.id,
            summary=copy.CASES["status_changed"].format(
                ref=case.ref,
                status=copy.CASE_STATUS_LABELS[previous].lower(),
                to=copy.CASE_STATUS_LABELS[case.status].lower(),
            ),
            changes=changes_between(before, _snapshot(case)),
        )
        await self._event(case, "case.status_changed", **{"from": previous, "to": case.status})
        await sync_overdue_timer(self._r.timers, case)
        return await self._fresh(case)

    async def add_link(self, case_id: uuid.UUID, data: CaseLinkCreate) -> CaseRead:
        case = await self._writable(case_id)
        self._not_closed(case)
        await self._check_link(data.subject_type, data.subject_id)
        if await self._attach(case, data) is None:
            return await self._fresh(case)
        case.version += 1
        case.updated_by = self._ctx.actor_id
        await self._r.cases.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=case.id,
            summary=copy.CASES["link_added"].format(ref=case.ref, kind=data.subject_type),
            changes={"link_added": {"from": None, "to": f"{data.subject_type}:{data.subject_id}"}},
        )
        await self._event(case, "case.link_added", subject_type=data.subject_type)
        return await self._fresh(case)

    async def remove_link(self, case_id: uuid.UUID, link_id: uuid.UUID) -> CaseRead:
        case = await self._writable(case_id)
        self._not_closed(case)
        link = await self._r.cases.get_link(case.id, link_id)
        if link is None:
            raise _not_found("link_not_found")
        if link.subject_type == THREAD_LINK and link.subject_id == case.message_thread_id:
            raise _conflict("thread_link_fixed")
        await self._r.cases.remove_link(link)
        case.version += 1
        case.updated_by = self._ctx.actor_id
        await self._r.cases.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=case.id,
            summary=copy.CASES["link_removed"].format(ref=case.ref, kind=link.subject_type),
            changes={
                "link_removed": {"from": f"{link.subject_type}:{link.subject_id}", "to": None}
            },
        )
        await self._event(case, "case.link_removed", subject_type=link.subject_type)
        return await self._fresh(case)

    async def _event(self, case: Case, type_: str, **extra: Any) -> None:
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=case.id,
            payload={
                "label": copy.CASE_EVENTS[type_],
                "ref": case.ref,
                "status": case.status,
                **extra,
            },
        )

    # ================================================================ reads

    async def get(self, case_id: uuid.UUID) -> CaseRead:
        case = await self._r.cases.get_one(case_id)
        if case is None:
            raise _not_found("not_found")
        return (await self._reads([case]))[0]

    async def list(
        self,
        *,
        statuses: Sequence[CaseStatus] | None = None,
        party_id: uuid.UUID | None = None,
        owner_id: uuid.UUID | None = None,
        priority: CasePriority | None = None,
        category: CaseCategory | None = None,
        overdue: bool | None = None,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[CaseRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        stmt = self._r.cases.filtered(
            statuses=statuses,
            party_id=party_id,
            owner_id=owner_id,
            priority=priority,
            category=category,
            overdue=overdue,
            q=q,
            now=clock.now(),
            include_archived=include_archived,
        )
        rows, next_cursor = await self._r.cases.search(stmt, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _fresh(self, case: Case) -> CaseRead:
        await self._r.cases.flush()
        await self._r.cases.refresh(case)
        return (await self._reads([case]))[0]

    async def _reads(self, rows: Sequence[Case]) -> builtins.list[CaseRead]:
        if not rows:
            return []
        links = await self._r.cases.links([c.id for c in rows])
        refs = await self._r.cases.refs(links)
        parties = await self._r.cases.party_names([c.party_id for c in rows])
        users = await self._r.cases.user_names([c.owner_id for c in rows if c.owner_id])
        now = clock.now()
        out: list[CaseRead] = []
        for c in rows:
            out.append(
                CaseRead(
                    id=c.id,
                    ref=c.ref,
                    party_id=c.party_id,
                    party_name=parties.get(c.party_id),
                    category=CaseCategory(c.category),
                    priority=CasePriority(c.priority),
                    subject=c.subject,
                    description=c.description,
                    owner_id=c.owner_id,
                    owner_name=users.get(c.owner_id) if c.owner_id else None,
                    source=CaseSource(c.source),
                    message_thread_id=c.message_thread_id,
                    status=CaseStatus(c.status),
                    resolution_note=c.resolution_note,
                    due_at=c.due_at,
                    resolved_at=c.resolved_at,
                    closed_at=c.closed_at,
                    overdue=is_overdue(c.status, c.due_at, now),
                    links=[
                        CaseLinkRead(
                            id=link.id,
                            subject_type=link.subject_type,
                            subject_id=link.subject_id,
                            ref=refs.get((link.subject_type, link.subject_id)),
                        )
                        for link in links
                        if link.case_id == c.id
                    ],
                    version=c.version,
                    archived_at=c.archived_at,
                    created_at=c.created_at,
                    updated_at=c.updated_at,
                )
            )
        return out


class CaseSettingsService:
    """The workspace's response targets per priority (`GET/PUT /settings/cases`)."""

    def __init__(
        self,
        ctx: TenantContext,
        settings: CaseSettingsRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._settings = settings
        self._audit = audit
        self._events = events

    @staticmethod
    def _read(row: CaseSettings) -> CaseSettingsRead:
        return CaseSettingsRead(
            response_hours={
                CasePriority(p): hours_for(p, row.response_hours)
                for p in DEFAULT_CASE_RESPONSE_HOURS
            },
            version=row.version,
        )

    async def get(self) -> CaseSettingsRead:
        """Defaults until a manager saves targets; reading never writes."""
        row = await self._settings.current()
        if row is None:
            return CaseSettingsRead(
                response_hours={CasePriority(p): h for p, h in DEFAULT_CASE_RESPONSE_HOURS.items()},
                version=1,
            )
        return self._read(row)

    async def update(
        self, data: CaseSettingsUpdate, *, expected_version: int | None
    ) -> CaseSettingsRead:
        """A priority left out goes back to its default."""
        row = await self._settings.ensure(
            self._ctx.tenant_id, dict(DEFAULT_CASE_RESPONSE_HOURS), lock=True
        )
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        before = self._read(row).model_dump(mode="json")["response_hours"]
        row.response_hours = {
            **DEFAULT_CASE_RESPONSE_HOURS,
            **{p.value: h for p, h in data.response_hours.items()},
        }
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._settings.flush()
        after = self._read(row).model_dump(mode="json")["response_hours"]
        changes = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="case_settings",
            subject_id=row.tenant_id,
            summary=copy.CASES["settings_changed"],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="case_settings.changed",
            subject_type="case_settings",
            subject_id=row.tenant_id,
            payload={"label": copy.CASE_EVENTS["case_settings.changed"], "fields": sorted(changes)},
        )
        return self._read(row)
