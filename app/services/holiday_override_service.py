"""Holiday overrides of a workspace (#35): add or remove a holiday per country, read the
holidays a screen shows, and answer "N business days from" with the same calendar the server
uses for every deadline."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.calendar import HolidayOverride, HolidayOverrideKind
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.calendar import HolidayOverrideRepository
from app.schemas.calendar import (
    BusinessDay,
    HolidayItem,
    HolidayList,
    HolidayOverrideCreate,
    HolidayOverrideRead,
)
from app.services.calendars import calendar_for
from app.services.calendars.workspace import WorkspaceCalendars, applies
from app.validators.iso import is_country

SUBJECT = "holiday_override"
MAX_BUSINESS_DAYS = 3660


def _clean_country(country: str) -> str:
    code = country.strip().upper()
    if not is_country(code):
        raise UnprocessableError(
            copy.HOLIDAY_OVERRIDES["country_unknown"].format(country=country.strip()),
            details={"code": "country_unknown"},
        )
    return code


class HolidayOverrideService:
    def __init__(
        self,
        ctx: TenantContext,
        overrides: HolidayOverrideRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._overrides = overrides
        self._audit = audit
        self._events = events

    async def create(self, data: HolidayOverrideCreate) -> HolidayOverrideRead:
        country = _clean_country(data.country)
        if await self._overrides.find_live(country, data.subdivision, data.day) is not None:
            raise ConflictError(
                copy.HOLIDAY_OVERRIDES["exists"].format(day=data.day.isoformat(), country=country),
                details={"code": "holiday_override_exists"},
            )
        row = await self._overrides.add(
            HolidayOverride(
                tenant_id=self._ctx.tenant_id,
                country=country,
                subdivision=data.subdivision,
                day=data.day,
                kind=data.kind.value,
                reason=data.reason,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        key = "added" if data.kind is HolidayOverrideKind.ADD else "removed"
        await self._log(row, AuditAction.CREATE, key, "created")
        return HolidayOverrideRead.model_validate(row)

    async def archive(self, override_id: uuid.UUID) -> None:
        row = await self._overrides.get_live(override_id, lock=True)
        if row is None:
            raise NotFoundError(copy.HOLIDAY_OVERRIDES["not_found"])
        row.archived_at = clock.now()
        row.updated_by = self._ctx.actor_id
        await self._overrides.flush()
        await self._log(row, AuditAction.ARCHIVE, "archived", "archived")

    async def holidays(self, country: str, year: int) -> HolidayList:
        code = _clean_country(country)
        first, last = date(year, 1, 1), date(year, 12, 31)
        base = calendar_for(code, first)
        rows = [
            r
            for r in await self._overrides.live_for(code, start=first, end=last)
            if applies(r.subdivision, base)
        ]
        by_day = {r.day: r for r in rows}
        items: list[HolidayItem] = []
        day = first
        while day <= last:
            name = base.holiday_name(day)
            override = by_day.get(day)
            if name is not None:
                removed = override is not None and override.kind == HolidayOverrideKind.REMOVE
                items.append(
                    HolidayItem(
                        day=day,
                        name=name,
                        source="workspace" if removed else "library",
                        kind=HolidayOverrideKind.REMOVE if removed else None,
                        override_id=override.id if removed and override else None,
                    )
                )
            if override is not None and override.kind == HolidayOverrideKind.ADD:
                items.append(
                    HolidayItem(
                        day=day,
                        name=override.reason,
                        source="workspace",
                        kind=HolidayOverrideKind.ADD,
                        override_id=override.id,
                    )
                )
            day += timedelta(days=1)
        return HolidayList(country=code, year=year, calendar_known=base.calendar_known, items=items)

    async def business_days(self, country: str, start: date, days: int) -> BusinessDay:
        code = _clean_country(country)
        calendar = await WorkspaceCalendars(self._overrides).for_country(code, start)
        return BusinessDay(
            date=calendar.add_business_days(start, days), calendar_known=calendar.calendar_known
        )

    async def _log(self, row: HolidayOverride, action: AuditAction, key: str, event: str) -> None:
        payload: dict[str, Any] = {
            "country": row.country,
            "subdivision": row.subdivision,
            "day": row.day.isoformat(),
            "kind": row.kind,
        }
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=copy.HOLIDAY_OVERRIDES[key].format(
                day=row.day.isoformat(), country=row.country
            ),
            changes=payload,
        )
        await self._events.append(
            self._ctx,
            type=f"calendar.holiday_override.{event}",
            subject_type=SUBJECT,
            subject_id=row.id,
            payload=payload,
        )
