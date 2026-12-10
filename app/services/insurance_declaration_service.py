"""Insurance declarations per shipment under a marine policy (ADR 0354 "Declarations"; INS-01,
SHP-03).

Every insured shipment is declared to the insurer before sailing, or within the policy's window;
a late or missing declaration can void cover. The person declares outside EximFlow (email or the
insurer's portal) and records it here: this service sends nothing (hard rule 2). The insured value
and premium are computed on the server from the policy's terms (`insurance_maths`), never taken
from the client, and only while the declaration is a draft; declaring freezes them.

Lifecycle: `draft -> declared -> certified`; a draft or declared one may be `cancelled` (reason).
Finance data: `finance:read` to read, `finance:write` to write. Writes take `If-Match` and are
audited with an `insurance_declaration.*` event that carries the reference and status, never
amounts. `late` is computed on read from the policy's declare-within days.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.insurance_constants import MARINE_KINDS
from app.core.shipment_constants import IncotermCode
from app.core.tenancy import TenantContext
from app.models.insurance import InsurancePolicy
from app.models.insurance_declaration import (
    COUNTED_STATUSES,
    DECLARATION_TRANSITIONS,
    InsuranceDeclaration,
    InsuranceDeclarationStatus,
)
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.insurance_declaration import (
    InsuranceDeclarationRepository,
)
from app.schemas.insurance import MarineTerms, Money
from app.schemas.insurance_declaration import (
    InsuranceDeclarationCreate,
    InsuranceDeclarationRead,
    InsuranceDeclarationToCancelled,
    InsuranceDeclarationTransition,
    InsuranceDeclarationUpdate,
    ToCertified,
)
from app.schemas.pagination import Page
from app.services import insurance_maths
from app.services.payments.money import fits_minor_unit
from app.services.payments_support import tenant_zone
from app.services.subject_access import ensure_not_archived

T = copy.INSURANCE_DECLARATIONS
SUBJECT = "insurance_declaration"
SERIES = "insurance_declaration_ref"
_AUDITED = (
    "policy_no",
    "shipment_ref",
    "buyer_name",
    "origin",
    "destination",
    "mode",
    "departure_date",
    "goods_description",
    "incoterm",
    "invoice_value",
    "freight",
    "cif_value",
    "uplift_pct",
    "insured_value",
    "rate_pct",
    "premium",
    "status",
    "certificate_no",
    "cancel_reason",
    "declared_at",
    "declared_by_name",
)


class Numbering(Protocol):
    async def next(self, key: str, *, entity_id: uuid.UUID | None = None) -> str: ...


@dataclass(frozen=True)
class DeclarationRepositories:
    declarations: InsuranceDeclarationRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository


def _unprocessable(code: str, **values: object) -> UnprocessableError:
    return UnprocessableError(T[code].format(**values), details={"code": code, **values})


def _conflict(code: str, **values: object) -> ConflictError:
    return ConflictError(T[code].format(**values), details={"code": code, **values})


def _marine(policy: InsurancePolicy) -> MarineTerms:
    return MarineTerms.model_validate(policy.marine)


class InsuranceDeclarationService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: DeclarationRepositories,
        numbering: Numbering,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering

    # ================================================================ writes

    async def create(self, data: InsuranceDeclarationCreate) -> InsuranceDeclarationRead:
        policy = await self._usable_policy(data.policy_id)
        marine = _marine(policy)
        self._check_covers(policy, marine, data.departure_date, data.mode.value)
        facts = await self._r.declarations.shipment_facts(data.shipment_id)
        if facts is None:
            raise NotFoundError(T["shipment_not_found"])
        existing = await self._r.declarations.live_for_shipment(data.shipment_id)
        if existing is not None:
            raise _conflict("declaration_exists", ref=existing.ref)
        figures = self._figures(
            policy,
            marine,
            incoterm=data.incoterm,
            invoice=data.invoice_value,
            freight=data.freight,
            uplift_pct=data.uplift_pct,
        )
        row = InsuranceDeclaration(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            ref=await self._numbering.next(SERIES, entity_id=facts.entity_id),
            policy_id=policy.id,
            shipment_id=facts.id,
            buyer_name=_filled("buyer_name", data.buyer_name, facts.buyer),
            origin=_filled(
                "origin",
                data.origin,
                _place(facts.pol, facts.place_of_receipt, facts.origin_country),
            ),
            destination=_filled(
                "destination",
                data.destination,
                _place(facts.pod, facts.place_of_delivery, facts.destination_country),
            ),
            mode=data.mode.value,
            departure_date=data.departure_date,
            goods_description=_filled("goods_description", data.goods_description, facts.goods),
            incoterm=data.incoterm.value,
            status=InsuranceDeclarationStatus.DRAFT.value,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
            **figures,
        )
        row = await self._r.declarations.add(row)
        read = await self._fresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T["created"].format(ref=row.ref, shipment_ref=facts.ref)[:500],
            changes=changes_between({}, _snapshot(read)),
        )
        await self._event(row, "insurance_declaration.created")
        return read

    async def update(
        self,
        declaration_id: uuid.UUID,
        data: InsuranceDeclarationUpdate,
        *,
        expected_version: int,
    ) -> InsuranceDeclarationRead:
        row = await self._writable(declaration_id)
        ensure_version(expected_version, row.version)
        if row.status != InsuranceDeclarationStatus.DRAFT.value:
            raise _conflict("declaration_not_draft")
        before = (await self._reads([row]))[0]
        sent = data.model_fields_set
        policy = await self._usable_policy(row.policy_id)
        marine = _marine(policy)
        mode = data.mode.value if data.mode is not None else row.mode
        departure = data.departure_date or row.departure_date
        self._check_covers(policy, marine, departure, mode)
        incoterm = data.incoterm or IncotermCode(row.incoterm)
        invoice = data.invoice_value or Money(
            amount=row.invoice_amount, currency=row.invoice_currency
        )
        if "freight" in sent:  # an explicit null clears it
            freight = data.freight
        elif row.freight_amount is not None and row.freight_currency is not None:
            freight = Money(amount=row.freight_amount, currency=row.freight_currency)
        else:
            freight = None
        figures = self._figures(
            policy,
            marine,
            incoterm=incoterm,
            invoice=invoice,
            freight=freight,
            uplift_pct=data.uplift_pct if "uplift_pct" in sent else row.uplift_pct,
        )
        for name in ("buyer_name", "origin", "destination", "goods_description"):
            if name in sent and getattr(data, name) is not None:
                setattr(row, name, getattr(data, name))
        row.mode = mode
        row.departure_date = departure
        row.incoterm = incoterm.value
        for column, value in figures.items():
            setattr(row, column, value)
        await self._r.declarations.flush()
        after = await self._fresh(row)
        changes = changes_between(_snapshot(before), _snapshot(after))
        if not changes:
            return after
        row.version += 1
        row.updated_by = self._ctx.actor_id
        after = await self._fresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T["updated"].format(ref=row.ref)[:500],
            changes=changes,
        )
        await self._event(row, "insurance_declaration.updated", fields=sorted(changes))
        return after

    async def transition(
        self,
        declaration_id: uuid.UUID,
        body: InsuranceDeclarationTransition,
        *,
        expected_version: int,
    ) -> InsuranceDeclarationRead:
        row = await self._writable(declaration_id)
        ensure_version(expected_version, row.version)
        current = InsuranceDeclarationStatus(row.status)
        target = InsuranceDeclarationStatus(body.to)
        if target not in DECLARATION_TRANSITIONS[current]:
            raise _conflict(
                "declaration_transition_invalid", from_status=current.value, to_status=target.value
            )
        before = (await self._reads([row]))[0]
        summary_key = target.value
        if isinstance(body, ToCertified):
            number = (body.certificate_no or "").strip()
            if not number:
                raise _unprocessable("certificate_no_required")
            row.certificate_no = number
        elif isinstance(body, InsuranceDeclarationToCancelled):
            row.cancel_reason = body.reason
        else:
            # Declaring: the policy must still cover the sailing date (its dates may have been
            # edited since the draft), and the figures are frozen from here on.
            policy = await self._usable_policy(row.policy_id)
            self._check_covers(policy, _marine(policy), row.departure_date, row.mode)
            row.declared_at = clock.now()
            row.declared_by = self._ctx.actor_id
            row.declare_within_days = _marine(policy).declare_within_days
        row.status = target.value
        row.version += 1
        row.updated_by = self._ctx.actor_id
        after = await self._fresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T[summary_key].format(ref=row.ref, certificate_no=row.certificate_no or "")[
                :500
            ],
            changes=changes_between(_snapshot(before), _snapshot(after)),
        )
        await self._event(row, f"insurance_declaration.{target.value}", late=after.late)
        return after

    async def archive(self, declaration_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive, not delete (ADR 0074): a draft or cancelled declaration only."""
        row = await self._writable(declaration_id)
        ensure_version(expected_version, row.version)
        if row.status not in (
            InsuranceDeclarationStatus.DRAFT.value,
            InsuranceDeclarationStatus.CANCELLED.value,
        ):
            raise _conflict("declaration_not_archivable")
        at = clock.now()
        row.archived_at = at
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.declarations.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T["archived"].format(ref=row.ref)[:500],
            changes={"archived_at": {"from": None, "to": at.isoformat()}},
        )
        await self._event(row, "insurance_declaration.archived")

    # ================================================================ reads

    async def get(self, declaration_id: uuid.UUID) -> InsuranceDeclarationRead:
        row = await self._r.declarations.get_one(declaration_id)
        if row is None:
            raise NotFoundError(T["not_found"])
        return (await self._reads([row]))[0]

    async def list(
        self,
        *,
        q: str | None,
        policy_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        status: InsuranceDeclarationStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[InsuranceDeclarationRead]:
        rows, next_cursor = await self._r.declarations.search(
            q=q,
            policy_id=policy_id,
            shipment_id=shipment_id,
            status=status,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    # ================================================================ helpers

    async def _usable_policy(self, policy_id: uuid.UUID) -> InsurancePolicy:
        """A live marine policy of this workspace (404 / 409 `policy_not_marine`)."""
        policy = (await self._r.declarations.policies([policy_id])).get(policy_id)
        if policy is None or policy.archived_at is not None:
            raise NotFoundError(T["policy_not_found"])
        if policy.kind not in {k.value for k in MARINE_KINDS} or policy.marine is None:
            raise _conflict("policy_not_marine", policy_no=policy.policy_no)
        return policy

    @staticmethod
    def _check_covers(
        policy: InsurancePolicy, marine: MarineTerms, departure: date, mode: str
    ) -> None:
        if not policy.valid_from <= departure <= policy.valid_to:
            raise _conflict(
                "policy_not_valid_on_date",
                policy_no=policy.policy_no,
                valid_from=policy.valid_from.isoformat(),
                valid_to=policy.valid_to.isoformat(),
                departure=departure.isoformat(),
            )
        if mode not in {m.value for m in marine.modes}:
            raise _conflict("mode_not_covered", policy_no=policy.policy_no, mode=mode)

    @staticmethod
    def _figures(
        policy: InsurancePolicy,
        marine: MarineTerms,
        *,
        incoterm: IncotermCode,
        invoice: Money,
        freight: Money | None,
        uplift_pct: Decimal | None,
    ) -> dict[str, Any]:
        """The column values a declaration's money is made of, computed from the policy's terms:
        the policy's currency for everything (422 `declaration_currency_mismatch` otherwise)."""
        currency = policy.currency
        sent = [invoice] if freight is None else [invoice, freight]
        if any(m.currency != currency for m in sent):
            raise _unprocessable("declaration_currency_mismatch", currency=currency)
        if any(not fits_minor_unit(m.amount, currency) for m in sent):
            raise _unprocessable("amount_precision", currency=currency)
        if insurance_maths.needs_freight(incoterm) and freight is None:
            raise _unprocessable("freight_required", incoterm=incoterm.value)
        uplift = marine.uplift_pct if uplift_pct is None else uplift_pct
        declared = insurance_maths.declare(
            incoterm=incoterm,
            invoice=invoice.amount,
            freight=freight.amount if freight else None,
            currency=currency,
            uplift_pct=uplift,
            rate_pct=marine.rate_pct,
            min_premium=marine.min_premium.amount if marine.min_premium else None,
        )
        return {
            "invoice_amount": invoice.amount,
            "invoice_currency": invoice.currency,
            "freight_amount": freight.amount if freight else None,
            "freight_currency": freight.currency if freight else None,
            "cif_amount": declared.cif,
            "insured_amount": declared.insured,
            "premium_amount": declared.premium,
            "currency": currency,
            "uplift_pct": uplift,
            "rate_pct": marine.rate_pct,
        }

    async def _writable(self, declaration_id: uuid.UUID) -> InsuranceDeclaration:
        """Order of answers (ADR 0074): 404, archived (409), then the version."""
        row = await self._r.declarations.get_one(declaration_id, lock=True)
        if row is None:
            raise NotFoundError(T["not_found"])
        ensure_not_archived(row.archived_at)
        return row

    async def _fresh(self, row: InsuranceDeclaration) -> InsuranceDeclarationRead:
        await self._r.declarations.flush()
        await self._r.declarations.refresh(row)
        return (await self._reads([row]))[0]

    async def _reads(
        self, rows: Sequence[InsuranceDeclaration]
    ) -> builtins.list[InsuranceDeclarationRead]:
        if not rows:
            return []
        repo = self._r.declarations
        policies = await repo.policies([r.policy_id for r in rows])
        refs = await repo.shipment_refs([r.shipment_id for r in rows])
        usage = await repo.usage(list(policies))
        names = await repo.user_names([r.declared_by for r in rows if r.declared_by])
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        zone = tenant_zone(tenant)
        today = clock.now().astimezone(zone).date()
        out: builtins.list[InsuranceDeclarationRead] = []
        for r in rows:
            policy = policies[r.policy_id]
            marine = _marine(policy)
            out.append(
                _read(
                    r,
                    policy_no=policy.policy_no,
                    shipment_ref=refs.get(r.shipment_id, ""),
                    declared_by_name=names.get(r.declared_by) if r.declared_by else None,
                    late=_late(
                        r,
                        r.declare_within_days
                        if r.declare_within_days is not None
                        else marine.declare_within_days,
                        today,
                        zone,
                    ),
                    over=_over_limit(r, marine, usage[policy.id].declared_total),
                )
            )
        return out

    async def _event(self, row: InsuranceDeclaration, type_: str, **extra: Any) -> None:
        # No amounts in events: the activity feed is workspace-wide.
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "label": copy.INSURANCE_DECLARATION_EVENTS[type_],
                "ref": row.ref,
                "shipment_id": str(row.shipment_id),
                "status": row.status,
                **extra,
            },
        )


def _place(*candidates: str | None) -> str | None:
    return next((c.strip()[:120] for c in candidates if c and c.strip()), None)


def _filled(field: str, given: str | None, derived: str | None) -> str:
    """What the person typed, else what the shipment says (422 `details_required` when neither)."""
    value = (given or "").strip() or (derived or "").strip()
    if not value:
        raise _unprocessable("details_required", field=field)
    return value[:5000] if field == "goods_description" else value[:120]


def _late(row: InsuranceDeclaration, within_days: int, today: date, zone: Any) -> bool:
    if row.status == InsuranceDeclarationStatus.CANCELLED.value:
        return False
    on = row.declared_at.astimezone(zone).date() if row.declared_at else today
    return insurance_maths.is_late(on, row.departure_date, within_days)


def _over_limit(
    r: InsuranceDeclaration, marine: MarineTerms, declared_total: Decimal
) -> str | None:
    """Which policy limit this declaration passes, if any (per shipment first). The annual limit
    is compared with what is declared under the policy, plus this one while it is only a draft."""
    if r.status == InsuranceDeclarationStatus.CANCELLED.value:
        return None
    if r.insured_amount > marine.per_shipment_limit.amount:
        return "per_shipment"
    if marine.annual_limit is not None:
        counted = r.status in COUNTED_STATUSES
        if (declared_total if counted else declared_total + r.insured_amount) > (
            marine.annual_limit.amount
        ):
            return "annual"
    return None


def _snapshot(read: InsuranceDeclarationRead) -> dict[str, Any]:
    return read.model_dump(mode="json", include=set(_AUDITED))


def _read(
    r: InsuranceDeclaration,
    *,
    policy_no: str,
    shipment_ref: str,
    declared_by_name: str | None,
    late: bool,
    over: str | None,
) -> InsuranceDeclarationRead:
    return InsuranceDeclarationRead(
        id=r.id,
        ref=r.ref,
        policy_id=r.policy_id,
        policy_no=policy_no,
        shipment_id=r.shipment_id,
        shipment_ref=shipment_ref,
        buyer_name=r.buyer_name,
        origin=r.origin,
        destination=r.destination,
        mode=r.mode,
        departure_date=r.departure_date,
        goods_description=r.goods_description,
        incoterm=r.incoterm,
        invoice_value=Money(amount=r.invoice_amount, currency=r.invoice_currency),
        freight=(
            Money(amount=r.freight_amount, currency=r.freight_currency)
            if r.freight_amount is not None and r.freight_currency is not None
            else None
        ),
        cif_value=Money(amount=r.cif_amount, currency=r.currency),
        uplift_pct=r.uplift_pct,
        insured_value=Money(amount=r.insured_amount, currency=r.currency),
        rate_pct=r.rate_pct,
        premium=Money(amount=r.premium_amount, currency=r.currency),
        status=InsuranceDeclarationStatus(r.status),
        certificate_no=r.certificate_no,
        declared_at=r.declared_at,
        declared_by_name=declared_by_name,
        late=late,
        over_limit=over is not None,
        over_limit_kind=over,
        cancel_reason=r.cancel_reason,
        version=r.version,
        archived_at=r.archived_at,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )
