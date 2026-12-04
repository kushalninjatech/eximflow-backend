"""Dashboards: saved sets of report widgets, personal or shared with the team (ADR 0392).

A dashboard stores definitions only; each widget's numbers come from the report engine
(`GET /reports/{key}`). A `user` dashboard is visible to its owner alone; a `team` dashboard to
every member. Members with `settings:manage` create and change team dashboards and choose the
workspace default (one live team dashboard); anyone manages their own.

Widgets are validated against the report catalogue as the writer sees it (the engine's own
`parse_filters` checks the filter values), and each reader gets `unavailable: true` on the
widgets whose report, measure, grouping or filters their role can't see.

Order of answers on a write: the dashboard in this workspace (404), who may change it (403),
archived (409), then the version (412/428).
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.access_policy import AccessPolicy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    UnprocessableError,
    ValidationFailedError,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.permissions import Permission
from app.core.report_constants import ColumnType, ReportKey
from app.core.reports import (
    CATALOGUE,
    PackTerms,
    Report,
    available,
    may_open,
    parse_request,
    report_visibility,
    resolve,
    visible,
)
from app.core.reports import page_of as report_page
from app.core.shipment_constants import SavedViewScope
from app.core.tenancy import TenantContext
from app.models.dashboard import Dashboard
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.dashboard import DashboardDefinitionRepository
from app.repositories.identity import TenantRepository
from app.repositories.view import SavedViewRepository
from app.schemas.dashboards import (
    DashboardCreate,
    DashboardRead,
    DashboardUpdate,
    WidgetKind,
    WidgetRead,
    WidgetWrite,
)
from app.schemas.pagination import Page
from app.services.payments_support import pack_for
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.report_service import pack_terms
from app.services.subject_access import ensure_not_archived

SUBJECT = "dashboard"
# A measure is a column that holds a number.
NUMERIC = frozenset(
    {
        ColumnType.MONEY,
        ColumnType.QUANTITY,
        ColumnType.INTEGER,
        ColumnType.RATE,
        ColumnType.PERCENT,
    }
)


def _details(code: str, index: int, **extra: object) -> dict[str, Any]:
    return {"code": code, "widget_index": index, **extra}


class DashboardService:
    def __init__(
        self,
        ctx: TenantContext,
        dashboards: DashboardDefinitionRepository,
        saved_views: SavedViewRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        permissions: frozenset[Permission],
        policy: AccessPolicy | None = None,
    ) -> None:
        self._ctx = ctx
        self._dashboards = dashboards
        self._views = saved_views
        self._tenants = tenants
        self._audit = audit
        self._events = events
        self._permissions = permissions
        self._policy = policy if policy is not None else AccessPolicy.build(permissions)

    @property
    def _user(self) -> uuid.UUID:
        if self._ctx.actor_id is None:  # pragma: no cover - requests always carry a user
            raise UnauthorizedError("Sign in to continue.")
        return self._ctx.actor_id

    @property
    def _can_manage(self) -> bool:
        return Permission.SETTINGS_MANAGE in self._permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        *,
        scope: SavedViewScope | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[DashboardRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._dashboards.search(
            self._user,
            scope=scope.value if scope else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        terms = await self._terms()
        return Page(items=[self._read(r, terms) for r in rows], next_cursor=next_cursor)

    async def get(self, dashboard_id: uuid.UUID) -> DashboardRead:
        return self._read(await self._visible(dashboard_id), await self._terms())

    # ---------------------------------------------------------------- writes

    async def create(self, data: DashboardCreate) -> DashboardRead:
        team = data.scope is SavedViewScope.TEAM
        if team and not self._can_manage:
            raise PermissionDeniedError(
                copy.DASHBOARDS["team_not_allowed"], details={"code": "team_dashboard_not_allowed"}
            )
        if data.is_default:
            if not self._can_manage:
                raise PermissionDeniedError(
                    copy.DASHBOARDS["default_not_allowed"], details={"code": "default_not_allowed"}
                )
            if not team:
                raise UnprocessableError(
                    copy.DASHBOARDS["default_needs_team"], details={"code": "default_needs_team"}
                )
        terms = await self._terms()
        widgets = await self._widgets(data.widgets, terms, keep_ids=False)
        if data.is_default:
            await self._clear_default()
        dashboard = await self._dashboards.add(
            Dashboard(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                name=data.name,
                description=data.description,
                scope=data.scope.value,
                owner_user_id=None if team else self._user,
                is_default=data.is_default,
                widgets=widgets,
            )
        )
        await self._dashboards.refresh(dashboard)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=dashboard.id,
            summary=copy.DASHBOARDS["audit_created"].format(name=dashboard.name),
            changes=changes_between({}, _fields(dashboard), fields=set(_fields(dashboard))),
        )
        await self._events.append(
            self._ctx,
            type="dashboard.created",
            subject_type=SUBJECT,
            subject_id=dashboard.id,
            payload={"name": dashboard.name, "scope": dashboard.scope},
        )
        return self._read(dashboard, terms)

    async def update(
        self, dashboard_id: uuid.UUID, data: DashboardUpdate, *, expected_version: int
    ) -> DashboardRead:
        dashboard = await self._writable(dashboard_id)
        ensure_not_archived(dashboard.archived_at)
        ensure_version(expected_version, dashboard.version)
        terms = await self._terms()
        sent = data.model_fields_set
        before = _fields(dashboard)
        if "is_default" in sent and data.is_default is not None:
            await self._set_default(dashboard, data.is_default)
        if "name" in sent and data.name is not None:
            dashboard.name = data.name
        if "description" in sent:
            dashboard.description = data.description
        if "widgets" in sent and data.widgets is not None:
            dashboard.widgets = await self._widgets(data.widgets, terms, keep_ids=True)
        diff = changes_between(before, _fields(dashboard), fields=set(before))
        if diff:
            dashboard.version += 1
            dashboard.updated_by = self._ctx.actor_id
            await self._dashboards.flush()
            await self._dashboards.refresh(dashboard)
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=dashboard.id,
                summary=copy.DASHBOARDS["audit_updated"].format(name=dashboard.name),
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="dashboard.updated",
                subject_type=SUBJECT,
                subject_id=dashboard.id,
                payload={"name": dashboard.name, "fields": sorted(diff)},
            )
        return self._read(dashboard, terms)

    async def archive(self, dashboard_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive (ADR 0074). An archived dashboard is no longer the default."""
        dashboard = await self._writable(dashboard_id)
        ensure_not_archived(dashboard.archived_at)
        ensure_version(expected_version, dashboard.version)
        await self._set_archived(dashboard, archived=True)

    async def restore(self, dashboard_id: uuid.UUID, *, expected_version: int) -> DashboardRead:
        dashboard = await self._writable(dashboard_id)
        if dashboard.archived_at is None:
            raise ConflictError(copy.DASHBOARDS["not_archived"])
        ensure_version(expected_version, dashboard.version)
        await self._set_archived(dashboard, archived=False)
        return self._read(dashboard, await self._terms())

    async def _set_archived(self, dashboard: Dashboard, *, archived: bool) -> None:
        before = jsonable(dashboard.archived_at)
        was_default = dashboard.is_default
        dashboard.archived_at = clock.now() if archived else None
        if archived:
            dashboard.is_default = False
        dashboard.version += 1
        dashboard.updated_by = self._ctx.actor_id
        await self._dashboards.flush()
        await self._dashboards.refresh(dashboard)
        changes: dict[str, dict[str, Any]] = {
            "archived_at": {"from": before, "to": jsonable(dashboard.archived_at)}
        }
        if was_default and archived:
            changes["is_default"] = {"from": True, "to": False}
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=dashboard.id,
            summary=copy.DASHBOARDS["audit_archived" if archived else "audit_restored"].format(
                name=dashboard.name
            ),
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="dashboard.archived" if archived else "dashboard.restored",
            subject_type=SUBJECT,
            subject_id=dashboard.id,
            payload={"name": dashboard.name},
        )

    # ---------------------------------------------------------------- access

    async def _visible(self, dashboard_id: uuid.UUID, *, lock: bool = False) -> Dashboard:
        dashboard = await self._dashboards.get_visible(dashboard_id, self._user, lock=lock)
        if dashboard is None:
            raise NotFoundError(
                copy.DASHBOARDS["not_found"], context={"dashboard_id": str(dashboard_id)}
            )
        return dashboard

    async def _writable(self, dashboard_id: uuid.UUID) -> Dashboard:
        """Locked, and the caller's to change: their own, or a team one for an admin."""
        dashboard = await self._visible(dashboard_id, lock=True)
        if dashboard.scope == SavedViewScope.TEAM.value and not self._can_manage:
            raise PermissionDeniedError(
                copy.DASHBOARDS["team_not_allowed"], details={"code": "team_dashboard_not_allowed"}
            )
        return dashboard

    async def _clear_default(self) -> None:
        previous = await self._dashboards.live_default(lock=True)
        if previous is None:
            return
        previous.is_default = False
        previous.version += 1
        previous.updated_by = self._ctx.actor_id
        await self._dashboards.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=previous.id,
            summary=copy.DASHBOARDS["audit_updated"].format(name=previous.name),
            changes={"is_default": {"from": True, "to": False}},
        )
        await self._events.append(
            self._ctx,
            type="dashboard.updated",
            subject_type=SUBJECT,
            subject_id=previous.id,
            payload={"name": previous.name, "fields": ["is_default"]},
        )

    async def _set_default(self, dashboard: Dashboard, value: bool) -> None:
        if value == dashboard.is_default:
            return
        if not self._can_manage:
            raise PermissionDeniedError(
                copy.DASHBOARDS["default_not_allowed"], details={"code": "default_not_allowed"}
            )
        if value:
            if dashboard.scope != SavedViewScope.TEAM.value:
                raise UnprocessableError(
                    copy.DASHBOARDS["default_needs_team"], details={"code": "default_needs_team"}
                )
            await self._clear_default()
        dashboard.is_default = value

    # ---------------------------------------------------------------- widgets

    async def _terms(self) -> PackTerms:
        return pack_terms(pack_for(await self._tenants.get(self._ctx.tenant_id)))

    def _shown(self, report: Report, terms: PackTerms) -> Report:
        """The report as this caller sees it (pack labels, hidden columns removed)."""
        return visible(resolve(report, terms), report_visibility(self._policy, report))

    def _unavailable(self, widget: dict[str, Any], terms: PackTerms) -> bool:
        try:
            report = CATALOGUE[ReportKey(widget["report_key"])]
        except (KeyError, ValueError):
            return True
        if not may_open(report, self._permissions) or not available(report, terms):
            return True
        shown = self._shown(report, terms)
        measure, group_by = widget.get("measure"), widget.get("group_by")
        return (
            (measure is not None and shown.column(measure) is None)
            or (group_by is not None and shown.group(group_by) is None)
            or any(shown.filter(key) is None for key in widget.get("filters", {}))
        )

    def _read(self, dashboard: Dashboard, terms: PackTerms) -> DashboardRead:
        widgets = [
            WidgetRead.model_validate({**w, "unavailable": self._unavailable(w, terms)})
            for w in dashboard.widgets
        ]
        return DashboardRead(
            id=dashboard.id,
            name=dashboard.name,
            description=dashboard.description,
            scope=SavedViewScope(dashboard.scope),
            owner_user_id=dashboard.owner_user_id,
            is_default=dashboard.is_default,
            widgets=widgets,
            created_at=dashboard.created_at,
            updated_at=dashboard.updated_at,
            archived_at=dashboard.archived_at,
            version=dashboard.version,
        )

    async def _widgets(
        self, widgets: builtins.list[WidgetWrite], terms: PackTerms, *, keep_ids: bool
    ) -> builtins.list[dict[str, Any]]:
        stored: builtins.list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, widget in enumerate(widgets):
            row = await self._widget(index, widget, terms)
            widget_id = widget.id if keep_ids and widget.id else str(new_id())
            if widget_id in seen:
                raise self._invalid(index, "duplicate_widget_id", widget_id=widget_id)
            seen.add(widget_id)
            stored.append({"id": widget_id, **row})
        return stored

    @staticmethod
    def _invalid(index: int, problem: str, **fmt: str) -> UnprocessableError:
        return UnprocessableError(
            copy.DASHBOARDS["widget_invalid"].format(
                number=index + 1, problem=copy.DASHBOARDS[problem].format(**fmt)
            ),
            details=_details("widget_invalid", index, reason=problem),
        )

    async def _widget(self, index: int, widget: WidgetWrite, terms: PackTerms) -> dict[str, Any]:
        number = index + 1
        try:
            report = CATALOGUE[ReportKey(widget.report_key)]
        except ValueError:
            report = None
        if report is None or not available(report, terms):
            raise UnprocessableError(
                copy.DASHBOARDS["unknown_report"].format(number=number, report=widget.report_key),
                details=_details("unknown_report", index, report_key=widget.report_key),
            )
        if not may_open(report, self._permissions):
            raise PermissionDeniedError(
                copy.DASHBOARDS["report_not_allowed"].format(report=report.title),
                details=_details("report_not_allowed", index, report_key=widget.report_key),
            )
        shown = self._shown(report, terms)
        kind = widget.kind
        if widget.measure is not None:
            column = shown.column(widget.measure)
            if column is None or column.type not in NUMERIC:
                raise self._invalid(index, "unknown_measure", measure=widget.measure)
        if widget.group_by is not None and shown.group(widget.group_by) is None:
            raise self._invalid(index, "unknown_group", group=widget.group_by)
        if kind is WidgetKind.KPI:
            if widget.measure is None:
                raise self._invalid(index, "kpi_needs_measure")
            if widget.group_by is not None:
                raise self._invalid(index, "group_not_used")
        else:
            if widget.compare is not None:
                raise self._invalid(index, "compare_not_used")
        if kind is WidgetKind.CHART:
            if widget.measure is None or widget.group_by is None or widget.chart_kind is None:
                raise self._invalid(index, "chart_needs_fields")
        elif widget.chart_kind is not None:
            raise self._invalid(index, "chart_kind_not_used")
        try:
            filters = parse_request(shown, widget.filters, None, None).filters_json()
        except ValidationFailedError as exc:
            raise ValidationFailedError(
                exc.message, details={**(exc.details or {}), "widget_index": index}
            ) from exc
        if widget.saved_view_id is not None:
            view = await self._views.get_visible(widget.saved_view_id, self._user)
            if view is None or view.page != report_page(report.key):
                raise UnprocessableError(
                    copy.DASHBOARDS["saved_view_mismatch"].format(
                        number=number, report=report.title
                    ),
                    details=_details("saved_view_mismatch", index),
                )
        return {
            "kind": kind.value,
            "title": widget.title,
            "report_key": report.key.value,
            "saved_view_id": str(widget.saved_view_id) if widget.saved_view_id else None,
            "filters": filters,
            "measure": widget.measure,
            "group_by": widget.group_by,
            "chart_kind": widget.chart_kind.value if widget.chart_kind else None,
            "compare": widget.compare.value if widget.compare else None,
            "size": widget.size.value,
        }


def _fields(dashboard: Dashboard) -> dict[str, Any]:
    """What a dashboard's history shows (field-level, ADR 0075)."""
    return {
        "name": dashboard.name,
        "description": dashboard.description,
        "scope": dashboard.scope,
        "is_default": dashboard.is_default,
        "widgets": dashboard.widgets,
    }
