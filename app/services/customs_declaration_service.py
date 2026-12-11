"""Customs declarations (ADR 0098; CUS-01/04/05): a generic record validated by the country pack,
with the events customs and the carrier record (IN: LEO, EGM, out of charge).

We record what was filed and what happened; nothing is filed with a government system from here
(hard rule 9). Filing and clearance are facts for the shipment's regulatory track (ADR 0101): every
change that could move it asks the coordinator to derive again.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal, Protocol

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.customs_constants import (
    CLEARED_DECLARATION_STATUSES,
    CustomsDeclarationStatus,
    CustomsEffect,
)
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.shipment_constants import TERMINAL_STATUSES
from app.core.tenancy import TenantContext
from app.models.customs import (
    CustomsDeclaration,
    CustomsDeclarationEvent,
    CustomsDeclarationLine,
)
from app.packs.base import CountryPack, DeclarationType
from app.packs.customs import (
    DUTY_DATA_KEYS,
    DUTY_LINE_KEYS,
    DeclarationInput,
    DeclarationIssue,
    FieldSpec,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    schema_for,
    split_duty_inputs,
    validate_declaration,
)
from app.packs.facts import ValueBasis
from app.packs.registry import declarations_of, get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.customs import (
    CustomsDeclarationEventRepository,
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsLookupRepository,
    DeclarationFilters,
    ShipmentFacts,
)
from app.schemas.customs import (
    DeclarationCreate,
    DeclarationEventIn,
    DeclarationEventRead,
    DeclarationLineIn,
    DeclarationLineRead,
    DeclarationRead,
    DeclarationTransitionIn,
    DeclarationTypeRead,
    DeclarationUpdate,
    DutyAdditionIn,
    DutyAdditionRead,
    DutyInputsRead,
    EventKindRead,
    FieldChoiceRead,
    FieldSpecRead,
    IssueRead,
    LevyInputRead,
)
from app.schemas.pagination import Page
from app.services.import_side.duties import additions_needed
from app.validators.arithmetic import round_money

SUBJECT = "customs_declaration"
# An event dated after today (UTC) by more than this is refused: clocks and time zones differ.
FUTURE_TOLERANCE = timedelta(days=1)
_GENERIC_FIELDS = (
    "number",
    "declaration_date",
    "customs_office",
    "value_basis",
    "currency",
    "value",
    "exchange_rate",
    "base_value",
    "notes",
)


class ShipmentFactsHook(Protocol):
    """`TrackSignals`: tells the coordinator the shipment's facts changed (ADR 0072)."""

    async def facts_changed(self, shipment_id: uuid.UUID | None) -> None: ...


# --- #116 export-control checks at filing (ADR 0284)
class ExportControlFilingCheck(Protocol):
    """Raises 409 `export_control_unresolved` while a line of the shipment may not be exported."""

    async def ensure_shipment_clear(self, shipment_id: uuid.UUID) -> None: ...


# --- end #116


class CustomsDeclarationService:
    def __init__(
        self,
        ctx: TenantContext,
        declarations: CustomsDeclarationRepository,
        lines: CustomsDeclarationLineRepository,
        events: CustomsDeclarationEventRepository,
        lookup: CustomsLookupRepository,
        audit: AuditRepository,
        domain_events: EventRepository,
        shipment_facts: ShipmentFactsHook | None = None,
        export_control: ExportControlFilingCheck | None = None,  # --- #116
    ) -> None:
        self._ctx = ctx
        self._declarations = declarations
        self._lines = lines
        self._events = events
        self._lookup = lookup
        self._audit = audit
        self._domain = domain_events
        self._shipment_facts = shipment_facts
        self._export_control = export_control  # --- #116

    # ---------------------------------------------------------------- pack schema

    async def types(
        self, country: str | None, direction: TradeDirection | None
    ) -> list[DeclarationTypeRead]:
        code = country or await self._lookup.tenant_country(self._ctx.tenant_id) or "_global"
        pack = get_pack(code)
        base = await self._base_currency(pack, code)
        out: list[DeclarationTypeRead] = []
        for dtype in declarations_of(pack, direction):
            schema = schema_for(dtype)
            out.append(
                DeclarationTypeRead(
                    country=code,
                    code=dtype.code,
                    name=dtype.name,
                    direction=dtype.direction,
                    system=dtype.system,
                    base_currency=base,
                    number_label=schema.number_label,
                    number_hint=schema.number_hint,
                    office_label=schema.office_label,
                    office_hint=schema.office_hint,
                    value_basis=schema.value_basis,
                    value_basis_label=schema.value_basis_label,
                    fields=[_field(f) for f in schema.fields],
                    line_fields=[_field(f) for f in schema.line_fields],
                    events=[
                        EventKindRead(
                            code=e.code,
                            name=e.name,
                            effect=e.effect,
                            ref_label=e.ref_label,
                            ref_required=e.ref_required,
                        )
                        for e in schema.events
                    ],
                    notes=list(schema.notes),
                    duty_inputs=_duty_inputs_read(pack, dtype),  # --- #971
                )
            )
        return out

    # ---------------------------------------------------------------- reads

    async def list_declarations(
        self,
        *,
        type_code: str | None = None,
        status: CustomsDeclarationStatus | None = None,
        shipment_id: uuid.UUID | None = None,
        country: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[DeclarationRead]:
        filters = DeclarationFilters(
            type_code=type_code,
            status=status.value if status is not None else None,
            shipment_id=shipment_id,
            country=country,
        )
        rows, next_cursor = await self._declarations.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, declaration_id: uuid.UUID) -> DeclarationRead:
        return (await self._reads([await self._require(declaration_id)]))[0]

    # ---------------------------------------------------------------- writes

    async def create(self, data: DeclarationCreate) -> DeclarationRead:
        shipment = await self._shipment(data.shipment_id)
        direction = TradeDirection(shipment.trade_direction)
        country = data.country or await self._default_country(shipment, direction)
        pack = get_pack(country)
        dtype = self._type(pack, country, data.type_code)
        if dtype.direction is not direction:
            raise UnprocessableError(
                copy.CUSTOMS["declaration_direction"].format(
                    name=dtype.name, direction=shipment.trade_direction
                ),
                details={"code": "declaration_direction", "direction": shipment.trade_direction},
            )
        await self._check_products(data.lines)
        base_currency = await self._base_currency(pack, country)
        values = self._computed(data.model_dump(include=set(_GENERIC_FIELDS)), base_currency)
        values["value_basis"] = values.get("value_basis") or schema_for(dtype).value_basis
        lines = _numbered(data.lines)
        raw_data = {**data.data, **_addition_data(data)}  # --- #971
        clean, line_data, warnings = self._validate(
            pack, dtype, direction, values, base_currency, raw_data, lines
        )
        await self._check_number(country, dtype.code, values, exclude=None)
        status = _status_for(values)
        await self._export_control_at_filing(shipment.id, direction, None, status)  # --- #116
        now = clock.now()
        declaration = await self._declarations.add(
            CustomsDeclaration(
                tenant_id=self._ctx.tenant_id,
                shipment_id=shipment.id,
                country=country,
                type_code=dtype.code,
                trade_direction=direction.value,
                status=status.value,
                status_since=now,
                base_currency=base_currency,
                data=clean,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        await self._lines.replace(declaration.id, self._line_rows(declaration, lines, line_data))
        label = _label(dtype, declaration)
        await self._log(
            declaration,
            AuditAction.CREATE,
            copy.CUSTOMS["declaration_added"].format(label=label, ref=shipment.ref),
            "customs_declaration.created",
            payload={"status": status.value},
        )
        if status is CustomsDeclarationStatus.FILED:
            await self._facts_changed(shipment.id)
        return await self._read_one(declaration, warnings)

    async def update(
        self, declaration_id: uuid.UUID, data: DeclarationUpdate, *, expected_version: int
    ) -> DeclarationRead:
        declaration = await self._require(declaration_id, lock=True)
        self._ensure_open(declaration)
        ensure_version(expected_version, declaration.version)
        shipment = await self._shipment(declaration.shipment_id)
        pack = get_pack(declaration.country)
        dtype = self._type(pack, declaration.country, declaration.type_code)
        sent = data.model_fields_set
        current = {f: getattr(declaration, f) for f in _GENERIC_FIELDS}
        updates = data.model_dump(include=sent & set(_GENERIC_FIELDS))
        cleared = declaration.status in {s.value for s in CLEARED_DECLARATION_STATUSES}
        identity = {"number", "declaration_date"} & set(updates)
        if cleared and any(updates[f] != current[f] for f in identity):
            raise ConflictError(
                copy.CUSTOMS["declaration_cleared"], details={"code": "declaration_cleared"}
            )
        values = self._computed({**current, **updates}, declaration.base_currency)
        merged_data: dict[str, Any] = dict(declaration.data)
        if "data" in sent:
            for key, value in data.data.items():
                if value is None:
                    merged_data.pop(key, None)
                else:
                    merged_data[key] = value
        for key in DUTY_DATA_KEYS:  # --- #971 freight / insurance: sent → set, null → removed
            if key in sent:
                addition = getattr(data, key)
                if addition is None:
                    merged_data.pop(key, None)
                else:
                    merged_data[key] = _stored_addition(addition)
        existing_lines = (await self._lines.for_declarations([declaration.id]))[declaration.id]
        if data.lines is not None:
            await self._check_products(data.lines)
            lines = _numbered(data.lines)
        else:
            lines = [_line_in(row) for row in existing_lines]
        clean, line_data, warnings = self._validate(
            pack,
            dtype,
            TradeDirection(declaration.trade_direction),
            values,
            declaration.base_currency,
            merged_data,
            lines,
        )
        await self._check_number(
            declaration.country, declaration.type_code, values, exclude=declaration.id
        )
        if not cleared:  # --- #116 filing re-runs the export-control checks
            await self._export_control_at_filing(
                shipment.id, dtype.direction, declaration.status, _status_for(values)
            )
        before = (await self._reads([declaration]))[0].model_dump(mode="json")
        previous_status = declaration.status
        for field, value in values.items():
            setattr(declaration, field, value)
        declaration.data = clean
        if not cleared:
            status = _status_for(values)
            if status.value != declaration.status:
                declaration.status = status.value
                declaration.status_since = clock.now()
        if data.lines is not None:
            await self._lines.replace(
                declaration.id, self._line_rows(declaration, lines, line_data)
            )
        declaration.version += 1
        declaration.updated_by = self._ctx.actor_id
        await self._declarations.flush()
        read = await self._read_one(declaration, warnings)
        after = read.model_dump(mode="json")
        changes = changes_between(
            before,
            after,
            fields=[
                *values,
                "data",
                *DUTY_DATA_KEYS,  # --- #971
                "status",
                *(["lines"] if data.lines else []),
            ],
        )
        await self._log(
            declaration,
            AuditAction.UPDATE,
            copy.CUSTOMS["declaration_updated"].format(
                label=_label(dtype, declaration), ref=shipment.ref
            ),
            "customs_declaration.updated",
            changes=changes or None,
            payload={"status": declaration.status},
        )
        if declaration.status != previous_status:
            await self._facts_changed(declaration.shipment_id)
        return read

    async def add_event(
        self, declaration_id: uuid.UUID, data: DeclarationEventIn
    ) -> DeclarationRead:
        declaration = await self._require(declaration_id, lock=True)
        self._ensure_open(declaration)
        if declaration.status == CustomsDeclarationStatus.DRAFT.value:
            raise ConflictError(
                copy.CUSTOMS["declaration_not_filed"], details={"code": "declaration_not_filed"}
            )
        pack = get_pack(declaration.country)
        dtype = self._type(pack, declaration.country, declaration.type_code)
        schema = schema_for(dtype)
        kind = schema.event(data.kind)
        if kind is None:
            raise UnprocessableError(
                copy.CUSTOMS["event_kind_unknown"].format(kind=data.kind, name=dtype.name),
                details={
                    "code": "event_kind_unknown",
                    "allowed": [e.code for e in schema.events],
                },
            )
        if kind.ref_required and not data.ref:
            raise UnprocessableError(
                copy.CUSTOMS["event_ref_required"].format(label=kind.ref_label or "reference"),
                details={"code": "event_ref_required"},
            )
        self._check_event_date(declaration, data.date, kind.effect)
        cleared = declaration.status in {s.value for s in CLEARED_DECLARATION_STATUSES}
        if kind.effect is CustomsEffect.CLEARED and cleared:
            raise ConflictError(
                copy.CUSTOMS["already_cleared"], details={"code": "already_cleared"}
            )
        if kind.effect is CustomsEffect.EXITED:
            if not cleared:
                raise ConflictError(copy.CUSTOMS["not_cleared"], details={"code": "not_cleared"})
            if declaration.exited_on is not None:
                raise ConflictError(
                    copy.CUSTOMS["already_exited"], details={"code": "already_exited"}
                )
        event = await self._events.add(
            CustomsDeclarationEvent(
                tenant_id=self._ctx.tenant_id,
                declaration_id=declaration.id,
                kind=kind.code,
                effect=kind.effect.value,
                occurred_on=data.date,
                ref=data.ref,
                note=data.note,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        before = declaration.status
        if kind.effect is CustomsEffect.CLEARED:
            declaration.status = CustomsDeclarationStatus.CLEARED.value
            declaration.cleared_on = data.date
        elif kind.effect is CustomsEffect.EXITED:
            declaration.status = CustomsDeclarationStatus.COMPLETED.value
            declaration.exited_on = data.date
            declaration.exit_ref = data.ref
        if declaration.status != before:
            declaration.status_since = clock.now()
        declaration.version += 1
        declaration.updated_by = self._ctx.actor_id
        await self._declarations.flush()
        shipment = await self._shipment(declaration.shipment_id, write=False)
        await self._log(
            declaration,
            AuditAction.UPDATE,
            copy.CUSTOMS["event_recorded"].format(
                event=kind.name, label=_label(dtype, declaration), ref=shipment.ref
            ),
            "customs_declaration.event_recorded",
            changes={"status": {"from": before, "to": declaration.status}}
            if declaration.status != before
            else None,
            payload={
                "event_id": str(event.id),
                "kind": kind.code,
                "effect": kind.effect.value,
                "occurred_on": data.date.isoformat(),
                "status": declaration.status,
            },
        )
        if declaration.status != before:
            await self._facts_changed(declaration.shipment_id)
        return await self._read_one(declaration)

    async def transition(
        self,
        declaration_id: uuid.UUID,
        data: DeclarationTransitionIn,
        *,
        expected_version: int,
    ) -> DeclarationRead:
        declaration = await self._require(declaration_id, lock=True)
        self._ensure_open(declaration)
        ensure_version(expected_version, declaration.version)
        if declaration.status in {s.value for s in CLEARED_DECLARATION_STATUSES}:
            raise ConflictError(
                copy.CUSTOMS["cancel_after_clearance"],
                details={"code": "declaration_cleared"},
            )
        before = declaration.status
        declaration.status = CustomsDeclarationStatus.CANCELLED.value
        declaration.status_since = clock.now()
        declaration.cancel_reason = data.reason
        declaration.version += 1
        declaration.updated_by = self._ctx.actor_id
        await self._declarations.flush()
        dtype = self._type(
            get_pack(declaration.country), declaration.country, declaration.type_code
        )
        await self._log(
            declaration,
            AuditAction.UPDATE,
            copy.CUSTOMS["declaration_cancelled"].format(
                label=_label(dtype, declaration), reason=data.reason
            ),
            "customs_declaration.cancelled",
            changes={
                "status": {"from": before, "to": declaration.status},
                "cancel_reason": {"from": None, "to": data.reason},
            },
            payload={"reason": data.reason},
        )
        await self._facts_changed(declaration.shipment_id)
        return await self._read_one(declaration)

    # ---------------------------------------------------------------- helpers

    async def _require(
        self, declaration_id: uuid.UUID, *, lock: bool = False
    ) -> CustomsDeclaration:
        row = await (
            self._declarations.locked(declaration_id)
            if lock
            else self._declarations.get(declaration_id)
        )
        if row is None:
            raise NotFoundError(
                copy.CUSTOMS["declaration_not_found"],
                context={"declaration_id": str(declaration_id)},
            )
        return row

    @staticmethod
    def _ensure_open(declaration: CustomsDeclaration) -> None:
        if declaration.status == CustomsDeclarationStatus.CANCELLED.value:
            raise ConflictError(
                copy.CUSTOMS["declaration_cancelled_closed"],
                details={"code": "declaration_cancelled"},
            )

    async def _shipment(self, shipment_id: uuid.UUID, *, write: bool = True) -> ShipmentFacts:
        shipment = await self._lookup.shipment(shipment_id)
        if shipment is None:
            raise UnprocessableError(
                copy.CUSTOMS["shipment_not_found"], details={"code": "shipment_not_found"}
            )
        if write and shipment.status in {s.value for s in TERMINAL_STATUSES}:
            raise ConflictError(copy.SHIPMENT["closed"], details={"code": "shipment_closed"})
        return shipment

    async def _default_country(self, shipment: ShipmentFacts, direction: TradeDirection) -> str:
        own = (
            shipment.origin_country
            if direction is TradeDirection.EXPORT
            else shipment.destination_country
        )
        return own or await self._lookup.tenant_country(self._ctx.tenant_id) or "_global"

    async def _base_currency(self, pack: CountryPack, country: str) -> str:
        if pack.country == country:
            return pack.default_currency
        return await self._lookup.country_currency(country) or pack.default_currency

    @staticmethod
    def _type(pack: CountryPack, country: str, code: str) -> DeclarationType:
        dtype = declaration_type(pack, code)
        if dtype is None:
            raise UnprocessableError(
                copy.CUSTOMS["declaration_type_unknown"].format(code=code, country=country),
                details={
                    "code": "declaration_type_unknown",
                    "allowed": [d.code for d in declarations_of(pack)],
                },
            )
        return dtype

    @staticmethod
    def _computed(values: dict[str, Any], base_currency: str) -> dict[str, Any]:
        """The value in the customs currency follows from value x rate when not given (or when
        the declaration is in the customs currency itself)."""
        out = dict(values)
        value, rate = out.get("value"), out.get("exchange_rate")
        if value is not None and out.get("currency") == base_currency:
            out["exchange_rate"] = rate or Decimal(1)
            out["base_value"] = out.get("base_value") or value
        elif value is not None and rate is not None and out.get("base_value") is None:
            out["base_value"] = round_money(value * rate, base_currency)
        return out

    def _validate(
        self,
        pack: CountryPack,
        dtype: DeclarationType,
        direction: TradeDirection,
        values: dict[str, Any],
        base_currency: str,
        data: dict[str, Any],
        lines: list[DeclarationLineIn],
    ) -> tuple[dict[str, object], tuple[dict[str, object], ...], list[DeclarationIssue]]:
        issues, clean, line_data = validate_declaration(
            pack, dtype, _input(direction, values, base_currency, data, lines)
        )
        errors = [i for i in issues if i.severity is IssueSeverity.ERROR]
        if errors:
            raise UnprocessableError(
                copy.CUSTOMS["declaration_invalid"].format(name=dtype.name),
                details={
                    "code": "declaration_invalid",
                    "issues": [
                        {"field": i.field, "code": i.code, "message": i.message} for i in errors
                    ],
                },
            )
        return clean, line_data, [i for i in issues if i.severity is IssueSeverity.WARNING]

    async def _check_number(
        self, country: str, type_code: str, values: dict[str, Any], *, exclude: uuid.UUID | None
    ) -> None:
        number, on = values.get("number"), values.get("declaration_date")
        if number is None or on is None:
            return
        if await self._declarations.number_taken(
            country=country,
            type_code=type_code,
            number=number,
            declaration_date=on,
            exclude=exclude,
        ):
            raise ConflictError(
                copy.CUSTOMS["number_taken"].format(number=number),
                details={"code": "declaration_number_taken"},
            )

    async def _check_products(self, lines: list[DeclarationLineIn]) -> None:
        ids = [ln.product_id for ln in lines if ln.product_id is not None]
        missing = await self._lookup.missing_products(ids)
        if missing:
            raise UnprocessableError(
                copy.CUSTOMS["product_not_found"],
                details={"code": "product_not_found", "product_ids": sorted(map(str, missing))},
            )

    @staticmethod
    def _check_event_date(declaration: CustomsDeclaration, on: date, effect: CustomsEffect) -> None:
        if declaration.declaration_date is not None and on < declaration.declaration_date:
            raise UnprocessableError(
                copy.CUSTOMS["event_before_declaration"],
                details={"code": "event_before_declaration"},
            )
        if on > (clock.now() + FUTURE_TOLERANCE).date():
            raise UnprocessableError(
                copy.CUSTOMS["event_in_future"], details={"code": "event_in_future"}
            )
        if (
            effect is CustomsEffect.EXITED
            and declaration.cleared_on is not None
            and on < declaration.cleared_on
        ):
            raise UnprocessableError(
                copy.CUSTOMS["event_before_clearance"],
                details={"code": "event_before_clearance"},
            )

    def _line_rows(
        self,
        declaration: CustomsDeclaration,
        lines: list[DeclarationLineIn],
        data: tuple[dict[str, object], ...],
    ) -> list[CustomsDeclarationLine]:
        return [
            CustomsDeclarationLine(
                tenant_id=self._ctx.tenant_id,
                declaration_id=declaration.id,
                line_no=line.line_no or n,
                description=line.description,
                tariff_code=line.tariff_code,
                quantity=line.quantity,
                quantity_unit=line.quantity_unit,
                value=line.value,
                product_id=line.product_id,
                data=values,
            )
            for n, (line, values) in enumerate(zip(lines, data, strict=True), start=1)
        ]

    async def _facts_changed(self, shipment_id: uuid.UUID) -> None:
        if self._shipment_facts is not None:
            await self._shipment_facts.facts_changed(shipment_id)

    async def _read_one(
        self, declaration: CustomsDeclaration, warnings: list[DeclarationIssue] | None = None
    ) -> DeclarationRead:
        await self._declarations.refresh(declaration)
        read = (await self._reads([declaration]))[0]
        if warnings is not None:
            read = read.model_copy(update={"warnings": [_issue(w) for w in warnings]})
        return read

    async def _reads(self, rows: list[CustomsDeclaration]) -> list[DeclarationRead]:
        """Read models for a page: lines, events and shipment refs in one query each."""
        ids = [r.id for r in rows]
        lines = await self._lines.for_declarations(ids)
        events = await self._events.for_declarations(ids)
        refs = await self._lookup.shipment_refs(list({r.shipment_id for r in rows}))
        out: list[DeclarationRead] = []
        for row in rows:
            pack = get_pack(row.country)
            dtype = declaration_type(pack, row.type_code)
            schema = schema_for(dtype) if dtype is not None else None
            row_lines = lines.get(row.id, [])
            row_events = events.get(row.id, [])
            facts: dict[str, Any] = {}
            warnings: list[IssueRead] = []
            if dtype is not None:
                d = _input(
                    TradeDirection(row.trade_direction),
                    {f: getattr(row, f) for f in _GENERIC_FIELDS},
                    row.base_currency,
                    row.data,
                    [_line_in(ln) for ln in row_lines],
                )
                effects = frozenset(CustomsEffect(e.effect) for e in row_events)
                facts = facts_of(dtype, d, effects)
                issues, _, _ = validate_declaration(pack, dtype, d)
                warnings = [_issue(i) for i in issues if i.severity is IssueSeverity.WARNING]
            read = _declaration_read(row)  # --- #971 duty inputs split out of `data`
            out.append(
                read.model_copy(
                    update={
                        "shipment_ref": refs.get(row.shipment_id),
                        "type_name": dtype.name if dtype is not None else row.type_code,
                        "lines": [_line_read(ln) for ln in row_lines],  # --- #971
                        "events": [
                            DeclarationEventRead.model_validate(e).model_copy(
                                update={
                                    "kind_name": (
                                        k.name
                                        if schema is not None and (k := schema.event(e.kind))
                                        else e.kind
                                    )
                                }
                            )
                            for e in row_events
                        ],
                        "facts": facts,
                        "warnings": warnings,
                    }
                )
            )
        return out

    async def _log(
        self,
        declaration: CustomsDeclaration,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=declaration.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._domain.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=declaration.id,
            payload={
                "shipment_id": str(declaration.shipment_id),
                "type_code": declaration.type_code,
                "number": declaration.number,
                **(payload or {}),
            },
        )

    # --- #116 export-control checks at filing (ADR 0284)
    async def _export_control_at_filing(
        self,
        shipment_id: uuid.UUID,
        direction: TradeDirection,
        before: str | None,
        after: CustomsDeclarationStatus,
    ) -> None:
        """The one filing transition (new or draft → filed) of an export declaration runs the
        export-control evaluation first; imports and edits of a filed one are not re-checked."""
        filing = after is CustomsDeclarationStatus.FILED and before in (
            None,
            CustomsDeclarationStatus.DRAFT.value,
        )
        if filing and direction is TradeDirection.EXPORT and self._export_control is not None:
            await self._export_control.ensure_shipment_clear(shipment_id)

    # --- end #116


def _status_for(values: dict[str, Any]) -> CustomsDeclarationStatus:
    filed = values.get("number") is not None and values.get("declaration_date") is not None
    return CustomsDeclarationStatus.FILED if filed else CustomsDeclarationStatus.DRAFT


def _numbered(lines: list[DeclarationLineIn]) -> list[DeclarationLineIn]:
    return [
        ln if ln.line_no is not None else ln.model_copy(update={"line_no": n})
        for n, ln in enumerate(lines, start=1)
    ]


def _line_in(row: CustomsDeclarationLine) -> DeclarationLineIn:
    return DeclarationLineIn.model_construct(
        line_no=row.line_no,
        description=row.description,
        tariff_code=row.tariff_code,
        quantity=row.quantity,
        quantity_unit=row.quantity_unit,
        value=row.value,
        product_id=row.product_id,
        data=dict(row.data),
    )


def _input(
    direction: TradeDirection,
    values: dict[str, Any],
    base_currency: str,
    data: dict[str, Any],
    lines: list[DeclarationLineIn],
) -> DeclarationInput:
    return DeclarationInput(
        direction=direction,
        number=values.get("number"),
        declaration_date=values.get("declaration_date"),
        customs_office=values.get("customs_office"),
        value_basis=values.get("value_basis"),
        currency=values.get("currency"),
        value=values.get("value"),
        exchange_rate=values.get("exchange_rate"),
        base_value=values.get("base_value"),
        base_currency=base_currency,
        data=data,
        lines=tuple(
            LineInput(
                line_no=ln.line_no or n,
                description=ln.description,
                tariff_code=ln.tariff_code,
                quantity=ln.quantity,
                quantity_unit=ln.quantity_unit,
                value=ln.value,
                data=_line_data(ln),  # --- #971
            )
            for n, ln in enumerate(lines, start=1)
        ),
    )


def _label(dtype: DeclarationType, declaration: CustomsDeclaration) -> str:
    return f"{dtype.name} {declaration.number}" if declaration.number else dtype.name


def _issue(issue: DeclarationIssue) -> IssueRead:
    return IssueRead(field=issue.field, code=issue.code, message=issue.message)


def _field(spec: FieldSpec) -> FieldSpecRead:
    return FieldSpecRead(
        key=spec.key,
        label=spec.label,
        kind=spec.kind,
        required=spec.required,
        choices=[FieldChoiceRead(value=v, label=label) for v, label in spec.choices],
        hint=spec.hint,
    )


# --- #971 duty inputs: typed API fields <-> the storage keys the duty computation reads


class _Overlay:
    """`row` with some attributes replaced, for `model_validate(from_attributes=True)`."""

    def __init__(self, row: object, **values: object) -> None:
        self._row = row
        self._values = values

    def __getattr__(self, name: str) -> object:
        if name in self._values:
            return self._values[name]
        return getattr(self._row, name)


def _stored_addition(addition: DutyAdditionIn) -> dict[str, str]:
    return {"amount": format(addition.amount, "f"), "currency": addition.currency}


def _addition_data(data: DeclarationCreate) -> dict[str, object]:
    return {
        key: _stored_addition(addition)
        for key in DUTY_DATA_KEYS
        if (addition := getattr(data, key)) is not None
    }


def _line_data(line: DeclarationLineIn) -> dict[str, object]:
    """The line's `data` with its typed duty inputs in the storage keys (a stored line, rebuilt by
    `_line_in`, keeps the ones already in its `data`)."""
    out: dict[str, object] = dict(line.data)
    rates = getattr(line, "levy_rates", None) or {}
    if rates:
        out["levy_rates"] = {code: format(rate, "f") for code, rate in rates.items()}
    origin = getattr(line, "origin_country", None)
    if origin is not None:
        out["origin_country"] = origin
    return out


def _exact(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, str | int | Decimal):
        return None
    try:
        number = Decimal(str(value).strip())
    except ArithmeticError:
        return None
    return number if number.is_finite() else None


def _addition_read(raw: object) -> DutyAdditionRead | None:
    if not isinstance(raw, dict):
        return None
    amount = _exact(raw.get("amount"))
    currency = raw.get("currency")
    if amount is None or not isinstance(currency, str):
        return None
    return DutyAdditionRead(amount=amount, currency=currency.strip().upper())


def _declaration_read(row: CustomsDeclaration) -> DeclarationRead:
    rest, reserved = split_duty_inputs(row.data, DUTY_DATA_KEYS)
    return DeclarationRead.model_validate(
        _Overlay(
            row,
            data=rest,
            freight=_addition_read(reserved.get("freight")),
            insurance=_addition_read(reserved.get("insurance")),
        )
    )


def _line_read(row: CustomsDeclarationLine) -> DeclarationLineRead:
    rest, reserved = split_duty_inputs(row.data, DUTY_LINE_KEYS)
    raw_rates = reserved.get("levy_rates")
    rates: dict[str, Decimal] = {}
    if isinstance(raw_rates, dict):
        for code, raw in raw_rates.items():
            rate = _exact(raw)
            if rate is not None:
                rates[str(code).strip().upper()] = rate
    origin = reserved.get("origin_country")
    return DeclarationLineRead.model_validate(
        _Overlay(
            row,
            data=rest,
            levy_rates=rates,
            origin_country=origin.strip().upper() if isinstance(origin, str) and origin else None,
        )
    )


def _duty_inputs_read(pack: CountryPack, dtype: DeclarationType) -> DutyInputsRead | None:
    """What a bill of entry needs for the duty computation, from the rule in force today."""
    if dtype.direction is not TradeDirection.IMPORT:
        return None
    rule = pack.customs_value_on(clock.now().date())
    if rule is None:
        return None
    additions: dict[str, list[Literal["freight", "insurance"]]] = {}
    for declared in ValueBasis:
        needed = additions_needed(rule.basis, declared.value)
        additions[declared.value] = [what for what in ("freight", "insurance") if what in needed]
    return DutyInputsRead(
        basis=rule.basis.value,
        additions=additions,
        levies=[
            LevyInputRead(code=lv.code, name=lv.name, rate=lv.rate, recoverable=lv.recoverable)
            for lv in rule.levies
        ],
    )


# --- end #971
