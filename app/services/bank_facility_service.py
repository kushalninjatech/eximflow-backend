"""Bank facilities: the trade-finance lines a bank sanctioned, drawdowns against them and their
repayment (BNK-05).

A facility has a limit in one currency. A drawdown is money drawn against it, in that same
currency (FX-linked lines are out of scope), optionally linked to the shipment or bill it
financed. `drawn` is the sum of drawdowns not yet repaid; `available` is the limit less drawn
(never below zero). A drawdown above what is available is refused (422 `facility_limit_exceeded`)
unless the caller confirms a temporary excess with `allow_excess`, which writes its own audit
entry. The due date defaults to the draw date plus the facility's tenor; the due timer
(`facility_timers`) marks an unpaid drawdown `overdue` on its due date and alerts finance.

Finance data: reads need `finance:read`, writes `finance:write`. Events carry names and ids, never
amounts; audit entries carry them. Interest is informational: nothing is accrued.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.money_constants import (
    DRAWDOWN_SUBJECT,
    FACILITY_DRAWDOWN_TIMER,
    FACILITY_SUBJECT,
    OPEN_DRAWDOWN_STATUSES,
    DrawdownStatus,
    FacilityKind,
    drawdown_timer_key,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.bank_facility import BankFacility, FacilityDrawdown
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_facility import BankFacilityRepository
from app.repositories.bank_submission import BankLookupRepository, BankSubmissionRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.schemas.bank_facility import (
    BankFacilityCreate,
    BankFacilityRead,
    BankFacilityUpdate,
    DrawdownCreate,
    DrawdownRepay,
    FacilityDrawdownRead,
)
from app.schemas.pagination import Page
from app.services.payments.money import fits_minor_unit, fmt
from app.services.payments_support import pack_for, tenant_today, tenant_zone
from app.services.record_support import ensure_can_see_archived
from app.validators.iso import validate_currency

SUBJECT = FACILITY_SUBJECT
ZERO = Decimal(0)
_AUDITED = (
    "bank_id",
    "kind",
    "name",
    "currency",
    "limit_amount",
    "tenor_days",
    "interest_rate_pct",
    "sanctioned_on",
    "review_on",
    "notes",
)


# ================================================================ pure rules


@dataclass(frozen=True)
class Figures:
    drawn: Decimal
    available: Decimal
    utilised_pct: Decimal


def facility_figures(limit: Decimal, open_amounts: Sequence[Decimal]) -> Figures:
    """Drawn, available and utilisation from the limit and the amounts not yet repaid.

    Available is the limit less drawn, never below zero (a temporary excess shows as 0 available
    and utilisation above 100). Utilisation is a percentage rounded half up to 2 decimals; a
    limit of zero (which the database refuses) reads as 0.
    """
    drawn = sum(open_amounts, ZERO)
    available = max(limit - drawn, ZERO)
    pct = (
        (drawn * 100 / limit).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if limit > 0
        else Decimal("0.00")
    )
    return Figures(drawn, available, pct)


def default_due_on(drawn_on: date, tenor_days: int | None) -> date | None:
    """The draw date plus the facility's tenor; none without a tenor."""
    return drawn_on + timedelta(days=tenor_days) if tenor_days else None


def timer_due_at(due_on: date, zone: tzinfo) -> datetime:
    """The due timer fires at 00:00 in the workspace's zone on `due_on` itself, as UTC."""
    return datetime.combine(due_on, time(0), tzinfo=zone).astimezone(UTC)


def days_to_due(due_on: date | None, status: str, today: date) -> int | None:
    """Days from `today` to the due date (negative once passed); none once repaid."""
    if due_on is None or status == DrawdownStatus.REPAID.value:
        return None
    return (due_on - today).days


# ================================================================ helpers


def _unprocessable(code: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.BANK_FACILITIES[code].format(**params), details={"code": code})


def _archived() -> ConflictError:
    return ConflictError(copy.RECORDS["subject_archived"], details={"code": "subject_archived"})


def _snapshot(f: BankFacility) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(f, name)
        if isinstance(value, Decimal):
            # 12.5000 from the database and 12.50 from a request are one amount.
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str | int):
            value = str(value)
        out[name] = value
    return out


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")


@dataclass(frozen=True)
class BankFacilityRepositories:
    facilities: BankFacilityRepository
    lookups: BankLookupRepository
    submissions: BankSubmissionRepository
    tenants: TenantRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository


class BankFacilityService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: BankFacilityRepositories,
        *,
        permissions: frozenset[Permission],
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._permissions = permissions
        self._tenant_row: Tenant | None = None

    async def _tenant(self) -> Tenant | None:
        if self._tenant_row is None:
            self._tenant_row = await self._r.tenants.get(self._ctx.tenant_id)
        return self._tenant_row

    # ================================================================ checks

    async def _check_bank(self, bank_id: uuid.UUID) -> None:
        bank = (await self._r.lookups.parties([bank_id])).get(bank_id)
        if bank is None or bank.archived:
            raise _unprocessable("bank_not_found")
        if PartyRole.BANK.value not in bank.roles:
            raise _unprocessable("party_role_mismatch", name=bank.name)

    @staticmethod
    def _check_amount(amount: Decimal, currency: str) -> None:
        if not fits_minor_unit(amount, currency):
            raise _unprocessable("amount_precision", currency=currency)

    @staticmethod
    def _check_currency(currency: str) -> None:
        if not validate_currency(currency).ok:
            raise _unprocessable("currency_invalid")

    @staticmethod
    def _check_review(sanctioned_on: date | None, review_on: date | None) -> None:
        if sanctioned_on and review_on and review_on < sanctioned_on:
            raise _unprocessable("review_before_sanction")

    # ================================================================ writes

    async def create(self, data: BankFacilityCreate) -> BankFacilityRead:
        await self._check_bank(data.bank_id)
        self._check_currency(data.currency)
        self._check_amount(data.limit_amount, data.currency)
        self._check_review(data.sanctioned_on, data.review_on)
        facility = await self._r.facilities.add(
            BankFacility(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                bank_id=data.bank_id,
                kind=data.kind.value,
                name=data.name,
                currency=data.currency,
                limit_amount=data.limit_amount,
                tenor_days=data.tenor_days,
                interest_rate_pct=data.interest_rate_pct,
                sanctioned_on=data.sanctioned_on,
                review_on=data.review_on,
                notes=data.notes,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=facility.id,
            summary=copy.BANK_FACILITIES["created"].format(
                name=facility.name, limit=fmt(facility.limit_amount, facility.currency)
            )[:500],
            changes=changes_between({}, _snapshot(facility)),
        )
        await self._event(facility, "bank_facility.created")
        return await self._fresh(facility)

    async def update(
        self, facility_id: uuid.UUID, data: BankFacilityUpdate, *, expected_version: int
    ) -> BankFacilityRead:
        facility = await self._writable(facility_id)
        ensure_version(expected_version, facility.version)
        sent = data.model_fields_set
        before = _snapshot(facility)
        if "bank_id" in sent and data.bank_id is not None and data.bank_id != facility.bank_id:
            await self._check_bank(data.bank_id)
            facility.bank_id = data.bank_id
        if "currency" in sent and data.currency and data.currency != facility.currency:
            self._check_currency(data.currency)
            if (await self._r.facilities.drawdowns([facility.id])).get(facility.id):
                raise _unprocessable("currency_locked", currency=facility.currency)
            facility.currency = data.currency
        if "limit_amount" in sent and data.limit_amount is not None:
            facility.limit_amount = data.limit_amount
        # The (possibly new) currency decides the minor unit the limit must fit.
        self._check_amount(facility.limit_amount, facility.currency)
        if "name" in sent and data.name is not None:
            facility.name = data.name
        for name in ("tenor_days", "interest_rate_pct", "sanctioned_on", "review_on", "notes"):
            if name in sent:
                setattr(facility, name, getattr(data, name))
        self._check_review(facility.sanctioned_on, facility.review_on)
        changes = changes_between(before, _snapshot(facility))
        if not changes:
            return await self._fresh(facility)
        self._touch(facility)
        await self._r.facilities.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=facility.id,
            summary=copy.BANK_FACILITIES["updated"].format(name=facility.name)[:500],
            changes=changes,
        )
        await self._event(facility, "bank_facility.updated", fields=sorted(changes))
        return await self._fresh(facility)

    async def archive(self, facility_id: uuid.UUID, *, expected_version: int) -> None:
        """Archived, not deleted; refused while a drawdown is still outstanding (409
        `facility_has_outstanding`, answered before the version is compared)."""
        facility = await self._writable(facility_id)
        open_count = len(
            [
                d
                for d in (await self._r.facilities.drawdowns([facility.id])).get(facility.id, [])
                if DrawdownStatus(d.status) in OPEN_DRAWDOWN_STATUSES
            ]
        )
        if open_count:
            raise ConflictError(
                copy.BANK_FACILITIES["facility_has_outstanding"].format(count=open_count),
                details={"code": "facility_has_outstanding", "outstanding": open_count},
            )
        ensure_version(expected_version, facility.version)
        facility.archived_at = clock.now()
        self._touch(facility)
        await self._r.facilities.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=facility.id,
            summary=copy.BANK_FACILITIES["archived"].format(name=facility.name)[:500],
            changes={"archived_at": {"from": None, "to": facility.archived_at.isoformat()}},
        )
        await self._event(facility, "bank_facility.archived")

    async def add_drawdown(
        self,
        facility_id: uuid.UUID,
        data: DrawdownCreate,
        *,
        expected_version: int | None = None,
    ) -> BankFacilityRead:
        facility = await self._writable(facility_id)
        if expected_version is not None:
            ensure_version(expected_version, facility.version)
        if data.currency is not None and data.currency != facility.currency:
            raise _unprocessable("drawdown_currency_mismatch", currency=facility.currency)
        self._check_amount(data.amount, facility.currency)
        if data.drawn_on > tenant_today(await self._tenant()):
            raise _unprocessable("drawn_in_future")
        due_on = data.due_on or default_due_on(data.drawn_on, facility.tenor_days)
        if due_on is not None and due_on < data.drawn_on:
            raise _unprocessable("due_before_drawn")
        if data.shipment_id is not None and data.shipment_id not in (
            await self._r.lookups.live_shipments([data.shipment_id])
        ):
            raise _unprocessable("shipment_not_found")
        if (
            data.bank_submission_id is not None
            and await self._r.submissions.get(data.bank_submission_id) is None
        ):
            raise _unprocessable("bank_submission_not_found")
        # The facility row is locked, so two drawdowns can't both fit under the same headroom.
        drawn = await self._r.facilities.drawn_total(facility.id)
        headroom = max(facility.limit_amount - drawn, ZERO)
        excess = data.amount > headroom
        if excess and not data.allow_excess:
            raise UnprocessableError(
                copy.BANK_FACILITIES["facility_limit_exceeded"].format(
                    available=fmt(headroom, facility.currency)
                ),
                details={"code": "facility_limit_exceeded", "available": f"{headroom:.4f}"},
            )
        before = _snapshot(facility)
        drawdown = await self._r.facilities.add_drawdown(
            FacilityDrawdown(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                facility_id=facility.id,
                amount=data.amount,
                currency=facility.currency,
                drawn_on=data.drawn_on,
                due_on=due_on,
                reference=data.reference,
                shipment_id=data.shipment_id,
                bank_submission_id=data.bank_submission_id,
                status=DrawdownStatus.OUTSTANDING.value,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        self._touch(facility)
        await self._r.facilities.flush()
        if due_on is not None:
            zone = tenant_zone(await self._tenant())
            await self._r.timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=FACILITY_DRAWDOWN_TIMER,
                subject_type=DRAWDOWN_SUBJECT,
                subject_id=drawdown.id,
                due_at=timer_due_at(due_on, zone),
                payload={
                    "facility_id": str(facility.id),
                    "due_on": due_on.isoformat(),
                },
                dedupe_key=drawdown_timer_key(drawdown.id),
            )
        amount = fmt(drawdown.amount, facility.currency)
        changes = changes_between(before, _snapshot(facility))
        changes["drawdown"] = {"from": None, "to": str(drawdown.id)}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=facility.id,
            summary=copy.BANK_FACILITIES["drawdown_created"].format(
                facility=facility.name,
                amount=amount,
                due=_date(due_on) if due_on else copy.BANK_FACILITIES["no_due_date"],
            )[:500],
            changes=changes,
        )
        if excess:
            await self._r.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=facility.id,
                summary=copy.BANK_FACILITIES["drawdown_excess"].format(
                    facility=facility.name,
                    amount=amount,
                    available=fmt(headroom, facility.currency),
                )[:500],
                changes={"allow_excess": {"from": False, "to": True}},
            )
        await self._event(
            facility, "facility_drawdown.created", drawdown_id=str(drawdown.id), excess=excess
        )
        return await self._fresh(facility)

    async def repay(
        self,
        facility_id: uuid.UUID,
        drawdown_id: uuid.UUID,
        data: DrawdownRepay,
        *,
        expected_version: int | None = None,
    ) -> BankFacilityRead:
        facility = await self._writable(facility_id)
        drawdown = await self._r.facilities.drawdown(facility.id, drawdown_id, lock=True)
        if drawdown is None:
            raise NotFoundError(
                copy.BANK_FACILITIES["drawdown_not_found"],
                context={"drawdown_id": str(drawdown_id)},
            )
        # Status before version: repeating a repayment with the old ETag still gets this answer.
        if drawdown.status == DrawdownStatus.REPAID.value:
            raise ConflictError(
                copy.BANK_FACILITIES["drawdown_already_repaid"],
                details={"code": "drawdown_already_repaid"},
            )
        if expected_version is not None:
            ensure_version(expected_version, facility.version)
        if data.repaid_on < drawdown.drawn_on:
            raise _unprocessable("repaid_before_drawn")
        if data.repaid_on > tenant_today(await self._tenant()):
            raise _unprocessable("repaid_in_future")
        before = _snapshot(facility)
        drawdown.status = DrawdownStatus.REPAID.value
        drawdown.repaid_on = data.repaid_on
        drawdown.version += 1
        drawdown.updated_by = self._ctx.actor_id
        self._touch(facility)
        await self._r.facilities.flush()
        await self._r.timers.cancel_for_subject(DRAWDOWN_SUBJECT, drawdown.id)
        changes = changes_between(before, _snapshot(facility))
        changes["drawdown_repaid"] = {"from": None, "to": str(drawdown.id)}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=facility.id,
            summary=copy.BANK_FACILITIES["drawdown_repaid"].format(
                facility=facility.name,
                amount=fmt(drawdown.amount, facility.currency),
                date=_date(data.repaid_on),
            )[:500],
            changes=changes,
        )
        await self._event(
            facility,
            "facility_drawdown.repaid",
            drawdown_id=str(drawdown.id),
            repaid_on=data.repaid_on.isoformat(),
        )
        return await self._fresh(facility)

    # ---------------------------------------------------------------- write helpers

    async def _writable(self, facility_id: uuid.UUID) -> BankFacility:
        """The locked facility; an archived one is 409 (before any version comparison)."""
        facility = await self._r.facilities.get_one(facility_id, lock=True)
        if facility is None:
            raise NotFoundError(copy.BANK_FACILITIES["not_found"])
        if facility.archived_at is not None:
            raise _archived()
        return facility

    def _touch(self, facility: BankFacility) -> None:
        facility.version += 1
        facility.updated_by = self._ctx.actor_id

    async def _event(self, facility: BankFacility, type_: str, **extra: Any) -> None:
        await emit_event(self._ctx, self._r.events, facility, type_, **extra)

    # ================================================================ reads

    async def get(self, facility_id: uuid.UUID) -> BankFacilityRead:
        facility = await self._r.facilities.get_one(facility_id)
        if facility is None:
            raise NotFoundError(copy.BANK_FACILITIES["not_found"])
        (read,) = await self._reads([facility])
        return read

    async def list(
        self,
        *,
        bank_id: uuid.UUID | None,
        kind: FacilityKind | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> Page[BankFacilityRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._r.facilities.search(
            bank_id=bank_id,
            kind=kind.value if kind else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _fresh(self, facility: BankFacility) -> BankFacilityRead:
        await self._r.facilities.flush()
        await self._r.facilities.refresh(facility)
        (read,) = await self._reads([facility])
        return read

    async def _reads(self, rows: Sequence[BankFacility]) -> builtins.list[BankFacilityRead]:
        if not rows:
            return []
        tenant = await self._tenant()
        today = tenant_today(tenant)
        pack = pack_for(tenant)
        drawdowns = await self._r.facilities.drawdowns([r.id for r in rows])
        banks = await self._r.lookups.parties(list({r.bank_id for r in rows}))
        out: builtins.list[BankFacilityRead] = []
        for r in rows:
            mine = drawdowns.get(r.id, [])
            figures = facility_figures(
                r.limit_amount,
                [d.amount for d in mine if DrawdownStatus(d.status) in OPEN_DRAWDOWN_STATUSES],
            )
            bank = banks.get(r.bank_id)
            out.append(
                BankFacilityRead(
                    id=r.id,
                    bank_id=r.bank_id,
                    bank_name=bank.name if bank else None,
                    kind=FacilityKind(r.kind),
                    kind_label=pack.facility_label(r.kind),
                    name=r.name,
                    currency=r.currency,
                    limit_amount=r.limit_amount,
                    tenor_days=r.tenor_days,
                    interest_rate_pct=r.interest_rate_pct,
                    sanctioned_on=r.sanctioned_on,
                    review_on=r.review_on,
                    notes=r.notes,
                    drawn_amount=figures.drawn,
                    available_amount=figures.available,
                    utilised_pct=f"{figures.utilised_pct:.2f}",
                    drawdowns=[_drawdown(d, today) for d in mine],
                    archived_at=r.archived_at,
                    version=r.version,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                )
            )
        return out


async def emit_event(
    ctx: TenantContext, events: EventRepository, facility: BankFacility, type_: str, **extra: Any
) -> None:
    # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
    await events.append(
        ctx,
        type=type_,
        subject_type=SUBJECT,
        subject_id=facility.id,
        payload={
            "label": copy.BANK_FACILITY_EVENTS[type_],
            "name": facility.name,
            "kind": facility.kind,
            **extra,
        },
    )


def _drawdown(d: FacilityDrawdown, today: date) -> FacilityDrawdownRead:
    return FacilityDrawdownRead(
        id=d.id,
        facility_id=d.facility_id,
        amount=d.amount,
        currency=d.currency,
        drawn_on=d.drawn_on,
        due_on=d.due_on,
        repaid_on=d.repaid_on,
        reference=d.reference,
        shipment_id=d.shipment_id,
        bank_submission_id=d.bank_submission_id,
        status=DrawdownStatus(d.status),
        days_to_due=days_to_due(d.due_on, d.status, today),
    )
