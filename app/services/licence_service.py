"""Duty-relief licences: authorisations under a pack's relief programme, their import
entitlements and the declaration lines linked to them (ADR 0376, LIC-01 to LIC-03).

Global and pack-driven: an authorisation names a programme with `kind=relief` (India's Advance
Authorisation and EPCG, EU inward processing, Mexico's IMMEX...); nothing here knows a country.
Usage is derived from the links, aggregated in SQL: imports debit an item (quantity converted to
the item's unit, value in the authorisation's currency), exports discharge the obligation. Going
past an entitlement is accepted (the data comes from customs) and flagged `over_entitlement`.
Relief claims keep their own links through the incentive service's ledger hook
(`AuthorisationLedger`); a new authorisation picks up claims recorded before it existed.

Record only: nothing is filed with an authority (hard rule 9). Licences are finance and
compliance records: `finance:write` writes; readers without `finance:read` see no values.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.customs_constants import LIVE_DECLARATION_STATUSES, CustomsDeclarationStatus
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.relief import (
    ReliefAuthorisation,
    ReliefAuthorisationItem,
    ReliefAuthorisationLink,
    ReliefLinkKind,
    ReliefLinkSource,
    ReliefStatus,
)
from app.packs.base import CountryPack, IncentiveProgram, ProgrammeKind
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.customs import (
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
)
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.relief import ItemUsage, ReliefRepository
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.licence import (
    LicenceCreate,
    LicenceDeclarationLink,
    LicenceDue,
    LicenceDueKind,
    LicenceItemIn,
    LicenceItemRead,
    LicenceLinkCreate,
    LicenceLinkRead,
    LicenceRead,
    LicenceTransition,
    LicenceTransitionTo,
    LicenceUpdate,
)
from app.schemas.pagination import Page
from app.services.licence_timers import closing_due_on, expire_if_lapsed, sync_timers
from app.services.payments.money import fits_minor_unit
from app.services.payments_support import pack_for, tenant_today, tenant_zone
from app.services.product_units import UnitConverter, UnitFacts
from app.services.relief_ledger import LICENCE_SUBJECT, AuthorisationLedger, licence_event
from app.validators.iso import validate_currency

SUBJECT = LICENCE_SUBJECT
# A closed authorisation is history: no edits, no new links.
CLOSED = frozenset({ReliefStatus.CLOSED.value})
# The closing application can be recorded from these statuses.
OPEN_FOR_CLOSURE = frozenset(
    {
        ReliefStatus.ACTIVE.value,
        ReliefStatus.OBLIGATION_FULFILLED.value,
        ReliefStatus.EXPIRED.value,
    }
)
QUANTITY_PLACES = Decimal("0.0001")
# Warning codes on the read.
OVER_ENTITLEMENT = "over_entitlement"
CLAIM_VALUE_MISSING = "claim_value_missing"
LINK_ITEM_MISSING = "link_item_missing"

_AUDITED = (
    "number",
    "pack_code",
    "programme_code",
    "issued_on",
    "import_valid_until",
    "obligation_due_on",
    "currency",
    "duty_saved",
    "eo_required_value",
    "status",
    "notes",
)
# PATCH field → column.
_EDITABLE = {
    "issued_on": "issued_on",
    "import_valid_until": "import_valid_until",
    "eo_due_on": "obligation_due_on",
    "duty_saved": "duty_saved",
    "eo_required_value": "eo_required_value",
    "notes": "notes",
}


def _plain(value: object) -> object:
    if isinstance(value, Decimal):
        # 12.5000 from the database and 12.50 from a request are one amount.
        return f"{value.normalize():f}"
    if value is not None and not isinstance(value, str):
        return str(value)
    return value


def _snapshot(a: ReliefAuthorisation) -> dict[str, Any]:
    return {name: _plain(getattr(a, name)) for name in _AUDITED}


def _items_snapshot(items: Sequence[ReliefAuthorisationItem]) -> list[dict[str, Any]]:
    return [
        {
            "line_no": i.line_no,
            "description": i.description,
            "hs_code": i.hs_code,
            "unit": i.unit,
            "allowed_quantity": _plain(i.allowed_quantity),
            "allowed_value": _plain(i.allowed_value),
        }
        for i in items
    ]


def _unprocessable(code: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.LICENCES[code].format(**params), details={"code": code})


def _conflict(code: str, **params: str) -> ConflictError:
    return ConflictError(copy.LICENCES[code].format(**params), details={"code": code})


def relief_programme(pack: CountryPack, code: str) -> IncentiveProgram:
    """The pack's relief programme with this code, or 422 `programme_not_relief`."""
    program = pack.incentive_program(code)
    if program is None or program.kind is not ProgrammeKind.RELIEF:
        raise _unprocessable("programme_not_relief", programme=code, pack=pack.name)
    return program


def over_entitlement(item: ReliefAuthorisationItem, used: ItemUsage) -> bool:
    if item.allowed_quantity is not None and used.quantity > item.allowed_quantity:
        return True
    return used.value > item.allowed_value


def _next_due(a: ReliefAuthorisation, closing: date | None, today: date) -> LicenceDue | None:
    """The nearest date still open. Import validity counts until it passes; the obligation and
    the closing application while the licence is open for them (an overdue one still shows)."""
    open_import = (ReliefStatus.ACTIVE.value, ReliefStatus.OBLIGATION_FULFILLED.value)
    candidates: list[LicenceDue] = []
    if a.status in open_import and a.import_valid_until >= today:
        candidates.append(LicenceDue(kind=LicenceDueKind.IMPORT_VALIDITY, on=a.import_valid_until))
    if a.status == ReliefStatus.ACTIVE.value:
        candidates.append(LicenceDue(kind=LicenceDueKind.OBLIGATION_DUE, on=a.obligation_due_on))
    if a.status in open_import and closing is not None:
        candidates.append(LicenceDue(kind=LicenceDueKind.CLOSING_DUE, on=closing))
    return min(candidates, key=lambda c: c.on) if candidates else None


@dataclass(frozen=True)
class LicenceRepositories:
    relief: ReliefRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository


class LicenceService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: LicenceRepositories,
        ledger: AuthorisationLedger,
        *,
        amounts_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._ledger = ledger
        self._visible = amounts_visible

    # ================================================================ checks

    @staticmethod
    def _check_currency(currency: str) -> None:
        if not validate_currency(currency, tradable=True).ok:
            raise _unprocessable("licence_currency")

    @staticmethod
    def _check_amounts(currency: str, amounts: Sequence[Decimal | None]) -> None:
        for amount in amounts:
            if amount is not None and not fits_minor_unit(amount, currency):
                raise _unprocessable("amount_precision", currency=currency)

    @staticmethod
    def _check_dates(a: ReliefAuthorisation) -> None:
        if a.import_valid_until < a.issued_on or a.obligation_due_on < a.issued_on:
            raise _unprocessable("licence_dates")

    async def _reference_units(self) -> dict[str, UnitFacts]:
        return {
            u.code: UnitFacts(u.code, u.kind, u.factor_to_base)
            for u in await self._r.relief.units()
        }

    async def _check_items(self, currency: str, items: Sequence[LicenceItemIn]) -> None:
        units = await self._reference_units()
        for item in items:
            if item.unit not in units:
                raise _unprocessable("unit_unknown", unit=item.unit)
        self._check_amounts(currency, [i.allowed_value for i in items])

    async def _add_items(self, authorisation_id: uuid.UUID, items: Sequence[LicenceItemIn]) -> None:
        for line_no, item in enumerate(items, start=1):
            await self._r.relief.add_item(
                ReliefAuthorisationItem(
                    tenant_id=self._ctx.tenant_id,
                    authorisation_id=authorisation_id,
                    line_no=line_no,
                    description=item.description,
                    hs_code=item.hs_code,
                    unit=item.unit,
                    allowed_quantity=item.allowed_quantity,
                    allowed_value=item.allowed_value,
                )
            )
        await self._r.relief.flush()

    # ================================================================ writes

    async def create(self, data: LicenceCreate) -> LicenceRead:
        if data.pack_code is not None:
            pack = get_pack(data.pack_code)
        else:
            pack = pack_for(await self._r.tenants.get(self._ctx.tenant_id))
        program = relief_programme(pack, data.programme_code)
        self._check_currency(data.currency)
        self._check_amounts(data.currency, [data.duty_saved, data.eo_required_value])
        await self._check_items(data.currency, data.items)
        authorisation = ReliefAuthorisation(
            tenant_id=self._ctx.tenant_id,
            number=data.number,
            pack_code=pack.code,
            programme_code=program.code,
            issued_on=data.issued_on,
            import_valid_until=data.import_valid_until,
            obligation_due_on=data.eo_due_on,
            currency=data.currency,
            duty_saved=data.duty_saved,
            eo_required_value=data.eo_required_value,
            status=ReliefStatus.ACTIVE.value,
            notes=data.notes,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        self._check_dates(authorisation)
        if await self._r.relief.find_live(pack.code, program.code, data.number) is not None:
            raise _conflict("licence_exists", number=data.number, programme=program.name)
        authorisation = await self._r.relief.add(authorisation)
        await self._add_items(authorisation.id, data.items)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES["created"].format(
                programme=program.name, number=authorisation.number
            )[:500],
            changes=changes_between({}, _snapshot(authorisation)),
        )
        # Claims recorded before the authorisation existed join its ledger now.
        linked = await self._ledger.rescan(authorisation, program)
        await licence_event(
            self._ctx, self._r.events, authorisation, "licence.created", claims_linked=linked
        )
        await self._settle(authorisation)
        await self._arm_timers(authorisation)
        return await self._fresh(authorisation)

    async def update(
        self, authorisation_id: uuid.UUID, data: LicenceUpdate, *, expected_version: int
    ) -> LicenceRead:
        authorisation = await self._writable(authorisation_id)
        ensure_version(expected_version, authorisation.version)
        sent = data.model_fields_set
        before = _snapshot(authorisation)
        for field, column in _EDITABLE.items():
            if field in sent:
                value = getattr(data, field)
                if value is None and field != "notes":
                    raise _unprocessable("licence_field_required", field=field)
                setattr(authorisation, column, value)
        self._check_dates(authorisation)
        self._check_amounts(
            authorisation.currency, [authorisation.duty_saved, authorisation.eo_required_value]
        )
        changes = changes_between(before, _snapshot(authorisation))
        # A new date or required value can reopen an expired licence or settle the obligation.
        status_changed = await self._settle(authorisation, reopen_expired=True)
        if "items" in sent:
            if data.items is None:
                raise _unprocessable("licence_field_required", field="items")
            if await self._r.relief.item_link_count(authorisation.id) > 0:
                raise _conflict("licence_items_in_use")
            await self._check_items(authorisation.currency, data.items)
            old = (await self._r.relief.items([authorisation.id])).get(authorisation.id, [])
            await self._r.relief.remove_items(authorisation.id)
            await self._add_items(authorisation.id, data.items)
            new = (await self._r.relief.items([authorisation.id])).get(authorisation.id, [])
            if _items_snapshot(old) != _items_snapshot(new):
                changes["items"] = {"from": _items_snapshot(old), "to": _items_snapshot(new)}
        if not changes and not status_changed:
            return await self._fresh(authorisation)
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._r.relief.flush()
        if changes:
            await self._r.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=authorisation.id,
                summary=copy.LICENCES["updated"].format(number=authorisation.number)[:500],
                changes=changes,
            )
            await licence_event(
                self._ctx, self._r.events, authorisation, "licence.updated", fields=sorted(changes)
            )
        await self._arm_timers(authorisation)
        return await self._fresh(authorisation)

    async def archive(self, authorisation_id: uuid.UUID, *, expected_version: int) -> None:
        """Only an authorisation with nothing linked (an entry made by mistake) is archived;
        otherwise 409 `licence_in_use`."""
        authorisation = await self._found(authorisation_id)
        if await self._r.relief.link_count(authorisation.id) > 0:
            raise _conflict("licence_in_use")
        ensure_version(expected_version, authorisation.version)
        authorisation.archived_at = clock.now()
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._r.relief.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES["archived"].format(number=authorisation.number)[:500],
            changes={"archived_at": {"from": None, "to": authorisation.archived_at.isoformat()}},
        )
        await licence_event(self._ctx, self._r.events, authorisation, "licence.archived")
        await TimerRepository(self._r.relief.db).cancel_for_subject(SUBJECT, authorisation.id)

    async def add_link(
        self, authorisation_id: uuid.UUID, data: LicenceLinkCreate, *, expected_version: int
    ) -> LicenceRead:
        authorisation = await self._writable(authorisation_id)
        ensure_version(expected_version, authorisation.version)
        await self._store_link(authorisation, data, ReliefLinkSource.MANUAL)
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._r.relief.flush()
        await self._settle(authorisation)
        await self._arm_timers(authorisation)
        return await self._fresh(authorisation)

    async def link_declaration(
        self,
        authorisation_id: uuid.UUID,
        data: LicenceDeclarationLink,
        *,
        expected_version: int,
    ) -> LicenceRead:
        """Link lines of a final customs declaration of this workspace: an export declaration's
        lines discharge the obligation, an import declaration's debit `item_id`. Values are the
        lines' own, in the licence's currency only (never converted)."""
        authorisation = await self._writable(authorisation_id)
        ensure_version(expected_version, authorisation.version)
        declarations = CustomsDeclarationRepository(self._r.relief.db)
        declaration = await declarations.get(data.customs_declaration_id)
        if declaration is None:
            raise _unprocessable("declaration_not_found")
        document = declaration.number or str(declaration.id)
        if (
            CustomsDeclarationStatus(declaration.status) not in LIVE_DECLARATION_STATUSES
            or declaration.number is None
            or declaration.declaration_date is None
        ):
            raise _unprocessable(
                "declaration_not_final", document=document, status=declaration.status
            )
        if declaration.currency != authorisation.currency:
            raise _unprocessable(
                "link_currency_mismatch",
                document=document,
                currency=declaration.currency or "no currency",
                licence_currency=authorisation.currency,
            )
        lines = (
            await CustomsDeclarationLineRepository(self._r.relief.db).for_declarations(
                [declaration.id]
            )
        ).get(declaration.id, [])
        if not lines:
            raise _unprocessable("declaration_no_lines", document=document)
        if data.line_nos is not None:
            known = {ln.line_no for ln in lines}
            for line_no in data.line_nos:
                if line_no not in known:
                    raise _unprocessable(
                        "declaration_line_unknown", line=str(line_no), document=document
                    )
            wanted = set(data.line_nos)
            lines = [ln for ln in lines if ln.line_no in wanted]
        kind = (
            ReliefLinkKind.EXPORT
            if declaration.trade_direction == TradeDirection.EXPORT.value
            else ReliefLinkKind.IMPORT
        )
        if kind is ReliefLinkKind.IMPORT and data.item_id is None:
            raise _unprocessable("declaration_direction_import", document=document)
        units = await self._reference_units()
        for line in lines:
            if line.value is None:
                raise _unprocessable(
                    "declaration_line_value_missing", line=str(line.line_no), document=document
                )
            usable = (
                line.quantity is not None
                and line.quantity > 0
                and line.quantity_unit is not None
                and line.quantity_unit.upper() in units
            )
            await self._store_link(
                authorisation,
                LicenceLinkCreate(
                    kind=kind,
                    document_ref=document,
                    document_date=declaration.declaration_date,
                    line_no=line.line_no,
                    item_id=data.item_id,
                    quantity=line.quantity if usable else None,
                    unit=line.quantity_unit.upper() if usable and line.quantity_unit else None,
                    value=line.value,
                    customs_declaration_id=declaration.id,
                ),
                ReliefLinkSource.DECLARATION,
            )
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._r.relief.flush()
        await self._settle(authorisation)
        await self._arm_timers(authorisation)
        return await self._fresh(authorisation)

    async def _store_link(
        self, authorisation: ReliefAuthorisation, data: LicenceLinkCreate, source: ReliefLinkSource
    ) -> ReliefAuthorisationLink:
        """Validate, insert, audit and announce one link (the caller bumps the version)."""
        item, quantity, unit = await self._link_quantity(authorisation, data)
        self._check_amounts(authorisation.currency, [data.value])
        if data.customs_declaration_id is not None and not (
            await self._r.relief.declaration_exists(data.customs_declaration_id)
        ):
            raise _unprocessable("declaration_not_found")
        if await self._r.relief.manual_duplicate(
            authorisation.id, data.kind.value, data.document_ref, data.line_no
        ):
            raise _conflict(
                "licence_link_duplicate", document=data.document_ref, line=str(data.line_no)
            )
        link = await self._r.relief.add_link(
            ReliefAuthorisationLink(
                tenant_id=self._ctx.tenant_id,
                authorisation_id=authorisation.id,
                kind=data.kind.value,
                source=source.value,
                customs_declaration_id=data.customs_declaration_id,
                document_ref=data.document_ref,
                document_date=data.document_date,
                line_no=data.line_no,
                item_id=item.id if item is not None else None,
                quantity=quantity,
                unit=unit,
                value=data.value,
                created_by=self._ctx.actor_id,
            )
        )
        changes: dict[str, Any] = {
            "link_id": {"from": None, "to": str(link.id)},
            "kind": {"from": None, "to": link.kind},
            "source": {"from": None, "to": link.source},
            "document_ref": {"from": None, "to": link.document_ref},
            "line_no": {"from": None, "to": link.line_no},
            "value": {"from": None, "to": _plain(link.value)},
        }
        if data.quantity is not None:
            changes["quantity"] = {"from": None, "to": f"{_plain(quantity)} {unit}"}
            if data.unit is not None and data.unit != unit:
                changes["quantity_entered"] = {
                    "from": None,
                    "to": f"{_plain(data.quantity)} {data.unit}",
                }
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES["link_added"].format(
                number=authorisation.number, document=link.document_ref
            )[:500],
            changes=changes,
        )
        await licence_event(
            self._ctx,
            self._r.events,
            authorisation,
            "licence.link_added",
            source=link.source,
            kind=link.kind,
        )
        return link

    async def transition(
        self, authorisation_id: uuid.UUID, data: LicenceTransition, *, expected_version: int
    ) -> LicenceRead:
        """Record the closing application (`closure_applied`, from any open status) and then the
        authority's closing (`closed`, only after the application). Anything else is 409
        `invalid_transition`, checked before the version."""
        authorisation = await self._found(authorisation_id)
        if data.to is LicenceTransitionTo.CLOSED:
            valid = authorisation.status == ReliefStatus.CLOSURE_APPLIED.value
        else:
            valid = authorisation.status in OPEN_FOR_CLOSURE
        if not valid:
            raise ConflictError(
                copy.LICENCES["invalid_transition"].format(
                    number=authorisation.number,
                    status=copy.LICENCE_STATUS_LABELS[authorisation.status].lower(),
                    to=copy.LICENCE_STATUS_LABELS[data.to.value].lower(),
                ),
                details={
                    "code": "invalid_transition",
                    "status": authorisation.status,
                    "to": data.to.value,
                },
            )
        ensure_version(expected_version, authorisation.version)
        if data.on < authorisation.issued_on:
            raise _unprocessable("licence_on_date")
        before = authorisation.status
        before_ref, before_on = authorisation.closing_ref, authorisation.closed_on
        authorisation.status = data.to.value
        authorisation.closing_ref = data.reference
        authorisation.closed_on = data.on
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._r.relief.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES[f"transition_{data.to.value}"].format(
                number=authorisation.number, reference=data.reference
            )[:500],
            changes={
                "status": {"from": before, "to": authorisation.status},
                # Closing after the application replaces its reference: the audit keeps both.
                "closing_ref": {"from": before_ref, "to": data.reference},
                "closed_on": {
                    "from": before_on.isoformat() if before_on else None,
                    "to": data.on.isoformat(),
                },
            },
        )
        await licence_event(
            self._ctx,
            self._r.events,
            authorisation,
            f"licence.{data.to.value}",
            on=data.on.isoformat(),
        )
        await self._arm_timers(authorisation)
        return await self._fresh(authorisation)

    async def remove_link(
        self, authorisation_id: uuid.UUID, link_id: uuid.UUID, *, expected_version: int
    ) -> LicenceRead:
        """Manual links only: a claim link follows its claim (409 `link_from_claim`)."""
        authorisation = await self._writable(authorisation_id)
        link = await self._r.relief.link(authorisation.id, link_id)
        if link is None:
            raise NotFoundError(copy.LICENCES["link_not_found"])
        if link.source == ReliefLinkSource.CLAIM.value:
            raise _conflict("link_from_claim")
        ensure_version(expected_version, authorisation.version)
        document_ref, kind, source = link.document_ref, link.kind, link.source
        await self._r.relief.remove_link(link)
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._r.relief.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES["link_removed"].format(
                number=authorisation.number, document=document_ref
            )[:500],
            changes={
                "link_id": {"from": str(link_id), "to": None},
                "kind": {"from": kind, "to": None},
                "document_ref": {"from": document_ref, "to": None},
            },
        )
        await licence_event(
            self._ctx,
            self._r.events,
            authorisation,
            "licence.link_removed",
            source=source,
            kind=kind,
        )
        await self._settle(authorisation)
        await self._arm_timers(authorisation)
        return await self._fresh(authorisation)

    async def _settle(
        self, authorisation: ReliefAuthorisation, *, reopen_expired: bool = False
    ) -> bool:
        """`active` and `obligation_fulfilled` follow the export links: fulfilled value at or above
        the required value fulfils the obligation, and below it reopens it. With
        `reopen_expired`, an `expired` licence whose dates now lie ahead is `active` again.
        Audits and announces a change; the caller bumps the version. True when the status moved."""
        start = authorisation.status
        if reopen_expired and start == ReliefStatus.EXPIRED.value:
            today = tenant_today(await self._r.tenants.get(self._ctx.tenant_id))
            if (
                authorisation.obligation_due_on >= today
                or authorisation.import_valid_until >= today
            ):
                authorisation.status = ReliefStatus.ACTIVE.value
        if authorisation.status in (
            ReliefStatus.ACTIVE.value,
            ReliefStatus.OBLIGATION_FULFILLED.value,
        ):
            fulfilled = (await self._r.relief.fulfilled([authorisation.id])).get(
                authorisation.id, Decimal(0)
            )
            met = fulfilled >= authorisation.eo_required_value
            authorisation.status = (
                ReliefStatus.OBLIGATION_FULFILLED.value if met else ReliefStatus.ACTIVE.value
            )
        end = authorisation.status
        if end == start:
            return False
        await self._r.relief.flush()
        summary = (
            "obligation_fulfilled"
            if end == ReliefStatus.OBLIGATION_FULFILLED.value
            else "obligation_reopened"
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES[summary].format(number=authorisation.number)[:500],
            changes={"status": {"from": start, "to": end}},
        )
        if end == ReliefStatus.OBLIGATION_FULFILLED.value:
            await licence_event(
                self._ctx, self._r.events, authorisation, "licence.obligation_fulfilled"
            )
        else:
            await licence_event(
                self._ctx, self._r.events, authorisation, "licence.updated", fields=["status"]
            )
        return True

    async def _arm_timers(self, authorisation: ReliefAuthorisation) -> None:
        """Reminder and expiry timers for the licence's status and dates (`licence_timers`)."""
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        await sync_timers(
            TimerRepository(self._r.relief.db),
            authorisation,
            zone=tenant_zone(tenant),
            today=today,
        )
        # A licence that is `active` with both dates already behind it has no "day after" timer
        # left to arm: it lapses now.
        await expire_if_lapsed(self._ctx, UnitOfWork(self._r.relief.db), authorisation, today=today)

    async def _link_quantity(
        self, authorisation: ReliefAuthorisation, data: LicenceLinkCreate
    ) -> tuple[ReliefAuthorisationItem | None, Decimal | None, str | None]:
        """The item a link debits and its quantity in the item's unit (exports: as given)."""
        units = await self._reference_units()
        if data.unit is not None and data.unit not in units:
            raise _unprocessable("unit_unknown", unit=data.unit)
        if data.unit is not None and data.quantity is None:
            raise _unprocessable("link_quantity_unit")
        if data.kind is ReliefLinkKind.EXPORT:
            if data.item_id is not None:
                raise _unprocessable("link_item_export")
            if data.quantity is not None and data.unit is None:
                raise _unprocessable("link_quantity_unit")
            return None, data.quantity, data.unit
        if data.item_id is None:
            raise _unprocessable("link_item_required")
        items = (await self._r.relief.items([authorisation.id])).get(authorisation.id, [])
        item = next((i for i in items if i.id == data.item_id), None)
        if item is None:
            raise _unprocessable("link_item_unknown")
        if data.quantity is None:
            return item, None, None
        source_unit = data.unit or item.unit
        converted = UnitConverter(item.unit, {}, units).convert(
            data.quantity, source_unit, item.unit
        )
        if converted is None:
            raise _unprocessable("unit_not_convertible", unit=source_unit, item_unit=item.unit)
        quantity = converted.quantize(QUANTITY_PLACES, rounding=ROUND_HALF_EVEN)
        if quantity <= 0:
            raise _unprocessable("unit_not_convertible", unit=source_unit, item_unit=item.unit)
        return item, quantity, item.unit

    async def _found(self, authorisation_id: uuid.UUID) -> ReliefAuthorisation:
        """Order of answers (ADR 0074): 404, archived (409)."""
        authorisation = await self._r.relief.get_one(authorisation_id, lock=True)
        if authorisation is None:
            raise NotFoundError(copy.LICENCES["not_found"])
        if authorisation.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        return authorisation

    async def _writable(self, authorisation_id: uuid.UUID) -> ReliefAuthorisation:
        """404, archived, then status (before the version: Lessons from review)."""
        authorisation = await self._found(authorisation_id)
        if authorisation.status in CLOSED:
            raise ConflictError(
                copy.LICENCES["licence_closed"].format(
                    status=copy.LICENCE_STATUS_LABELS[authorisation.status].lower()
                ),
                details={"code": "licence_closed", "status": authorisation.status},
            )
        return authorisation

    # ================================================================ reads

    async def get(self, authorisation_id: uuid.UUID) -> LicenceRead:
        authorisation = await self._r.relief.get_one(authorisation_id)
        if authorisation is None:
            raise NotFoundError(copy.LICENCES["not_found"])
        (read,) = await self._reads([authorisation])
        return read

    async def list(
        self,
        *,
        statuses: Sequence[ReliefStatus] | None,
        pack_code: str | None,
        programme_code: str | None,
        due_before: date | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[LicenceRead]:
        rows, next_cursor = await self._r.relief.search(
            statuses=[s.value for s in statuses] if statuses else None,
            pack_code=pack_code.strip().upper() if pack_code else None,
            programme_code=programme_code.strip().upper() if programme_code else None,
            due_before=due_before,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def list_links(
        self, authorisation_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> Page[LicenceLinkRead]:
        authorisation = await self._r.relief.get_one(authorisation_id)
        if authorisation is None:
            raise NotFoundError(copy.LICENCES["not_found"])
        rows, next_cursor = await self._r.relief.links_page(
            authorisation.id, cursor=cursor, limit=limit
        )
        return Page(items=[self._link_read(r) for r in rows], next_cursor=next_cursor)

    async def _fresh(self, authorisation: ReliefAuthorisation) -> LicenceRead:
        await self._r.relief.flush()
        await self._r.relief.refresh(authorisation)
        (read,) = await self._reads([authorisation])
        return read

    def _amount(self, value: Decimal) -> Decimal | None:
        return value if self._visible else None

    def _link_read(self, link: ReliefAuthorisationLink) -> LicenceLinkRead:
        return LicenceLinkRead(
            id=link.id,
            kind=ReliefLinkKind(link.kind),
            source=ReliefLinkSource(link.source),
            claim_id=link.claim_id,
            customs_declaration_id=link.customs_declaration_id,
            document_ref=link.document_ref,
            document_date=link.document_date,
            line_no=link.line_no,
            item_id=link.item_id,
            quantity=link.quantity,
            unit=link.unit,
            value=self._amount(link.value),
            created_at=link.created_at,
        )

    async def _reads(self, rows: Sequence[ReliefAuthorisation]) -> builtins.list[LicenceRead]:
        if not rows:
            return []
        ids = [r.id for r in rows]
        items = await self._r.relief.items(ids)
        links = await self._r.relief.links(ids)
        usage = await self._r.relief.item_usage(ids)
        fulfilled = await self._r.relief.fulfilled(ids)
        today = tenant_today(await self._r.tenants.get(self._ctx.tenant_id))
        return [
            self._read(r, items.get(r.id, []), links.get(r.id, []), usage, fulfilled, today)
            for r in rows
        ]

    def _read(
        self,
        a: ReliefAuthorisation,
        items: Sequence[ReliefAuthorisationItem],
        links: Sequence[ReliefAuthorisationLink],
        usage: dict[uuid.UUID, ItemUsage],
        fulfilled: dict[uuid.UUID, Decimal],
        today: date,
    ) -> LicenceRead:
        program = get_pack(a.pack_code).incentive_program(a.programme_code)
        nothing = ItemUsage(Decimal(0), Decimal(0))
        item_reads: list[LicenceItemRead] = []
        warnings: list[str] = []
        for item in items:
            used = usage.get(item.id, nothing)
            item_warnings = [OVER_ENTITLEMENT] if over_entitlement(item, used) else []
            warnings += item_warnings
            item_reads.append(
                LicenceItemRead(
                    id=item.id,
                    line_no=item.line_no,
                    description=item.description,
                    hs_code=item.hs_code,
                    unit=item.unit,
                    allowed_quantity=item.allowed_quantity,
                    allowed_value=self._amount(item.allowed_value),
                    used_quantity=used.quantity,
                    used_value=self._amount(used.value),
                    warnings=item_warnings,
                )
            )
        if any(lk.source == ReliefLinkSource.CLAIM.value and lk.value == 0 for lk in links):
            warnings.append(CLAIM_VALUE_MISSING)
        if any(lk.kind == ReliefLinkKind.IMPORT.value and lk.item_id is None for lk in links):
            warnings.append(LINK_ITEM_MISSING)
        closing = closing_due_on(a, program)
        return LicenceRead(
            id=a.id,
            number=a.number,
            pack_code=a.pack_code,
            programme_code=a.programme_code,
            programme_name=program.name if program is not None else a.programme_code,
            authorisation_label=(
                program.relief.authorisation_label
                if program is not None and program.relief is not None
                else None
            ),
            issued_on=a.issued_on,
            import_valid_until=a.import_valid_until,
            eo_due_on=a.obligation_due_on,
            closing_due_on=closing,
            next_due=_next_due(a, closing, today),
            currency=a.currency,
            duty_saved=self._amount(a.duty_saved),
            eo_required_value=self._amount(a.eo_required_value),
            eo_fulfilled_value=self._amount(fulfilled.get(a.id, Decimal(0))),
            items=item_reads,
            links=[self._link_read(lk) for lk in links],
            status=ReliefStatus(a.status),
            status_label=copy.LICENCE_STATUS_LABELS[a.status],
            eodc_ref=a.closing_ref,
            closed_on=a.closed_on,
            notes=a.notes,
            warnings=list(dict.fromkeys(warnings)),
            amounts_visible=self._visible,
            version=a.version,
            created_at=a.created_at,
            updated_at=a.updated_at,
        )
