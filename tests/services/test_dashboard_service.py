"""Dashboards (ADR 0392) at the service layer, with in-memory repositories: widget validation
against the report catalogue, who may change what, default switching, and which widgets a role
can't see. No database."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.core.access_policy import AccessPolicy
from app.core.constants import ActorType, Role
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    PreconditionFailedError,
    UnprocessableError,
    ValidationFailedError,
)
from app.core.ids import new_id
from app.core.permissions import ROLE_PERMISSIONS
from app.core.tenancy import TenantContext
from app.models.dashboard import Dashboard
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.dashboard import DashboardDefinitionRepository
from app.repositories.identity import TenantRepository
from app.repositories.view import SavedViewRepository
from app.schemas.dashboards import DashboardCreate, DashboardUpdate, WidgetWrite
from app.services.dashboard_service import DashboardService

pytestmark = pytest.mark.asyncio

TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 3, tzinfo=UTC)


class FakeDashboards:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Dashboard] = {}

    async def add(self, d: Dashboard) -> Dashboard:
        d.id = d.id or new_id()
        d.version = d.version or 1
        d.created_at = d.updated_at = NOW
        self.rows[d.id] = d
        return d

    async def flush(self) -> None: ...

    async def refresh(self, d: Dashboard) -> None: ...

    async def get_visible(
        self, dashboard_id: uuid.UUID, user_id: uuid.UUID, *, lock: bool = False
    ) -> Dashboard | None:
        d = self.rows.get(dashboard_id)
        if d is None or not (d.scope == "team" or d.owner_user_id == user_id):
            return None
        return d

    async def live_default(self, *, lock: bool = False) -> Dashboard | None:
        return next((d for d in self.rows.values() if d.is_default and not d.archived_at), None)

    async def search(self, user_id: uuid.UUID, **_: Any) -> tuple[list[Dashboard], None]:
        return [
            d for d in self.rows.values() if d.scope == "team" or d.owner_user_id == user_id
        ], None


@dataclass
class FakeView:
    page: str


class FakeViews:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, FakeView] = {}

    async def get_visible(self, view_id: uuid.UUID, user_id: uuid.UUID) -> FakeView | None:
        return self.rows.get(view_id)


class FakeTenants:
    async def get(self, tenant_id: uuid.UUID) -> None:
        return None


@dataclass
class Recorder:
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)


@dataclass
class Rig:
    service: DashboardService
    rows: FakeDashboards
    views: FakeViews
    audit: Recorder
    events: Recorder
    user: uuid.UUID


def rig(
    role: Role = Role.OWNER,
    *,
    rows: FakeDashboards | None = None,
    views: FakeViews | None = None,
) -> Rig:
    user = uuid.uuid4()
    rows = rows or FakeDashboards()
    views = views or FakeViews()
    audit, events = Recorder(), Recorder()
    perms = ROLE_PERMISSIONS[role]
    service = DashboardService(
        TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=user),
        cast(DashboardDefinitionRepository, rows),
        cast(SavedViewRepository, views),
        cast(TenantRepository, FakeTenants()),
        cast(AuditRepository, audit),
        cast(EventRepository, events),
        permissions=perms,
        policy=AccessPolicy.build(perms),
    )
    return Rig(service, rows, views, audit, events, user)


def kpi(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "kpi",
        "report_key": "order-book",
        "measure": "balance_value_base",
        **kw,
    }


def chart(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "chart",
        "report_key": "receivables-ageing",
        "measure": "outstanding_base",
        "group_by": "customer",
        "chart_kind": "bar",
        **kw,
    }


def create(widgets: list[dict[str, Any]], **kw: Any) -> DashboardCreate:
    return DashboardCreate.model_validate({"name": "Monday review", "widgets": widgets, **kw})


async def refused(r: Rig, widgets: list[dict[str, Any]]) -> UnprocessableError:
    with pytest.raises(UnprocessableError) as caught:
        await r.service.create(create(widgets))
    return caught.value


# ---------------------------------------------------------------- create


async def test_create_gives_every_widget_a_server_id_and_audits() -> None:
    r = rig()
    sent = [kpi(id="mine"), chart()]
    made = await r.service.create(create(sent))
    assert made.version == 1
    assert made.scope == "user"
    assert made.owner_user_id == r.user
    ids = [w.id for w in made.widgets]
    assert len(set(ids)) == 2
    assert "mine" not in ids
    assert [a["action"] for a in r.audit.calls] == ["create"]
    assert [e["type"] for e in r.events.calls] == ["dashboard.created"]


async def test_filters_are_stored_in_their_canonical_form() -> None:
    r = rig()
    made = await r.service.create(
        create([chart(filters={"overdue_only": True, "currency": " usd ", "q": ""})])
    )
    assert made.widgets[0].filters == {"currency": "USD", "overdue_only": True}


async def test_a_widget_read_from_the_api_can_be_sent_back() -> None:
    widget = WidgetWrite.model_validate({**kpi(), "id": "w1", "unavailable": True})
    assert widget.id == "w1"


# ---------------------------------------------------------------- widget validation


async def test_unknown_report() -> None:
    err = await refused(rig(), [kpi(), kpi(report_key="profit-and-loss")])
    assert err.details == {
        "code": "unknown_report",
        "widget_index": 1,
        "report_key": "profit-and-loss",
    }


@pytest.mark.parametrize(
    ("widget", "reason"),
    [
        (kpi(measure="customer"), "unknown_measure"),  # text column
        (kpi(measure="order_status"), "unknown_measure"),  # enum column
        (kpi(measure="no_such_column"), "unknown_measure"),
        (kpi(measure=None), "kpi_needs_measure"),
        (kpi(group_by="customer"), "group_not_used"),
        (kpi(group_by="planet"), "unknown_group"),
        (kpi(chart_kind="bar"), "chart_kind_not_used"),
        (chart(chart_kind=None), "chart_needs_fields"),
        (chart(measure=None), "chart_needs_fields"),
        (chart(group_by=None), "chart_needs_fields"),
        (chart(compare="previous_period"), "compare_not_used"),
        (
            {"kind": "table", "report_key": "order-book", "chart_kind": "line"},
            "chart_kind_not_used",
        ),
        (
            {"kind": "table", "report_key": "order-book", "compare": "previous_period"},
            "compare_not_used",
        ),
        ({"kind": "table", "report_key": "order-book", "group_by": "planet"}, "unknown_group"),
    ],
)
async def test_widget_invalid_names_the_widget(widget: dict[str, Any], reason: str) -> None:
    err = await refused(rig(), [kpi(), kpi(), widget])
    assert err.details is not None
    assert (err.details["code"], err.details["widget_index"], err.details["reason"]) == (
        "widget_invalid",
        2,
        reason,
    )


async def test_a_table_may_have_no_grouping_and_no_measure() -> None:
    made = await rig().service.create(create([{"kind": "table", "report_key": "order-book"}]))
    assert made.widgets[0].group_by is None
    assert made.widgets[0].measure is None


async def test_a_kpi_may_compare_with_the_previous_period() -> None:
    made = await rig().service.create(create([kpi(compare="previous_period")]))
    assert made.widgets[0].compare == "previous_period"


async def test_filters_are_checked_by_the_engines_own_parser() -> None:
    r = rig()
    with pytest.raises(ValidationFailedError) as unknown:
        await r.service.create(create([kpi(), kpi(filters={"planet": "mars"})]))
    assert unknown.value.details is not None
    assert unknown.value.details["code"] == "unknown_filter"
    assert unknown.value.details["widget_index"] == 1
    with pytest.raises(ValidationFailedError) as bad:
        await r.service.create(create([kpi(filters={"currency": "dollars"})]))
    assert bad.value.details is not None
    assert (bad.value.details["code"], bad.value.details["widget_index"]) == ("invalid_filter", 0)


async def test_duplicate_widget_ids_on_update_are_refused() -> None:
    r = rig()
    made = await r.service.create(create([kpi()]))
    body = DashboardUpdate.model_validate({"widgets": [kpi(id="a"), kpi(id="a")]})
    with pytest.raises(UnprocessableError) as caught:
        await r.service.update(made.id, body, expected_version=made.version)
    assert caught.value.details is not None
    assert caught.value.details["reason"] == "duplicate_widget_id"


async def test_saved_view_must_be_a_view_of_the_widgets_report() -> None:
    r = rig()
    mine, other = uuid.uuid4(), uuid.uuid4()
    r.views.rows[mine] = FakeView("report:order-book")
    r.views.rows[other] = FakeView("report:receivables-ageing")
    made = await r.service.create(create([kpi(saved_view_id=str(mine))]))
    assert made.widgets[0].saved_view_id == mine
    for view_id in (other, uuid.uuid4()):
        err = await refused(r, [kpi(), kpi(saved_view_id=str(view_id))])
        assert err.details == {"code": "saved_view_mismatch", "widget_index": 1}


async def test_a_role_that_cannot_open_the_report_cannot_save_a_widget_on_it() -> None:
    # Purchasing reads trade records but not finance: the ageing report opens for trade readers
    # (amounts hidden), so use a role without trade:read via a permission-less policy.
    r = rig(Role.VIEWER)
    r.service._permissions = frozenset()
    with pytest.raises(PermissionDeniedError) as caught:
        await r.service.create(create([kpi()]))
    assert caught.value.details is not None
    assert caught.value.details["code"] == "report_not_allowed"


async def test_a_viewer_cannot_save_a_widget_on_a_receivable_amount() -> None:
    err = await refused(rig(Role.VIEWER), [chart()])
    assert err.details is not None
    assert err.details["reason"] == "unknown_measure"


# ---------------------------------------------------------------- permissions and default


async def test_team_dashboards_and_default_need_settings_manage() -> None:
    r = rig(Role.SALES)
    with pytest.raises(PermissionDeniedError):
        await r.service.create(create([kpi()], scope="team"))
    with pytest.raises(PermissionDeniedError) as caught:
        await r.service.create(create([kpi()], is_default=True))
    assert caught.value.details == {"code": "default_not_allowed"}
    assert r.rows.rows == {}


async def test_only_a_team_dashboard_can_be_the_default() -> None:
    with pytest.raises(UnprocessableError) as caught:
        await rig().service.create(create([kpi()], is_default=True))
    assert caught.value.details == {"code": "default_needs_team"}


async def test_setting_a_default_clears_the_previous_one() -> None:
    r = rig()
    first = await r.service.create(create([kpi()], scope="team", is_default=True))
    second = await r.service.create(create([kpi()], scope="team", is_default=True))
    assert not r.rows.rows[first.id].is_default
    assert r.rows.rows[first.id].version == 2
    assert r.rows.rows[second.id].is_default
    third = await r.service.create(create([kpi()], scope="team"))
    await r.service.update(
        third.id, DashboardUpdate(is_default=True), expected_version=third.version
    )
    assert [d.id for d in r.rows.rows.values() if d.is_default] == [third.id]
    assert not r.rows.rows[second.id].is_default


async def test_a_member_cannot_clear_or_change_a_team_dashboard() -> None:
    shared = FakeDashboards()
    admin = rig(rows=shared)
    team = await admin.service.create(create([kpi()], scope="team", is_default=True))
    sales = rig(Role.SALES, rows=shared)
    assert (await sales.service.get(team.id)).is_default
    for body in (DashboardUpdate(is_default=False), DashboardUpdate(name="x")):
        with pytest.raises(PermissionDeniedError):
            await sales.service.update(team.id, body, expected_version=1)
    with pytest.raises(PermissionDeniedError):
        await sales.service.archive(team.id, expected_version=1)


async def test_another_members_personal_dashboard_is_not_found() -> None:
    shared = FakeDashboards()
    mine = await rig(rows=shared).service.create(create([kpi()]))
    with pytest.raises(NotFoundError):
        await rig(rows=shared).service.get(mine.id)


# ---------------------------------------------------------------- versions and archive


async def test_stale_version_is_refused_and_an_unchanged_update_keeps_the_version() -> None:
    r = rig()
    made = await r.service.create(create([kpi()]))
    with pytest.raises(PreconditionFailedError):
        await r.service.update(made.id, DashboardUpdate(name="x"), expected_version=9)
    same = await r.service.update(
        made.id, DashboardUpdate(name=made.name), expected_version=made.version
    )
    assert same.version == 1
    renamed = await r.service.update(made.id, DashboardUpdate(name="Weekly"), expected_version=1)
    assert (renamed.name, renamed.version) == ("Weekly", 2)
    assert r.events.calls[-1]["type"] == "dashboard.updated"


async def test_archive_clears_the_default_and_restore_does_not_bring_it_back() -> None:
    r = rig()
    team = await r.service.create(create([kpi()], scope="team", is_default=True))
    await r.service.archive(team.id, expected_version=1)
    row = r.rows.rows[team.id]
    assert row.archived_at is not None
    assert not row.is_default
    assert row.version == 2
    with pytest.raises(ConflictError) as caught:
        await r.service.update(team.id, DashboardUpdate(name="x"), expected_version=1)
    assert caught.value.details == {"code": "subject_archived"}  # before the stale version
    back = await r.service.restore(team.id, expected_version=2)
    assert back.archived_at is None
    assert not back.is_default
    assert back.version == 3
    assert [e["type"] for e in r.events.calls][-2:] == ["dashboard.archived", "dashboard.restored"]


# ---------------------------------------------------------------- unavailable widgets


async def test_widgets_a_role_cannot_see_come_back_unavailable() -> None:
    shared = FakeDashboards()
    owner = rig(rows=shared)
    team = await owner.service.create(create([kpi(), chart()], scope="team"))
    assert [w.unavailable for w in team.widgets] == [False, False]
    viewer = await rig(Role.VIEWER, rows=shared).service.get(team.id)
    assert [w.unavailable for w in viewer.widgets] == [False, True]
    assert viewer.widgets[1].measure == "outstanding_base"
    finance = await rig(Role.FINANCE, rows=shared).service.get(team.id)
    assert [w.unavailable for w in finance.widgets] == [False, False]
