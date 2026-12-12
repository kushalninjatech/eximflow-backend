"""Holiday overrides of a workspace (#35): add or remove a holiday per country, read the
holidays a screen shows, and answer "N business days from" with the same calendar the server
uses for every deadline."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.calendar import HolidayOverride, HolidayOverrideKind
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.calendar import HolidayOverrideRepository
from app.schemas.calendar import (
    BusinessDay,
    HolidayItem,
    HolidayList,
    HolidayOverrideCreate,
    HolidayOverrideItem,
    HolidayOverrideRead,
)
from app.services.calendars import calendar_for
from app.services.calendars.workspace import WorkspaceCalendars, applies, subdivision_suffix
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


def _canonical_subdivision(country: str, subdivision: str | None) -> str | None:
    """One stored form, `GB-NIR`, so the unique slot cannot be sidestepped with `NIR`. Only a
    region the country's pack calendar uses is accepted: any other would never apply."""
    if subdivision is None:
        return None
    raw = subdivision.strip().upper()
    prefix, _, suffix = raw.rpartition("-")
    known = {
        subdivision_suffix(c.holiday_subdivision)
        for c in get_pack(country).calendar
        if c.holiday_subdivision
    }
    if (prefix and prefix != country) or not suffix or suffix not in known:
        raise UnprocessableError(
            copy.HOLIDAY_OVERRIDES["subdivision_unknown"].format(
                country=country, subdivision=subdivision
            ),
            details={"code": "subdivision_unknown"},
        )
    return f"{country}-{suffix}"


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
        subdivision = _canonical_subdivision(country, data.subdivision)
        exists = ConflictError(
            copy.HOLIDAY_OVERRIDES["exists"].format(day=data.day.isoformat(), country=country),
            details={"code": "holiday_override_exists"},
        )
        if await self._overrides.find_live(country, subdivision, data.day) is not None:
            raise exists
        row = await self._overrides.add_live(self._new(country, subdivision, data))
        if row is None:  # two requests raced for the same slot
            raise exists
        key = "added" if data.kind is HolidayOverrideKind.ADD else "removed"
        await self._log(row, AuditAction.CREATE, key, "created")
        return HolidayOverrideRead.model_validate(row)

    def _new(
        self, country: str, subdivision: str | None, data: HolidayOverrideCreate
    ) -> HolidayOverride:
        return HolidayOverride(
            tenant_id=self._ctx.tenant_id,
            country=country,
            subdivision=subdivision,
            day=data.day,
            kind=data.kind.value,
            reason=data.reason,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )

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
        live = await self._overrides.live_for(code, start=first, end=last)
        mine: dict[date, list[HolidayOverride]] = defaultdict(list)
        for r in live:
            if applies(r.subdivision, base):
                mine[r.day].append(r)
        items: list[HolidayItem] = []

        def listed_name(day: date) -> str | None:
            # A day the pack makes a working day is not a holiday, whatever the package says
            return None if day in base.pack_working_days else base.holiday_name(day)

        day = first
        while day <= last:
            name = listed_name(day)
            here = mine.get(day, [])
            removal = next((r for r in here if r.kind == HolidayOverrideKind.REMOVE), None)
            if name is not None:
                items.append(
                    HolidayItem(
                        day=day,
                        name=name,
                        source="workspace" if removal else "library",
                        kind=HolidayOverrideKind.REMOVE if removal else None,
                        override_id=removal.id if removal else None,
                    )
                )
            items.extend(
                HolidayItem(
                    day=day,
                    name=r.reason,
                    source="workspace",
                    kind=HolidayOverrideKind.ADD,
                    override_id=r.id,
                )
                for r in here
                if r.kind == HolidayOverrideKind.ADD
            )
            day += timedelta(days=1)
        overrides = [
            HolidayOverrideItem(
                override_id=r.id,
                day=r.day,
                kind=HolidayOverrideKind(r.kind),
                subdivision=r.subdivision,
                reason=r.reason,
                effective=applies(r.subdivision, base)
                and (listed_name(r.day) is None) == (r.kind == HolidayOverrideKind.ADD),
            )
            for r in live
        ]
        return HolidayList(
            country=code,
            year=year,
            calendar_known=base.calendar_known,
            items=items,
            overrides=overrides,
        )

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
