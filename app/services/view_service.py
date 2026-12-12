"""View preferences (per user and page, falling back to the team default) and saved views.

Preferences are personal: a member reads and writes only their own. The team default and team
saved views are changed only by members who manage workspace settings (admins, owners).

Report pages (`report:<key>`, ADR 0111) keep a report's filters and grouping: they are checked
against the report's catalogue as the writer sees it, and team ones as every member sees it (no
cost or receivable-amount filters or groupings), so a shared view opens for everyone.
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import NotFoundError, PermissionDeniedError, UnauthorizedError
from app.core.http import ensure_version
from app.core.reports import report_of_page
from app.core.shipment_constants import SavedViewScope, ViewLayout, ViewPage
from app.core.tenancy import TenantContext
from app.models.view import SavedView, ViewPreference
from app.repositories.activity import AuditRepository
from app.repositories.view import SavedViewRepository, ViewPreferenceRepository
from app.schemas.view import (
    SavedViewCreate,
    SavedViewRead,
    SavedViewUpdate,
    ViewPreferenceRead,
    ViewPreferenceWrite,
)
from app.services.report_service import ReportService

# What a page looks like before anyone has chosen anything.
DEFAULT_GROUP_BY: dict[ViewPage, str | None] = {
    ViewPage.SHIPMENTS: "phase",
    # Orders group by their status (the orders board calls it "stage").
    ViewPage.ORDERS: "stage",
}


def _read(pref: ViewPreference, source: str) -> ViewPreferenceRead:
    return ViewPreferenceRead.model_validate(
        {
            "page": pref.page,
            "layout": pref.layout,
            "group_by": pref.group_by,
            "filters": pref.filters,
            "show_empty": pref.show_empty,
            "source": source,
            "updated_at": pref.updated_at,
        }
    )


class ViewService:
    def __init__(
        self,
        ctx: TenantContext,
        preferences: ViewPreferenceRepository,
        saved: SavedViewRepository,
        audit: AuditRepository,
        *,
        can_manage_team: bool,
        reports: ReportService | None = None,
    ) -> None:
        self._ctx = ctx
        self._prefs = preferences
        self._saved = saved
        self._audit = audit
        self._can_manage_team = can_manage_team
        self._reports = reports

    async def _check_report(
        self,
        page: ViewPage | str,
        filters: dict[str, Any],
        group_by: str | None,
        *,
        team: bool,
        sort: str | None = None,
        columns: builtins.list[str] | None = None,
    ) -> None:
        key = report_of_page(str(page.value if isinstance(page, ViewPage) else page))
        if key is None:
            return
        if self._reports is None:  # pragma: no cover - wiring error
            raise RuntimeError("the report service is not wired")
        await self._reports.check_view(
            key, filters=filters, group_by=group_by, shared=team, sort=sort, columns=columns
        )

    @property
    def _user(self) -> uuid.UUID:
        if self._ctx.actor_id is None:  # pragma: no cover - requests always carry a user
            raise UnauthorizedError("Sign in to continue.")
        return self._ctx.actor_id

    def _require_team_manager(self) -> None:
        if not self._can_manage_team:
            raise PermissionDeniedError(copy.SHIPMENT["team_view_permission"])

    # ---------------------------------------------------------------- preferences

    async def get_preference(self, page: ViewPage) -> ViewPreferenceRead:
        mine = await self._prefs.for_user(self._user, page.value)
        if mine is not None:
            return _read(mine, "user")
        return await self.get_team_default(page)

    async def put_preference(self, page: ViewPage, data: ViewPreferenceWrite) -> ViewPreferenceRead:
        await self._check_report(page, data.filters, data.group_by, team=False)
        pref = await self._prefs.for_user(self._user, page.value, lock=True)
        pref = await self._write(pref, page, data, user_id=self._user)
        return _read(pref, "user")

    async def reset_preference(self, page: ViewPage) -> ViewPreferenceRead:
        """Forget the user's own settings: the team default (or built-in default) applies."""
        pref = await self._prefs.for_user(self._user, page.value, lock=True)
        if pref is not None:
            await self._prefs.delete(pref)
        return await self.get_team_default(page)

    async def get_team_default(self, page: ViewPage) -> ViewPreferenceRead:
        team = await self._prefs.team_default(page.value)
        if team is not None:
            return _read(team, "team")
        return ViewPreferenceRead(
            page=page,
            layout=ViewLayout.LIST,
            group_by=DEFAULT_GROUP_BY.get(page),
            filters={},
            show_empty=False,
            source="default",
        )

    async def put_team_default(
        self, page: ViewPage, data: ViewPreferenceWrite
    ) -> ViewPreferenceRead:
        self._require_team_manager()
        await self._check_report(page, data.filters, data.group_by, team=True)
        pref = await self._prefs.team_default(page.value, lock=True)
        pref = await self._write(pref, page, data, user_id=None)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="view_preference",
            subject_id=pref.id,
            summary=f"Team default view for {page.value}",
        )
        return _read(pref, "team")

    async def _write(
        self,
        pref: ViewPreference | None,
        page: ViewPage,
        data: ViewPreferenceWrite,
        *,
        user_id: uuid.UUID | None,
    ) -> ViewPreference:
        values = data.model_dump(mode="json")
        if pref is None:
            return await self._prefs.add(
                ViewPreference(
                    tenant_id=self._ctx.tenant_id,
                    user_id=user_id,
                    page=page.value,
                    updated_by=self._ctx.actor_id,
                    **values,
                )
            )
        for key, value in values.items():
            setattr(pref, key, value)
        pref.updated_by = self._ctx.actor_id
        await self._prefs.flush()
        await self._prefs.refresh(pref)
        return pref

    # ---------------------------------------------------------------- saved views

    async def list_saved(self, page: ViewPage | None) -> builtins.list[SavedViewRead]:
        views = await self._saved.visible_to(self._user, page.value if page else None)
        return [SavedViewRead.model_validate(v) for v in views]

    async def get_saved(self, view_id: uuid.UUID) -> SavedViewRead:
        return SavedViewRead.model_validate(await self._visible(view_id))

    async def create_saved(self, data: SavedViewCreate) -> SavedViewRead:
        team = data.scope is SavedViewScope.TEAM
        if team:
            self._require_team_manager()
        await self._check_report(
            data.page, data.filters, data.group_by, team=team, sort=data.sort, columns=data.columns
        )
        view = await self._saved.add(
            SavedView(
                tenant_id=self._ctx.tenant_id,
                owner_user_id=None if team else self._user,
                created_by=self._ctx.actor_id,
                **data.model_dump(mode="json"),
            )
        )
        await self._saved.refresh(view)
        if team:
            await self._audit_team(view, AuditAction.CREATE, changes_between({}, _fields(view)))
        return SavedViewRead.model_validate(view)

    async def update_saved(
        self, view_id: uuid.UUID, data: SavedViewUpdate, *, expected_version: int
    ) -> SavedViewRead:
        view = await self._writable(view_id)
        ensure_version(expected_version, view.version)
        changes = data.model_dump(mode="json", exclude_unset=True)
        await self._check_report(
            view.page,
            changes.get("filters", view.filters),
            changes.get("group_by", view.group_by),
            team=view.scope == SavedViewScope.TEAM.value,
            sort=changes.get("sort", view.sort),
            columns=changes.get("columns", view.columns),
        )
        before = _fields(view)
        for key, value in changes.items():
            setattr(view, key, value)
        view.version += 1
        await self._saved.flush()
        await self._saved.refresh(view)
        if view.scope == SavedViewScope.TEAM.value:
            await self._audit_team(view, AuditAction.UPDATE, changes_between(before, _fields(view)))
        return SavedViewRead.model_validate(view)

    async def delete_saved(self, view_id: uuid.UUID, *, expected_version: int) -> None:
        view = await self._writable(view_id)
        ensure_version(expected_version, view.version)
        view.archived_at = clock.now()
        view.version += 1
        await self._saved.flush()
        if view.scope == SavedViewScope.TEAM.value:
            await self._audit_team(
                view,
                AuditAction.ARCHIVE,
                {"archived_at": {"from": None, "to": view.archived_at.isoformat()}},
            )

    async def _visible(self, view_id: uuid.UUID, *, lock: bool = False) -> SavedView:
        view = await self._saved.get_visible(view_id, self._user, lock=lock)
        if view is None:
            raise NotFoundError(copy.SHIPMENT["view_not_found"])
        return view

    async def _writable(self, view_id: uuid.UUID) -> SavedView:
        view = await self._visible(view_id, lock=True)
        if view.scope == SavedViewScope.TEAM.value:
            self._require_team_manager()
        return view

    async def _audit_team(
        self, view: SavedView, action: AuditAction, changes: dict[str, dict[str, Any]]
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type="saved_view",
            subject_id=view.id,
            summary=f"Team view “{view.name}”",
            changes=changes,
        )


def _fields(view: SavedView) -> dict[str, Any]:
    """What a team view's history shows (field-level, ADR 0075)."""
    return {
        "name": view.name,
        "layout": view.layout,
        "group_by": view.group_by,
        "filters": view.filters,
        "show_empty": view.show_empty,
        "sort": view.sort,
        "columns": view.columns,
        "display": view.display,
    }
