"""Human reference numbers per tenant (EXP-0418, PI/26-27/088). Concurrency-safe: `next()` locks
the series row, so two shipments created at once never get the same number."""

from __future__ import annotations

import builtins
import uuid

from app.core import clock, copy
from app.core.constants import AuditAction, NumberingReset
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.numbering import DEFAULT_SERIES, period_label, render
from app.core.tenancy import TenantContext
from app.models.numbering import NumberingSeries
from app.repositories.activity import AuditRepository
from app.repositories.numbering import NumberingRepository
from app.schemas.activity import NumberingSeriesRead, NumberingSeriesWrite, NumberPreview


class NumberingService:
    def __init__(
        self,
        ctx: TenantContext,
        series: NumberingRepository,
        audit: AuditRepository,
        *,
        fiscal_year_start_month: int,
    ) -> None:
        self._ctx = ctx
        self._series = series
        self._audit = audit
        self._fy_start = fiscal_year_start_month

    async def next(self, key: str, *, entity_id: uuid.UUID | None = None) -> str:
        """Allocate the next number. Call inside the transaction that creates the record.

        `entity_id`: the legal entity of the record being numbered (default: the caller's chosen
        entity). Its own series for `key` is used when it has one, else the workspace series
        (ADR 0130 §4)."""
        series = None
        entity = entity_id or self._ctx.entity_id
        if entity is not None:
            series = await self._series.get_by_key(key, lock=True, entity_id=entity)
        if series is None:
            series = await self._series.get_by_key(key, lock=True)
        if series is None:
            series = await self._create_default(key)
        today = clock.now().date()
        label = period_label(NumberingReset(series.reset), today, self._fy_start)
        if label != series.period_label:
            series.period_label = label
            series.next_value = 1
        number = render(series.template, series.next_value, today, self._fy_start)
        series.next_value += 1
        await self._series.flush()
        return number

    async def preview(self, key: str) -> NumberPreview:
        series = await self._series.get_by_key(key)
        template, reset, next_value, current = (
            (series.template, NumberingReset(series.reset), series.next_value, series.period_label)
            if series is not None
            else (*self._default_for(key), 1, None)
        )
        today = clock.now().date()
        label = period_label(reset, today, self._fy_start)
        seq = 1 if label != current else next_value
        return NumberPreview(key=key, next_number=render(template, seq, today, self._fy_start))

    async def list(self) -> builtins.list[NumberingSeriesRead]:
        existing = {s.key: s for s in await self._series.all()}
        for key in DEFAULT_SERIES:
            if key not in existing:
                existing[key] = await self._create_default(key)
        return [NumberingSeriesRead.model_validate(existing[k]) for k in sorted(existing)]

    async def list_for_entity(self, entity_id: uuid.UUID) -> builtins.list[NumberingSeriesRead]:
        """An entity's own series (keys without one use the workspace series)."""
        return [
            NumberingSeriesRead.model_validate(s)
            for s in await self._series.all(entity_id=entity_id)
        ]

    async def upsert(
        self,
        key: str,
        data: NumberingSeriesWrite,
        *,
        expected_version: int | None,
        entity_id: uuid.UUID | None = None,
    ) -> NumberingSeriesRead:
        """Set the workspace series of `key`, or with `entity_id` that entity's own one. An
        entity's template must differ from every other series of the key: references stay
        unique across the workspace (lookup, ADR 0075)."""
        if entity_id is not None:
            self._default_for(key)
            taken = [
                s
                for s in await self._series.with_template(key, data.template)
                if s.entity_id != entity_id
            ]
            if taken:
                raise ConflictError(
                    copy.ENTITIES["numbering_template_taken"].format(key=key),
                    details={"code": "numbering_template_taken", "key": key},
                )
        series = await self._series.get_by_key(key, lock=True, entity_id=entity_id)
        before = (
            {"template": series.template, "reset": series.reset, "next_value": series.next_value}
            if series is not None
            else {}
        )
        if series is None:
            series = await self._series.add(
                NumberingSeries(
                    tenant_id=self._ctx.tenant_id,
                    key=key,
                    template=data.template,
                    reset=data.reset.value,
                    next_value=data.next_value or 1,
                    entity_id=entity_id,
                )
            )
        else:
            if expected_version is not None:
                ensure_version(expected_version, series.version)
            series.template = data.template
            if series.reset != data.reset.value:
                series.reset = data.reset.value
                series.period_label = None
            if data.next_value is not None:
                series.next_value = data.next_value
            series.version += 1
        await self._series.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="numbering_series",
            subject_id=series.id,
            summary=f"Numbering for {key}: {data.template}"
            + (f" (entity {entity_id})" if entity_id is not None else ""),
            changes=changes_between(
                before,
                {
                    "template": series.template,
                    "reset": series.reset,
                    "next_value": series.next_value,
                },
            ),
        )
        return NumberingSeriesRead.model_validate(series)

    async def ensure_defaults(self) -> None:
        for key in DEFAULT_SERIES:
            if await self._series.get_by_key(key) is None:
                await self._create_default(key)

    def _default_for(self, key: str) -> tuple[str, NumberingReset]:
        if key not in DEFAULT_SERIES:
            raise NotFoundError(f"No numbering series named {key}.")
        return DEFAULT_SERIES[key]

    async def _create_default(self, key: str) -> NumberingSeries:
        template, reset = self._default_for(key)
        return await self._series.add(
            NumberingSeries(
                tenant_id=self._ctx.tenant_id, key=key, template=template, reset=reset.value
            )
        )
