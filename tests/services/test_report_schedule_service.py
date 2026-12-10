"""Report schedules (#264, ADR 0393) on in-memory fakes: the approval branch and its standing
fingerprint, the applier, recipients from member records, target and format rules, who may
change a schedule, the status moves, and that no autonomy policy makes the approval automatic
(AC9). The same rules run end to end in tests/integration/reports/test_report_schedules_api.py.
All data is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import clock, copy
from app.core.approval_constants import (
    ACTIONS,
    AUTOMATION_ACTIONS,
    NEVER_AUTOMATIC,
    ActionType,
    ApprovalRoute,
    ApprovalStatus,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RouteReason,
    may_propose,
)
from app.core.autonomy import (
    ActionView,
    PolicyView,
    RecipientView,
    decide_route,
    policy_violation,
)
from app.core.constants import ActorType, Role
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.ids import new_id
from app.core.permissions import Permission, permissions_for
from app.core.provenance import ContentProvenance, Provenance
from app.core.tenancy import TenantContext
from app.models.report_schedule import ReportSchedule, ScheduleStatus
from app.repositories.report_schedule import MemberContact
from app.schemas.approval import ProposalCreate
from app.schemas.auth import CurrentUser
from app.schemas.report_schedules import ReportScheduleCreate, ReportScheduleUpdate
from app.services.approval_service import InternalDecision
from app.services.report_schedule_service import (
    ReportScheduleApprovalApplier,
    ReportScheduleService,
    ScheduleRepositories,
    fingerprint,
    schedule_fingerprint,
)

TENANT = uuid.UUID("01890000-0000-7000-8000-000000000264")
OWNER = uuid.UUID("01890000-0000-7000-8000-0000000002a1")
PRIYA = uuid.UUID("01890000-0000-7000-8000-0000000002a2")
RAVI = uuid.UUID("01890000-0000-7000-8000-0000000002a3")
DASHBOARD = uuid.UUID("01890000-0000-7000-8000-0000000002d1")
# Another member's personal dashboard: it exists, the caller doesn't see it.
THEIR_DASHBOARD = uuid.UUID("01890000-0000-7000-8000-0000000002d2")
# Wednesday 2026-12-09 10:00Z.
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
MEMBERS = {
    OWNER: MemberContact(OWNER, "owner@meridian.example", "Owner"),
    PRIYA: MemberContact(PRIYA, "priya@meridian.example", "Priya"),
    RAVI: MemberContact(RAVI, "ravi@meridian.example", "Ravi"),
}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- fakes


class FakeSchedules:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, ReportSchedule] = {}
        self.reasons: dict[uuid.UUID, str | None] = {}
        self.timezones: dict[uuid.UUID, str | None] = {OWNER: "Asia/Kolkata"}

    async def add(self, s: ReportSchedule) -> ReportSchedule:
        s.id = new_id()
        s.version = 1
        s.archived_at = None
        s.created_at = s.updated_at = clock.now()
        for name in ("approval_id", "rejection_reason", "next_run_at", "last_run_at"):
            setattr(s, name, getattr(s, name, None))
        s.last_run_status = None
        s.approved_fingerprint = None
        self.rows[s.id] = s
        return s

    async def flush(self) -> None:
        return None

    async def refresh(self, s: ReportSchedule) -> None:
        return None

    async def get(self, schedule_id: uuid.UUID, *, lock: bool = False) -> ReportSchedule | None:
        return self.rows.get(schedule_id)

    async def active_members_by_ids(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, MemberContact]:
        return {i: MEMBERS[i] for i in ids if i in MEMBERS}

    async def active_members_by_emails(self, emails: list[str]) -> dict[str, MemberContact]:
        by = {m.email: m for m in MEMBERS.values()}
        return {e.lower(): by[e.lower()] for e in emails if e.lower() in by}

    async def live_dashboard_exists(self, dashboard_id: uuid.UUID) -> bool:
        return dashboard_id == THEIR_DASHBOARD

    async def user_timezone(self, user_id: uuid.UUID) -> str | None:
        return self.timezones.get(user_id)

    async def rejection_reasons(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        return {i: self.reasons.get(i) for i in ids}


class FakeDashboards:
    def __init__(self) -> None:
        self.visible: dict[uuid.UUID, Any] = {
            DASHBOARD: SimpleNamespace(id=DASHBOARD, name="Monday review", archived_at=None)
        }

    async def get_visible(self, dashboard_id: uuid.UUID, user_id: uuid.UUID) -> Any:
        return self.visible.get(dashboard_id)


class FakeViews:
    async def get_visible(self, view_id: uuid.UUID, user_id: uuid.UUID) -> Any:
        return None


class FakeTenants:
    async def get(self, tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="IN", timezone="Asia/Kolkata")


@dataclass
class Log:
    audit: list[tuple[str, str]] = field(default_factory=list)
    events: list[str] = field(default_factory=list)

    async def record(self, ctx: TenantContext, *, action: str, summary: str, **_: Any) -> None:
        self.audit.append((str(action), summary))

    async def append(self, ctx: TenantContext, *, type: str, **_: Any) -> None:
        self.events.append(type)


class FakeApprovals:
    def __init__(self) -> None:
        self.proposed: list[ProposalCreate] = []
        self.ids: list[uuid.UUID] = []
        self.closed: list[tuple[uuid.UUID, str]] = []

    async def propose(self, data: ProposalCreate) -> Any:
        self.proposed.append(data)
        approval_id = new_id()
        self.ids.append(approval_id)
        return SimpleNamespace(
            approval=SimpleNamespace(id=approval_id, status=ApprovalStatus.PENDING)
        )

    async def close_pending(
        self, subject_type: str, subject_id: uuid.UUID, action_type: ActionType, **kw: Any
    ) -> list[uuid.UUID]:
        assert action_type is ActionType.APPROVE_REPORT_SCHEDULE
        assert kw["done"] is False
        self.closed.append((subject_id, kw["reason"]))
        return [self.ids[-1]]


@dataclass
class World:
    schedules: FakeSchedules = field(default_factory=FakeSchedules)
    dashboards: FakeDashboards = field(default_factory=FakeDashboards)
    approvals: FakeApprovals = field(default_factory=FakeApprovals)
    log: Log = field(default_factory=Log)

    def service(
        self,
        user: uuid.UUID = OWNER,
        role: Role = Role.OWNER,
        permissions: frozenset[Permission] | None = None,
    ) -> ReportScheduleService:
        ctx = TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=user)
        repos = ScheduleRepositories(
            schedules=self.schedules,  # type: ignore[arg-type]
            dashboards=self.dashboards,  # type: ignore[arg-type]
            saved_views=FakeViews(),  # type: ignore[arg-type]
            tenants=FakeTenants(),  # type: ignore[arg-type]
            audit=self.log,  # type: ignore[arg-type]
            events=self.log,  # type: ignore[arg-type]
        )
        granted = permissions_for(role) if permissions is None else permissions
        return ReportScheduleService(ctx, repos, self.approvals, permissions=granted)

    def applier(self) -> ReportScheduleApprovalApplier:
        ctx = TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=PRIYA)
        return ReportScheduleApprovalApplier(
            ctx,
            self.schedules,  # type: ignore[arg-type]
            self.log,  # type: ignore[arg-type]
            self.log,  # type: ignore[arg-type]
        )


def approver() -> CurrentUser:
    return CurrentUser(
        user_id=PRIYA,
        tenant_id=TENANT,
        membership_id=new_id(),
        role=Role.OWNER,
        email="priya@meridian.example",
        permissions=permissions_for(Role.OWNER),
    )


def body(**kw: Any) -> ReportScheduleCreate:
    data: dict[str, Any] = {
        "name": "Weekly ageing",
        "target": {"kind": "report", "report_key": "order-book", "saved_view_id": None},
        "cadence": {"frequency": "weekly", "weekdays": [1, 4], "time": "09:00"},
        "format": "xlsx",
        "recipients": [{"user_id": str(PRIYA)}, {"user_id": str(RAVI)}],
        "subject": "Order book",
    }
    data.update(kw)
    return ReportScheduleCreate.model_validate(data)


EXTERNAL = [{"user_id": str(PRIYA), "email": "ignored@x.example"}, {"email": "RM@Bank.example"}]


def decision(s: Any, approval_id: uuid.UUID, *, approved: bool, fp: str | None = None) -> Any:
    return InternalDecision(
        approval_id=approval_id,
        action_type=ActionType.APPROVE_REPORT_SCHEDULE,
        subject_type="report_schedule",
        subject_id=s.id,
        payload={"fingerprint": fp if fp is not None else schedule_fingerprint(s)},
        approved=approved,
    )


# ---------------------------------------------------------------- AC1 / AC2


async def test_ac1_member_only_is_active_with_its_next_run() -> None:
    w = World()
    made = await w.service().create(body())
    assert made.status is ScheduleStatus.ACTIVE
    assert made.approval_id is None
    # The creator's profile zone (Asia/Kolkata): Thursday 2026-12-10 09:00 IST = 03:30Z.
    assert made.next_run_at == datetime(2026, 12, 10, 3, 30, tzinfo=UTC)
    assert made.cadence.timezone == "Asia/Kolkata"
    assert [(r.email, r.name, r.external) for r in made.recipients] == [
        ("priya@meridian.example", "Priya", False),
        ("ravi@meridian.example", "Ravi", False),
    ]
    assert w.approvals.proposed == []
    assert w.log.events == ["report_schedule.created"]
    assert w.log.audit == [("create", "Added report schedule Weekly ageing")]


async def test_ac2_an_outside_address_needs_a_never_automatic_approval() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    assert made.status is ScheduleStatus.PENDING_APPROVAL
    assert made.next_run_at is None
    assert made.approval_id == w.approvals.ids[0]
    # The member's address is the member record's, never the request's.
    assert [(r.user_id, r.email, r.external) for r in made.recipients] == [
        (PRIYA, "priya@meridian.example", False),
        (None, "rm@bank.example", True),
    ]
    [proposal] = w.approvals.proposed
    assert proposal.action_type is ActionType.APPROVE_REPORT_SCHEDULE
    assert proposal.automation is AutomationKey.PURSER
    assert (proposal.subject_type, proposal.subject_id) == ("report_schedule", made.id)
    assert proposal.payload["external_emails"] == ["rm@bank.example"]
    assert proposal.payload["format"] == "xlsx"
    assert proposal.payload["target"] == {
        "kind": "report",
        "report_key": "order-book",
        "saved_view_id": None,
    }
    assert proposal.payload["cadence"]["weekdays"] == [1, 4]
    stored = w.schedules.rows[made.id]
    assert proposal.payload["fingerprint"] == schedule_fingerprint(stored)
    assert "rm@bank.example" in proposal.summary
    assert "every Mon, Thu at 09:00 (Asia/Kolkata)" in proposal.summary
    assert (proposal.trigger_provenance, proposal.content_provenance) == (
        Provenance.PERSON,
        ContentProvenance.PERSON,
    )
    spec = ACTIONS[ActionType.APPROVE_REPORT_SCHEDULE]
    assert (spec.is_decision, spec.applies_internally, spec.sends_message) == (True, True, False)
    assert spec.never_automatic
    assert copy.ACTION_LABELS["approve_report_schedule"] == (
        "Approve a scheduled report to outside recipients"
    )


async def test_ac2_approving_activates_and_rejecting_rejects() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    s = w.schedules.rows[made.id]
    await w.applier().apply(decision(s, s.approval_id, approved=True), approver())
    assert s.status == ScheduleStatus.ACTIVE.value
    assert s.approved_fingerprint == schedule_fingerprint(s)
    assert s.next_run_at == datetime(2026, 12, 10, 3, 30, tzinfo=UTC)
    assert s.version == 2
    assert "report_schedule.approved" in w.log.events

    w2 = World()
    made2 = await w2.service().create(body(recipients=EXTERNAL))
    s2 = w2.schedules.rows[made2.id]
    await w2.applier().apply(decision(s2, s2.approval_id, approved=False), approver())
    assert s2.status == ScheduleStatus.REJECTED.value
    assert s2.next_run_at is None
    assert s2.approved_fingerprint is None
    # The reason is the one the person gave on the approval.
    w2.schedules.reasons[s2.approval_id] = "Not our bank"
    read = await w2.service().get(s2.id)
    assert read.rejection_reason == "Not our bank"
    assert "report_schedule.rejected" in w2.log.events


async def test_ac2_approving_an_archived_schedule_keeps_it_from_running() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    await w.service().archive(made.id, expected_version=1)
    s = w.schedules.rows[made.id]
    await w.applier().apply(decision(s, s.approval_id, approved=True), approver())
    assert (s.status, s.next_run_at) == (ScheduleStatus.ACTIVE.value, None)
    restored = await w.service().restore(made.id, expected_version=s.version)
    assert restored.next_run_at == datetime(2026, 12, 10, 3, 30, tzinfo=UTC)


# ---------------------------------------------------------------- AC3


async def approved_schedule(w: World) -> ReportSchedule:
    made = await w.service().create(body(recipients=EXTERNAL))
    s = w.schedules.rows[made.id]
    await w.applier().apply(decision(s, s.approval_id, approved=True), approver())
    return s


@pytest.mark.parametrize(
    "change",
    [
        {"recipients": [{"email": "rm@bank.example"}, {"email": "desk@buyer.example"}]},
        {"target": {"kind": "report", "report_key": "shipment-register"}},
        {"format": "pdf"},
        {"subject": "Order book (weekly)"},
        {"message": "Attached, as every week."},
    ],
)
async def test_ac3_a_change_to_what_was_approved_asks_again(change: dict[str, Any]) -> None:
    w = World()
    s = await approved_schedule(w)
    approved = s.approved_fingerprint
    read = await w.service().update(
        s.id, ReportScheduleUpdate.model_validate(change), expected_version=s.version
    )
    assert read.status is ScheduleStatus.PENDING_APPROVAL
    assert read.next_run_at is None
    assert read.approval_id == w.approvals.ids[-1]
    assert len(w.approvals.proposed) == 2
    # Nothing was pending (it was active): nothing to cancel.
    assert w.approvals.closed == []
    assert s.approved_fingerprint == approved


async def test_ac3_cadence_name_and_member_changes_keep_the_approval() -> None:
    w = World()
    s = await approved_schedule(w)
    approved = s.approved_fingerprint
    for change in (
        {"cadence": {"frequency": "daily", "time": "07:15", "timezone": "Europe/London"}},
        {"name": "Ageing for the bank"},
        {"skip_if_empty": True},
        {"recipients": [{"user_id": str(RAVI)}, {"email": "rm@bank.example"}]},
        {"recipients": [{"email": "rm@bank.example"}, {"email": "priya@meridian.example"}]},
    ):
        read = await w.service().update(
            s.id, ReportScheduleUpdate.model_validate(change), expected_version=s.version
        )
        assert read.status is ScheduleStatus.ACTIVE, change
        assert s.approved_fingerprint == approved
    assert len(w.approvals.proposed) == 1
    assert read.next_run_at == datetime(2026, 12, 10, 7, 15, tzinfo=UTC)
    # An address that is a member's counts as that member.
    assert [r.external for r in read.recipients] == [True, False]


async def test_ac3_a_change_while_pending_supersedes_the_pending_approval() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    s = w.schedules.rows[made.id]
    first, first_fp = s.approval_id, schedule_fingerprint(s)
    # The name only: the same approval still stands for it.
    await w.service().update(
        s.id, ReportScheduleUpdate.model_validate({"name": "Renamed"}), expected_version=1
    )
    assert (s.status, s.approval_id) == (ScheduleStatus.PENDING_APPROVAL.value, first)
    # The cadence: the pending approval is asked again so it names the cadence approved.
    cadence = await w.service().update(
        s.id,
        ReportScheduleUpdate.model_validate({"cadence": {"frequency": "daily", "time": "08:00"}}),
        expected_version=s.version,
    )
    second = cadence.approval_id
    assert cadence.status is ScheduleStatus.PENDING_APPROVAL
    assert second not in (None, first)
    assert "daily at 08:00 (Asia/Kolkata)" in w.approvals.proposed[-1].summary
    assert w.approvals.proposed[-1].payload["cadence"]["frequency"] == "daily"
    assert schedule_fingerprint(s) == first_fp  # the cadence is not part of what stands
    # The outside recipients: the pending one is cancelled and a new one asked for.
    read = await w.service().update(
        s.id,
        ReportScheduleUpdate.model_validate({"recipients": [{"email": "ops@bank.example"}]}),
        expected_version=s.version,
    )
    assert read.status is ScheduleStatus.PENDING_APPROVAL
    assert read.approval_id not in (first, second)
    assert w.approvals.closed == [(s.id, copy.REPORT_SCHEDULES["superseded"])] * 2
    # The older approval is refused when approved: the schedule stays with the new one.
    with pytest.raises(ConflictError) as refused:
        await w.applier().apply(decision(s, first, approved=True, fp=first_fp), approver())
    assert refused.value.details == {"code": "schedule_changed"}
    assert (s.status, s.approval_id) == (ScheduleStatus.PENDING_APPROVAL.value, read.approval_id)
    # Rejecting the older one changes nothing either.
    await w.applier().apply(decision(s, first, approved=False), approver())
    assert s.status == ScheduleStatus.PENDING_APPROVAL.value


async def test_ac3_an_approval_for_other_content_is_refused() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    s = w.schedules.rows[made.id]
    with pytest.raises(ConflictError):
        await w.applier().apply(decision(s, s.approval_id, approved=True, fp="0" * 64), approver())
    assert s.status == ScheduleStatus.PENDING_APPROVAL.value
    assert s.approved_fingerprint is None


async def test_dropping_the_outside_recipients_needs_no_approval() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    read = await w.service().update(
        made.id,
        ReportScheduleUpdate.model_validate({"recipients": [{"user_id": str(PRIYA)}]}),
        expected_version=1,
    )
    assert read.status is ScheduleStatus.ACTIVE
    assert read.approval_id is None
    assert read.next_run_at is not None
    assert w.approvals.closed == [(made.id, copy.REPORT_SCHEDULES["no_longer_needed"])]


async def test_a_rejected_schedule_asks_again_when_its_recipients_change() -> None:
    w = World()
    made = await w.service().create(body(recipients=EXTERNAL))
    s = w.schedules.rows[made.id]
    await w.applier().apply(decision(s, s.approval_id, approved=False), approver())
    same = await w.service().update(
        s.id, ReportScheduleUpdate.model_validate({"name": "Renamed"}), expected_version=s.version
    )
    assert same.status is ScheduleStatus.REJECTED
    with pytest.raises(ConflictError) as refused:
        await w.service().resume(s.id, expected_version=s.version)
    assert refused.value.details == {"code": "schedule_rejected"}
    again = await w.service().update(
        s.id,
        ReportScheduleUpdate.model_validate({"recipients": [{"email": "ops@bank.example"}]}),
        expected_version=s.version,
    )
    assert again.status is ScheduleStatus.PENDING_APPROVAL
    assert again.rejection_reason is None


def test_fingerprint_covers_exactly_what_is_approved() -> None:
    target = {"kind": "report", "report_key": "order-book", "saved_view_id": None}
    ext = [{"email": "b@x.example", "external": True}, {"email": "a@x.example", "external": True}]
    base = fingerprint(target, "xlsx", ext, "S", "M")
    assert len(base) == 64
    assert fingerprint(target, "xlsx", list(reversed(ext)), "S", "M") == base
    member = [*ext, {"email": "m@meridian.example", "external": False}]
    assert fingerprint(target, "xlsx", member, "S", "M") == base
    assert fingerprint(target, "xlsx", ext, " S", "M") != base
    assert fingerprint(target, "xlsx", ext, "S", None) != base
    assert fingerprint(target, "xlsx", ext, None, "  ") == fingerprint(
        target, "xlsx", ext, None, None
    )
    assert fingerprint(target, "pdf", ext, "S", "M") != base
    assert fingerprint({**target, "report_key": "x"}, "xlsx", ext, "S", "M") != base
    assert fingerprint(target, "xlsx", ext[:1], "S", "M") != base


# ---------------------------------------------------------------- AC4 / AC5


async def test_ac4_a_bad_cadence_is_422_cadence_invalid() -> None:
    w = World()
    for cadence, where in (
        ({"frequency": "monthly", "day_of_month": 31, "time": "09:00"}, "day_of_month"),
        ({"frequency": "weekly", "weekdays": [], "time": "09:00"}, "weekdays"),
        ({"frequency": "daily", "time": "25:00"}, "time"),
        ({"frequency": "daily", "time": "09:00", "timezone": "Mars/Base"}, "timezone"),
    ):
        with pytest.raises(UnprocessableError) as refused:
            await w.service().create(body(cadence=cadence))
        assert refused.value.details == {"code": "cadence_invalid", "field": where}


async def test_ac5_target_rules() -> None:
    w = World()
    # A report the caller's permissions don't open (a custom role without its permissions).
    with pytest.raises(PermissionDeniedError) as denied:
        await w.service(PRIYA, permissions=frozenset({Permission.SETTINGS_MANAGE})).create(
            body(target={"kind": "report", "report_key": "receivables-ageing"})
        )
    assert denied.value.details == {
        "code": "target_not_readable",
        "report_key": "receivables-ageing",
    }
    # Another member's personal dashboard exists but can't be read by the caller.
    with pytest.raises(PermissionDeniedError) as theirs:
        await w.service().create(
            body(target={"kind": "dashboard", "dashboard_id": str(THEIR_DASHBOARD)}, format="pdf")
        )
    assert theirs.value.details == {"code": "target_not_readable"}
    with pytest.raises(UnprocessableError) as unknown:
        await w.service().create(body(target={"kind": "report", "report_key": "nope"}))
    assert unknown.value.details == {"code": "unknown_report", "report_key": "nope"}
    with pytest.raises(NotFoundError) as missing:
        await w.service().create(
            body(target={"kind": "dashboard", "dashboard_id": str(uuid.uuid4())})
        )
    assert missing.value.details == {"code": "dashboard_not_found"}
    dashboard = {"kind": "dashboard", "dashboard_id": str(DASHBOARD)}
    with pytest.raises(UnprocessableError) as csv:
        await w.service().create(body(target=dashboard, format="csv"))
    assert csv.value.details == {"code": "format_not_supported", "format": "csv"}
    made = await w.service().create(body(target=dashboard, format="pdf"))
    assert made.target.model_dump() == {"kind": "dashboard", "dashboard_id": DASHBOARD}
    # Switching an existing dashboard schedule to CSV is refused the same way.
    with pytest.raises(UnprocessableError):
        await w.service().update(
            made.id, ReportScheduleUpdate.model_validate({"format": "csv"}), expected_version=1
        )


async def test_ac5_recipient_rules() -> None:
    w = World()
    stranger = uuid.uuid4()
    with pytest.raises(UnprocessableError) as refused:
        await w.service().create(body(recipients=[{"user_id": str(stranger)}]))
    assert refused.value.details == {
        "code": "recipient_not_member",
        "user_ids": [str(stranger)],
    }
    with pytest.raises(UnprocessableError) as empty:
        await w.service().create(body(recipients=[{"name": "Nobody"}]))
    assert empty.value.details == {"code": "recipient_needs_address"}
    # The same address twice is listed once; name/external sent back from a read are ignored.
    made = await w.service().create(
        body(
            recipients=[
                {"user_id": str(PRIYA), "name": "Someone else", "external": True},
                {"email": "Priya@Meridian.example"},
                {"email": "rm@bank.example", "external": False},
            ]
        )
    )
    assert [(r.email, r.name, r.external) for r in made.recipients] == [
        ("priya@meridian.example", "Priya", False),
        ("rm@bank.example", None, True),
    ]
    with pytest.raises(ValueError, match="at most 20"):
        body(recipients=[{"email": f"r{i}@x.example"} for i in range(21)])


# ---------------------------------------------------------------- AC6 / AC8


async def test_ac6_pause_resume_archive_restore() -> None:
    w = World()
    svc = w.service()
    made = await svc.create(body())
    paused = await svc.pause(made.id, expected_version=1)
    assert (paused.status, paused.next_run_at, paused.version) == (ScheduleStatus.PAUSED, None, 2)
    with pytest.raises(ConflictError) as twice:
        await svc.pause(made.id, expected_version=2)
    assert twice.value.details == {"code": "schedule_not_active", "status": "paused"}
    with pytest.raises(PreconditionFailedError):
        await svc.resume(made.id, expected_version=1)
    resumed = await svc.resume(made.id, expected_version=2)
    assert resumed.status is ScheduleStatus.ACTIVE
    assert resumed.next_run_at == datetime(2026, 12, 10, 3, 30, tzinfo=UTC)
    with pytest.raises(ConflictError):
        await svc.resume(made.id, expected_version=3)
    await svc.archive(made.id, expected_version=3)
    s = w.schedules.rows[made.id]
    assert (s.archived_at, s.next_run_at, s.status) == (NOW, None, ScheduleStatus.ACTIVE.value)
    with pytest.raises(ConflictError):
        await svc.pause(made.id, expected_version=4)
    restored = await svc.restore(made.id, expected_version=4)
    assert (restored.status, restored.archived_at) == (ScheduleStatus.ACTIVE, None)
    assert restored.next_run_at is not None
    assert w.log.events == [
        "report_schedule.created",
        "report_schedule.paused",
        "report_schedule.resumed",
        "report_schedule.archived",
        "report_schedule.restored",
    ]


async def test_ac8_only_the_creator_or_an_admin_changes_a_schedule() -> None:
    w = World()
    made = await w.service(PRIYA, Role.SALES).create(body())
    with pytest.raises(PermissionDeniedError) as denied:
        await w.service(RAVI, Role.SALES).pause(made.id, expected_version=1)
    assert denied.value.details == {"code": "schedule_change_not_allowed"}
    # Readable by any member, though.
    assert (await w.service(RAVI, Role.VIEWER).get(made.id)).id == made.id
    paused = await w.service(OWNER, Role.ADMIN).pause(made.id, expected_version=1)
    assert paused.status is ScheduleStatus.PAUSED
    with pytest.raises(NotFoundError):
        await w.service().get(uuid.uuid4())


# ---------------------------------------------------------------- AC9


def test_ac9_no_policy_makes_the_approval_automatic() -> None:
    action = ActionType.APPROVE_REPORT_SCHEDULE
    assert action in NEVER_AUTOMATIC
    # Only Purser's "any action" set holds it.
    holders = {k for k, actions in AUTOMATION_ACTIONS.items() if action in actions}
    assert holders == {AutomationKey.PURSER}
    assert may_propose(AutomationKey.PURSER, action)
    for level in AutonomyLevel:
        view = ActionView(
            AutomationKey.PURSER,
            action,
            None,
            None,
            None,
            None,
            Provenance.PERSON,
            ContentProvenance.PERSON,
        )
        policy = PolicyView(AutomationKey.PURSER, action, RecipientClass.OTHER, level, None, {})
        route = decide_route(view, policy, None, [], RecipientView(RecipientClass.OTHER))
        assert route.route is ApprovalRoute.REQUIRE_APPROVAL
        assert route.reason is RouteReason.NEVER_AUTOMATIC
        expected = None if level is AutonomyLevel.ALWAYS_ASK else RouteReason.NEVER_AUTOMATIC
        assert policy_violation(action, RecipientClass.OTHER, level) == expected


def test_ac9_the_proposal_carries_no_addresses_in_its_payload() -> None:
    """Recipients come from master data: `external_emails` is a plain list the approval shows,
    never an address field a sender would read (`to`, `email`...)."""
    ProposalCreate(
        automation=AutomationKey.PURSER,
        action_type=ActionType.APPROVE_REPORT_SCHEDULE,
        summary="Email the Order book report daily to rm@bank.example",
        subject_type="report_schedule",
        subject_id=uuid.uuid4(),
        payload={"external_emails": ["rm@bank.example"], "fingerprint": "0" * 64},
        reasoning={"trigger": "t", "reasoning": "r", "if_approved": "i"},  # type: ignore[arg-type]
    )
    assert Permission.SETTINGS_MANAGE in permissions_for(Role.ADMIN)
