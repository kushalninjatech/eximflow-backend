"""Bank guarantees and standby LCs (#284): issued or received security, the order, LC or customs
record it secures, its expiry and claim period, reductions, claims, extension and release.

Status moves `draft -> active -> reduced/claimed -> released/expired/cancelled`. A person asks for
`active`, `released` or `cancelled` (a table, `GUARANTEE_TRANSITIONS`); a reduction makes the
guarantee `reduced`, a claim paid makes it `claimed`, and the deadline timer
(`guarantee_timers`) makes a live one `expired` the day after its claim period ends. Alerts are
raised 30 and 7 days before expiry and when the claim period ends. The guarantee's current amount
is the amount less its reductions (the lowest reduction): it is never stored.

Finance data: reads need `finance:read`, writes `finance:write`. Events carry names and ids,
never amounts; audit entries carry them. Commission and charges are informational notes.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any

from app.core import copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.money_constants import (
    GUARANTEE_DEADLINE_TIMER,
    GUARANTEE_SUBJECT,
    GUARANTEE_TRANSITIONS,
    LIVE_GUARANTEE_STATUSES,
    ClaimResult,
    GuaranteeDeadline,
    GuaranteeDirection,
    GuaranteeEventKind,
    GuaranteeInstrument,
    GuaranteePurpose,
    GuaranteeRules,
    GuaranteeStatus,
    GuaranteeTransition,
    guarantee_timer_key,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.bank_guarantee import BankGuarantee, BankGuaranteeEvent
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_guarantee import BankGuaranteeRepository
from app.repositories.bank_submission import BankLookupRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.schemas.bank_guarantee import (
    BankGuaranteeCreate,
    BankGuaranteeRead,
    BankGuaranteeUpdate,
    GuaranteeEventCreate,
    GuaranteeEventRead,
    GuaranteeTransitionBody,
    LinkedRecord,
)
from app.schemas.pagination import Page
from app.services.payments.money import fits_minor_unit, fmt
from app.services.payments_support import tenant_today, tenant_zone
from app.validators.iso import validate_currency

SUBJECT = GUARANTEE_SUBJECT
ALERT_DAYS = (30, 7)
_AUDITED = (
    "direction",
    "instrument",
    "purpose",
    "rules",
    "amount",
    "currency",
    "issue_date",
    "expiry_date",
    "claim_period_end",
    "applicant_id",
    "beneficiary_id",
    "issuing_bank_id",
    "our_ref",
    "bank_ref",
    "sales_order_id",
    "purchase_order_id",
    "lc_id",
    "customs_declaration_id",
    "notes",
)
# Fixed once the guarantee is active: change them through events instead.
_LOCKED_WHEN_ACTIVE = ("amount", "currency", "issue_date")
_LINKS = (
    ("sales_order_id", "sales_order"),
    ("purchase_order_id", "purchase_order"),
    ("lc_id", "lc"),
    ("customs_declaration_id", "customs_declaration"),
)


# ================================================================ pure rules


def current_amount(amount: Decimal, reductions: Sequence[Decimal]) -> Decimal:
    """The amount after reductions. Each reduction is lower than the amount before it, so the
    lowest one is the latest."""
    return min([amount, *reductions])


def outstanding_amount(amount: Decimal, events: Sequence[BankGuaranteeEvent]) -> Decimal:
    """What a claim may still draw: the amount after reductions, less every paid claim. Replays the
    events oldest first (a reduction sets the new amount; a paid claim draws from it)."""
    now = amount
    for e in events:
        if e.amount is None:
            continue
        if e.kind == GuaranteeEventKind.REDUCTION.value:
            now = min(now, e.amount)
        elif e.kind == GuaranteeEventKind.CLAIM.value and e.result == ClaimResult.PAID.value:
            now = max(now - e.amount, Decimal(0))
    return now


def times_out(status: GuaranteeStatus, outstanding: Decimal) -> bool:
    """Whether the deadline timers still apply: a live guarantee, or a claimed one that has paid
    out only part of its amount (the rest can still lapse)."""
    return status in LIVE_GUARANTEE_STATUSES or (
        status == GuaranteeStatus.CLAIMED and outstanding > 0
    )


def pending_claims(events: Sequence[BankGuaranteeEvent]) -> int:
    """Claims still waiting for a result: each paid or refused result settles one pending claim."""
    pending = sum(1 for e in events if e.kind == "claim" and e.result == ClaimResult.PENDING.value)
    settled = sum(
        1
        for e in events
        if e.kind == "claim" and e.result in (ClaimResult.PAID.value, ClaimResult.REFUSED.value)
    )
    return max(pending - settled, 0)


def days_to_expiry(expiry: date, today: date) -> int:
    """Days from `today` to the expiry date; negative once it has passed."""
    return (expiry - today).days


def claim_end(expiry: date, claim_period_end: date | None) -> date:
    """The day the claim period ends: the expiry date itself when no claim period was given."""
    return claim_period_end or expiry


def final_day(expiry: date, claim_period_end: date | None) -> date:
    """The last day a claim can be made (the claim period may end after, or before, the expiry)."""
    return max(expiry, claim_end(expiry, claim_period_end))


def deadline_dates(expiry: date, claim_period_end: date | None) -> dict[GuaranteeDeadline, date]:
    """The day each deadline falls on. `lapse` is the day after the last claim day: only then does
    a live guarantee become expired."""
    return {
        GuaranteeDeadline.EXPIRY_30: expiry - timedelta(days=30),
        GuaranteeDeadline.EXPIRY_7: expiry - timedelta(days=7),
        GuaranteeDeadline.CLAIM_END: claim_end(expiry, claim_period_end),
        GuaranteeDeadline.LAPSE: final_day(expiry, claim_period_end) + timedelta(days=1),
    }


def timer_due_at(on: date, zone: tzinfo) -> datetime:
    """A deadline fires at 00:00 in the workspace's zone on its day, as UTC."""
    return datetime.combine(on, time(0), tzinfo=zone).astimezone(UTC)


# ================================================================ helpers


def _unprocessable(code: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.BANK_GUARANTEES[code].format(**params), details={"code": code})


def _conflict(code: str, **params: str) -> ConflictError:
    return ConflictError(copy.BANK_GUARANTEES[code].format(**params), details={"code": code})


def label_of(g: BankGuarantee) -> str:
    return g.our_ref or g.bank_ref or copy.BANK_GUARANTEES["label"]


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")


def _snapshot(g: BankGuarantee) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(g, name)
        if isinstance(value, Decimal):
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str | int):
            value = str(value)
        out[name] = value
    return out


class BankGuaranteeRepositories:
    """What the service reads and writes, passed in by `get_bank_guarantee_service`."""

    def __init__(
        self,
        *,
        guarantees: BankGuaranteeRepository,
        lookups: BankLookupRepository,
        tenants: TenantRepository,
        timers: TimerRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self.guarantees = guarantees
        self.lookups = lookups
        self.tenants = tenants
        self.timers = timers
        self.audit = audit
        self.events = events


class BankGuaranteeService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: BankGuaranteeRepositories,
        *,
        permissions: frozenset[Permission],
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._tenant_row: Tenant | None = None

    async def _tenant(self) -> Tenant | None:
        if self._tenant_row is None:
            self._tenant_row = await self._r.tenants.get(self._ctx.tenant_id)
        return self._tenant_row

    # ================================================================ checks

    async def _check_parties(
        self, applicant_id: uuid.UUID, beneficiary_id: uuid.UUID, bank_id: uuid.UUID
    ) -> None:
        found = await self._r.lookups.parties([applicant_id, beneficiary_id, bank_id])
        for pid in (applicant_id, beneficiary_id):
            party = found.get(pid)
            if party is None or party.archived:
                raise _unprocessable("party_not_found")
        bank = found.get(bank_id)
        if bank is None or bank.archived:
            raise _unprocessable("bank_not_found")
        if PartyRole.BANK.value not in bank.roles:
            raise _unprocessable("party_role_mismatch", name=bank.name)

    @staticmethod
    def _check_money(amount: Decimal, currency: str) -> None:
        if not validate_currency(currency).ok:
            raise _unprocessable("currency_invalid")
        if not fits_minor_unit(amount, currency):
            raise _unprocessable("amount_precision", currency=currency)

    @staticmethod
    def _check_dates(g: BankGuarantee) -> None:
        if g.expiry_date < g.issue_date:
            raise _unprocessable("expiry_before_issue")
        if g.claim_period_end is not None and g.claim_period_end < g.issue_date:
            raise _unprocessable("claim_period_before_issue")

    async def _check_link(self, g: BankGuarantee) -> None:
        """At most one linked record, and it exists (422 `linked_record_invalid`)."""
        given = [(col, getattr(g, col)) for col, _ in _LINKS if getattr(g, col) is not None]
        if len(given) > 1:
            raise _unprocessable("linked_record_invalid")
        if not given:
            return
        column, value = given[0]
        found = await self._link_refs(column, [value])
        if value not in found:
            raise _unprocessable("linked_record_invalid")

    async def _link_refs(
        self, column: str, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str | None]:
        repo = self._r.guarantees
        if column == "sales_order_id":
            return dict(await repo.sales_orders(ids))
        if column == "purchase_order_id":
            return dict(await repo.purchase_orders(ids))
        if column == "lc_id":
            return await repo.letters_of_credit(ids)
        return await repo.customs_declarations(ids)

    # ================================================================ writes

    async def create(self, data: BankGuaranteeCreate) -> BankGuaranteeRead:
        g = BankGuarantee(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            direction=data.direction.value,
            instrument=data.instrument.value,
            purpose=data.purpose.value,
            rules=data.rules.value,
            amount=data.amount,
            currency=data.currency,
            issue_date=data.issue_date,
            expiry_date=data.expiry_date,
            claim_period_end=data.claim_period_end,
            applicant_id=data.applicant_id,
            beneficiary_id=data.beneficiary_id,
            issuing_bank_id=data.issuing_bank_id,
            our_ref=data.our_ref,
            bank_ref=data.bank_ref,
            sales_order_id=data.sales_order_id,
            purchase_order_id=data.purchase_order_id,
            lc_id=data.lc_id,
            customs_declaration_id=data.customs_declaration_id,
            status=GuaranteeStatus.DRAFT.value,
            notes=data.notes,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        await self._check_parties(data.applicant_id, data.beneficiary_id, data.issuing_bank_id)
        self._check_money(g.amount, g.currency)
        self._check_dates(g)
        await self._check_link(g)
        await self._r.guarantees.add(g)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=g.id,
            summary=copy.BANK_GUARANTEES["created"].format(
                label=label_of(g), amount=fmt(g.amount, g.currency)
            )[:500],
            changes=changes_between({}, _snapshot(g)),
        )
        await self._event(g, "bank_guarantee.created")
        return await self._fresh(g)

    async def update(
        self, guarantee_id: uuid.UUID, data: BankGuaranteeUpdate, *, expected_version: int
    ) -> BankGuaranteeRead:
        g = await self._locked(guarantee_id, GuaranteeStatus.DRAFT, GuaranteeStatus.ACTIVE)
        ensure_version(expected_version, g.version)
        before = _snapshot(g)
        sent = data.model_fields_set
        if g.status != GuaranteeStatus.DRAFT.value:
            for name in _LOCKED_WHEN_ACTIVE:
                if name in sent and getattr(data, name) != getattr(g, name):
                    raise _unprocessable("field_locked", field=name.replace("_", " "))
        for name in sent:
            value = getattr(data, name)
            if name in ("instrument", "purpose", "rules") and value is not None:
                value = value.value
            setattr(g, name, value)
        if sent & {"applicant_id", "beneficiary_id", "issuing_bank_id"}:
            await self._check_parties(g.applicant_id, g.beneficiary_id, g.issuing_bank_id)
        self._check_money(g.amount, g.currency)
        self._check_dates(g)
        if sent & {name for name, _ in _LINKS}:
            await self._check_link(g)
        changes = changes_between(before, _snapshot(g))
        if not changes:
            return await self._fresh(g)
        self._touch(g)
        await self._r.guarantees.flush()
        if g.status == GuaranteeStatus.ACTIVE.value and sent & {"expiry_date", "claim_period_end"}:
            await self._arm(g)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=g.id,
            summary=copy.BANK_GUARANTEES["updated"].format(label=label_of(g))[:500],
            changes=changes,
        )
        await self._event(g, "bank_guarantee.updated", fields=sorted(changes))
        return await self._fresh(g)

    async def transition(
        self, guarantee_id: uuid.UUID, data: GuaranteeTransitionBody, *, expected_version: int
    ) -> BankGuaranteeRead:
        g = await self._r.guarantees.get_one(guarantee_id, lock=True)
        if g is None:
            raise NotFoundError(copy.BANK_GUARANTEES["not_found"])
        status = GuaranteeStatus(g.status)
        # Status before version: repeating a move with the old ETag still gets this answer.
        if data.to not in GUARANTEE_TRANSITIONS[status]:
            raise _conflict("transition_not_allowed", status=status.value, to=data.to.value)
        if data.to == GuaranteeTransition.CANCELLED and not data.reason:
            raise _unprocessable("reason_required")
        ensure_version(expected_version, g.version)
        today = tenant_today(await self._tenant())
        if data.to == GuaranteeTransition.ACTIVE:
            await self._set_status(g, GuaranteeStatus.ACTIVE, "activated", reason=None)
            await self._arm(g)
        elif data.to == GuaranteeTransition.RELEASED:
            await self._release(g, today, data.reason)
        else:
            await self._set_status(g, GuaranteeStatus.CANCELLED, "cancelled", reason=data.reason)
            await self._r.timers.cancel_for_subject(SUBJECT, g.id)
        return await self._fresh(g)

    async def add_event(
        self, guarantee_id: uuid.UUID, data: GuaranteeEventCreate, *, expected_version: int
    ) -> BankGuaranteeRead:
        g = await self._r.guarantees.get_one(guarantee_id, lock=True)
        if g is None:
            raise NotFoundError(copy.BANK_GUARANTEES["not_found"])
        status = GuaranteeStatus(g.status)
        kind = data.kind
        allowed = {
            GuaranteeEventKind.REDUCTION: LIVE_GUARANTEE_STATUSES,
            GuaranteeEventKind.EXTENSION: LIVE_GUARANTEE_STATUSES,
            GuaranteeEventKind.CLAIM: LIVE_GUARANTEE_STATUSES
            | {GuaranteeStatus.CLAIMED, GuaranteeStatus.EXPIRED},
            GuaranteeEventKind.RELEASE: frozenset(
                s for s, to in GUARANTEE_TRANSITIONS.items() if GuaranteeTransition.RELEASED in to
            ),
        }[kind]
        if status not in allowed:
            raise _conflict("event_not_allowed", status=status.value, kind=kind.value)
        ensure_version(expected_version, g.version)
        if data.on_date < g.issue_date and kind != GuaranteeEventKind.EXTENSION:
            raise _unprocessable("event_before_issue")
        self._check_fields(data)
        history = (await self._r.guarantees.events([g.id])).get(g.id, [])
        if status == GuaranteeStatus.EXPIRED and pending_claims(history) == 0:
            # A lapsed guarantee takes only the result of a claim made within the claim period.
            raise _conflict("event_not_allowed", status=status.value, kind=kind.value)
        now_amount = outstanding_amount(g.amount, history)
        if kind == GuaranteeEventKind.RELEASE:
            await self._release(g, data.on_date, data.note, event_note=data.note)
            return await self._fresh(g)
        if kind == GuaranteeEventKind.REDUCTION:
            assert data.amount is not None  # _check_fields
            self._check_money(data.amount, g.currency)
            if data.amount >= now_amount:
                raise _unprocessable("reduction_not_lower", current=fmt(now_amount, g.currency))
            await self._record(g, data)
            await self._set_status(
                g,
                GuaranteeStatus.REDUCED,
                "reduced",
                reason=None,
                amount=fmt(data.amount, g.currency),
            )
        elif kind == GuaranteeEventKind.CLAIM:
            assert data.amount is not None  # _check_fields
            assert data.result is not None
            self._check_money(data.amount, g.currency)
            if data.amount > now_amount:
                raise _unprocessable("claim_exceeds_amount", current=fmt(now_amount, g.currency))
            await self._record(g, data)
            paid = data.result == ClaimResult.PAID
            await self._set_status(
                g,
                GuaranteeStatus.CLAIMED if paid else status,
                "claimed",
                reason=None,
                amount=fmt(data.amount, g.currency),
                result=data.result.value,
            )
            if paid and now_amount - data.amount <= 0:
                # A part-paid claim keeps the timers: the rest of the guarantee can still lapse.
                await self._r.timers.cancel_for_subject(SUBJECT, g.id)
        else:
            if data.on_date <= g.expiry_date:
                raise _unprocessable("extension_not_later", expiry=_date(g.expiry_date))
            await self._record(g, data)
            old_expiry, g.expiry_date = g.expiry_date, data.on_date
            await self._set_status(
                g, status, "extended", reason=None, date=_date(data.on_date), expiry_from=old_expiry
            )
            await self._arm(g)
        return await self._fresh(g)

    def _check_fields(self, data: GuaranteeEventCreate) -> None:
        kind = data.kind
        needs_amount = kind in (GuaranteeEventKind.REDUCTION, GuaranteeEventKind.CLAIM)
        if needs_amount and data.amount is None:
            raise _unprocessable("amount_required", kind=kind.value)
        if not needs_amount and data.amount is not None:
            raise _unprocessable("event_invalid", kind=kind.value)
        if kind == GuaranteeEventKind.CLAIM and data.result is None:
            raise _unprocessable("result_required")
        if kind != GuaranteeEventKind.CLAIM and data.result is not None:
            raise _unprocessable("event_invalid", kind=kind.value)

    # ---------------------------------------------------------------- write helpers

    async def _locked(self, guarantee_id: uuid.UUID, *statuses: GuaranteeStatus) -> BankGuarantee:
        """The locked guarantee; one in another status is 409 (before any version comparison)."""
        g = await self._r.guarantees.get_one(guarantee_id, lock=True)
        if g is None:
            raise NotFoundError(copy.BANK_GUARANTEES["not_found"])
        if GuaranteeStatus(g.status) not in statuses:
            raise _conflict("not_editable", status=g.status)
        return g

    def _touch(self, g: BankGuarantee) -> None:
        g.version += 1
        g.updated_by = self._ctx.actor_id

    async def _record(self, g: BankGuarantee, data: GuaranteeEventCreate) -> BankGuaranteeEvent:
        return await self._r.guarantees.add_event(
            BankGuaranteeEvent(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                guarantee_id=g.id,
                kind=data.kind.value,
                on_date=data.on_date,
                amount=data.amount,
                result=data.result.value if data.result else None,
                note=data.note,
                created_by=self._ctx.actor_id,
            )
        )

    async def _set_status(
        self,
        g: BankGuarantee,
        to: GuaranteeStatus,
        key: str,
        *,
        reason: str | None,
        expiry_from: date | None = None,
        **params: str,
    ) -> None:
        """Move to `to` (or stay), bump the version, audit and announce it."""
        before = g.status
        g.status = to.value
        if reason is not None:
            g.status_reason = reason
        self._touch(g)
        await self._r.guarantees.flush()
        changes: dict[str, Any] = {}
        if before != g.status:
            changes["status"] = {"from": before, "to": g.status}
        if reason is not None:
            changes["status_reason"] = {"from": None, "to": reason}
        if expiry_from is not None:
            changes["expiry_date"] = {
                "from": expiry_from.isoformat(),
                "to": g.expiry_date.isoformat(),
            }
        for name, value in params.items():
            changes[name] = {"from": None, "to": value}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=g.id,
            summary=copy.BANK_GUARANTEES[key].format(label=label_of(g), **params)[:500],
            changes=changes,
        )
        await self._event(g, f"bank_guarantee.{key}")

    async def _release(
        self, g: BankGuarantee, on: date, reason: str | None, *, event_note: str | None = None
    ) -> None:
        await self._r.guarantees.add_event(
            BankGuaranteeEvent(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                guarantee_id=g.id,
                kind=GuaranteeEventKind.RELEASE.value,
                on_date=on,
                note=event_note or reason,
                created_by=self._ctx.actor_id,
            )
        )
        await self._set_status(g, GuaranteeStatus.RELEASED, "released", reason=reason)
        await self._r.timers.cancel_for_subject(SUBJECT, g.id)

    async def _arm(self, g: BankGuarantee) -> None:
        """(Re)schedule the deadline timers of a live guarantee: the older ones are cancelled,
        alerts whose day has passed are skipped, and each carries its own dedupe key."""
        await self._r.timers.cancel_for_subject(SUBJECT, g.id)
        if GuaranteeStatus(g.status) not in LIVE_GUARANTEE_STATUSES:
            return
        tenant = await self._tenant()
        zone, today = tenant_zone(tenant), tenant_today(tenant)
        for threshold, on in deadline_dates(g.expiry_date, g.claim_period_end).items():
            if threshold != GuaranteeDeadline.LAPSE and on < today:
                continue
            await self._r.timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=GUARANTEE_DEADLINE_TIMER,
                subject_type=SUBJECT,
                subject_id=g.id,
                due_at=timer_due_at(on, zone),
                payload={"threshold": threshold.value, "on": on.isoformat()},
                dedupe_key=guarantee_timer_key(g.id, threshold.value, on.isoformat()),
                rearm=True,
            )

    async def _event(self, g: BankGuarantee, type_: str, **extra: Any) -> None:
        await emit_event(self._ctx, self._r.events, g, type_, **extra)

    # ================================================================ reads

    async def get(self, guarantee_id: uuid.UUID) -> BankGuaranteeRead:
        g = await self._r.guarantees.get_one(guarantee_id)
        if g is None:
            raise NotFoundError(copy.BANK_GUARANTEES["not_found"])
        (read,) = await self._reads([g])
        return read

    async def list(
        self,
        *,
        direction: GuaranteeDirection | None,
        status: GuaranteeStatus | None,
        expiring_within_days: int | None,
        linked_record: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[BankGuaranteeRead]:
        today = tenant_today(await self._tenant())
        rows, next_cursor = await self._r.guarantees.search(
            direction=direction.value if direction else None,
            status=status.value if status else None,
            expiring_on_or_before=(
                today + timedelta(days=expiring_within_days)
                if expiring_within_days is not None
                else None
            ),
            today=today,
            linked_record=linked_record,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _fresh(self, g: BankGuarantee) -> BankGuaranteeRead:
        await self._r.guarantees.flush()
        await self._r.guarantees.refresh(g)
        (read,) = await self._reads([g])
        return read

    async def _reads(self, rows: Sequence[BankGuarantee]) -> builtins.list[BankGuaranteeRead]:
        if not rows:
            return []
        today = tenant_today(await self._tenant())
        events = await self._r.guarantees.events([r.id for r in rows])
        party_ids = list(
            {pid for r in rows for pid in (r.applicant_id, r.beneficiary_id, r.issuing_bank_id)}
        )
        names = {k: v.name for k, v in (await self._r.lookups.parties(party_ids)).items()}
        refs: dict[str, dict[uuid.UUID, str | None]] = {}
        for column, _ in _LINKS:
            ids = [getattr(r, column) for r in rows if getattr(r, column) is not None]
            refs[column] = await self._link_refs(column, ids)
        out: builtins.list[BankGuaranteeRead] = []
        for r in rows:
            mine = events.get(r.id, [])
            linked = None
            for column, type_ in _LINKS:
                value = getattr(r, column)
                if value is not None:
                    linked = LinkedRecord(type=type_, id=value, ref=refs[column].get(value))
            out.append(
                BankGuaranteeRead(
                    id=r.id,
                    direction=GuaranteeDirection(r.direction),
                    instrument=GuaranteeInstrument(r.instrument),
                    purpose=GuaranteePurpose(r.purpose),
                    rules=GuaranteeRules(r.rules),
                    amount=r.amount,
                    current_amount=outstanding_amount(r.amount, mine),
                    currency=r.currency,
                    issue_date=r.issue_date,
                    expiry_date=r.expiry_date,
                    claim_period_end=r.claim_period_end,
                    applicant_id=r.applicant_id,
                    applicant_name=names.get(r.applicant_id),
                    beneficiary_id=r.beneficiary_id,
                    beneficiary_name=names.get(r.beneficiary_id),
                    issuing_bank_id=r.issuing_bank_id,
                    issuing_bank_name=names.get(r.issuing_bank_id),
                    our_ref=r.our_ref,
                    bank_ref=r.bank_ref,
                    sales_order_id=r.sales_order_id,
                    purchase_order_id=r.purchase_order_id,
                    lc_id=r.lc_id,
                    customs_declaration_id=r.customs_declaration_id,
                    linked=linked,
                    status=GuaranteeStatus(r.status),
                    status_reason=r.status_reason,
                    notes=r.notes,
                    days_to_expiry=days_to_expiry(r.expiry_date, today),
                    events=[_event_read(e) for e in mine],
                    archived_at=r.archived_at,
                    version=r.version,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                )
            )
        return out


async def emit_event(
    ctx: TenantContext, events: EventRepository, g: BankGuarantee, type_: str, **extra: Any
) -> None:
    # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
    await events.append(
        ctx,
        type=type_,
        subject_type=SUBJECT,
        subject_id=g.id,
        payload={
            "label": copy.BANK_GUARANTEE_EVENTS[type_],
            "ref": label_of(g),
            "direction": g.direction,
            **extra,
        },
    )


def _event_read(e: BankGuaranteeEvent) -> GuaranteeEventRead:
    return GuaranteeEventRead(
        id=e.id,
        guarantee_id=e.guarantee_id,
        kind=GuaranteeEventKind(e.kind),
        on_date=e.on_date,
        amount=e.amount,
        result=ClaimResult(e.result) if e.result else None,
        note=e.note,
        created_at=e.created_at,
    )
