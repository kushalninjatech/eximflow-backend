"""Realisation tracking through the tenant's country pack (ADR 0045): payment received → bank
advice (e.g. FIRA) → realisation certificate filed → issued (e.g. e-BRC).

The pack defines the stages. The first stage is recorded when a payment is matched; people record
the rest with the document's reference. When the pack's filing stage is reached the filing data is
drafted on the record for a person to submit; EximFlow never files anything (hard rule 9).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.payment_constants import RealisationStatus
from app.core.tenancy import TenantContext
from app.models.payments import Invoice, PaymentAllocation, PaymentReceived, RealisationRecord
from app.models.tenant import Tenant
from app.packs.base import RealisationFacts, RealisationScheme, StageRecorder
from app.packs.registry import get_pack
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.pagination import Page
from app.schemas.payments import RealisationRead, StageRead, StageRecord
from app.services.payments_support import (
    REALISATION,
    ShipmentSignals,
    add_months,
    pack_for,
    tenant_today,
)


def _scheme(record: RealisationRecord) -> RealisationScheme | None:
    return get_pack(record.pack_code).realisation


class RealisationService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        *,
        amounts_visible: bool,
        signals: ShipmentSignals | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._visible = amounts_visible
        self._signals = signals

    async def _tenant(self) -> Tenant | None:
        return await self._l.tenants.get(self._ctx.tenant_id)

    # ================================================================ created by matching

    async def start(
        self,
        tenant: Tenant | None,
        payment: PaymentReceived,
        pairs: Sequence[tuple[PaymentAllocation, Invoice]],
    ) -> builtins.list[uuid.UUID]:
        """One record per allocation when the tenant's pack tracks realisation for the invoice's
        trade direction. Returns the new record ids."""
        pack = pack_for(tenant)
        created: builtins.list[uuid.UUID] = []
        for allocation, invoice in pairs:
            scheme = pack.realisation_for(TradeDirection(invoice.trade_direction))
            if scheme is None:
                continue
            first = scheme.stages[0]
            declaration_ref, declaration_date = await self._declaration(invoice)
            record = await self._r.realisation.add(
                RealisationRecord(
                    tenant_id=self._ctx.tenant_id,
                    pack_code=pack.code,
                    invoice_id=invoice.id,
                    payment_id=payment.id,
                    allocation_id=allocation.id,
                    shipment_id=invoice.shipment_id,
                    currency=invoice.currency,
                    amount=allocation.invoice_amount,
                    realised_on=payment.value_date,
                    current_stage=first.code,
                    status=RealisationStatus.OPEN.value,
                    timeline=[
                        self._entry(
                            first.code, payment.value_date, payment.bank_reference, auto=True
                        )
                    ],
                    deadline=add_months(invoice.issue_date, scheme.deadline_months)
                    if scheme.deadline_months
                    else None,
                    declaration_ref=declaration_ref,
                    declaration_date=declaration_date,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
            created.append(record.id)
        return created

    async def _declaration(self, invoice: Invoice) -> tuple[str | None, date | None]:
        """The customs declaration of the invoice's shipment, if an incentive claim recorded it."""
        if invoice.shipment_id is None:
            return None, None
        for claim in await self._r.incentives.for_shipment(invoice.shipment_id):
            if claim.declaration_ref:
                return claim.declaration_ref, claim.declaration_date
        return None, None

    def _entry(
        self, stage: str, occurred_on: date, reference: str | None, *, auto: bool = False
    ) -> dict[str, Any]:
        return {
            "stage": stage,
            "occurred_on": occurred_on.isoformat(),
            "reference": reference,
            "recorded_at": clock.now().isoformat(),
            "by": "system" if auto else (str(self._ctx.actor_id) if self._ctx.actor_id else None),
        }

    # ================================================================ people record stages

    async def record_stage(
        self, record_id: uuid.UUID, data: StageRecord, *, expected_version: int | None
    ) -> RealisationRead:
        record = await self._r.realisation.get_one(record_id, lock=True)
        if record is None:
            raise NotFoundError(copy.PAYMENTS["realisation_not_found"])
        if expected_version is not None:
            ensure_version(expected_version, record.version)
        scheme = _scheme(record)
        if record.status == RealisationStatus.COMPLETE.value or scheme is None:
            raise ConflictError(
                copy.PAYMENTS["realisation_complete"], details={"code": "realisation_complete"}
            )
        stage = scheme.stage(data.stage)
        if stage is None:
            raise UnprocessableError(
                copy.PAYMENTS["stage_unknown"].format(stage=data.stage),
                details={"code": "stage_unknown"},
            )
        if stage.recorded_by is StageRecorder.PAYMENT:
            raise ConflictError(
                copy.PAYMENTS["stage_automatic"].format(stage=stage.name),
                details={"code": "stage_automatic"},
            )
        expected = scheme.stages[scheme.index(record.current_stage) + 1]
        if expected.code != stage.code:
            raise ConflictError(
                copy.PAYMENTS["stage_out_of_order"].format(expected=expected.name),
                details={"code": "stage_out_of_order", "expected": expected.code},
            )
        tenant = await self._tenant()
        occurred = data.occurred_on or tenant_today(tenant)
        if data.declaration_ref is not None:
            record.declaration_ref = data.declaration_ref
        if data.declaration_date is not None:
            record.declaration_date = data.declaration_date
        record.timeline = [*record.timeline, self._entry(stage.code, occurred, data.reference)]
        record.current_stage = stage.code
        if stage.drafts_filing and scheme.filing_draft is not None:
            record.filing_draft = scheme.filing_draft(await self._facts(record, data.reference))
        if scheme.index(stage.code) == len(scheme.stages) - 1:
            record.status = RealisationStatus.COMPLETE.value
            record.completed_at = clock.now()
        record.version += 1
        record.updated_by = self._ctx.actor_id
        await self._r.realisation.flush()
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=REALISATION,
            subject_id=record.id,
            summary=f"{stage.name}" + (f" ({data.reference})" if data.reference else ""),
            changes={
                "stage": {
                    "from": scheme.stages[scheme.index(stage.code) - 1].code,
                    "to": stage.code,
                }
            },
        )
        await self._l.events.append(
            self._ctx,
            type="realisation.stage_recorded",
            subject_type=REALISATION,
            subject_id=record.id,
            payload={
                "stage": stage.code,
                "label": copy.PAYMENT_EVENTS["realisation.stage_recorded"],
            },
        )
        if self._signals is not None:
            await self._signals.tracks(record.shipment_id)
        await self._r.realisation.refresh(record)
        return (await self._reads([record], tenant))[0]

    async def _facts(self, record: RealisationRecord, advice_ref: str | None) -> RealisationFacts:
        invoice = await self._r.invoices.get_one(record.invoice_id)
        payment = await self._r.payments.get_one(record.payment_id)
        assert invoice is not None
        assert payment is not None
        buyer = await self._l.parties.get_live(invoice.customer_id)
        return RealisationFacts(
            invoice_ref=invoice.ref,
            invoice_date=invoice.issue_date,
            invoice_currency=invoice.currency,
            invoice_amount=invoice.total_amount,
            realised_amount=record.amount,
            realised_on=record.realised_on,
            payment_reference=payment.bank_reference,
            bank_advice_ref=advice_ref,
            declaration_ref=record.declaration_ref,
            declaration_date=record.declaration_date,
            buyer_name=buyer.legal_name if buyer is not None else "",
            buyer_country=buyer.country if buyer is not None else None,
        )

    # ================================================================ read

    async def list(
        self,
        *,
        statuses: Sequence[RealisationStatus] | None,
        stage: str | None,
        invoice_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[RealisationRead]:
        rows, next_cursor = await self._r.realisation.search(
            statuses=[s.value for s in statuses] if statuses else None,
            stage=stage,
            invoice_id=invoice_id,
            shipment_id=shipment_id,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows, await self._tenant()), next_cursor=next_cursor)

    async def _reads(
        self, rows: Sequence[RealisationRecord], tenant: Tenant | None
    ) -> builtins.list[RealisationRead]:
        today = tenant_today(tenant)
        refs = await self._r.invoices.refs([r.invoice_id for r in rows])
        return [self._read(r, refs.get(r.invoice_id, (None, None))[0], today) for r in rows]

    def _read(self, r: RealisationRecord, invoice_ref: str | None, today: date) -> RealisationRead:
        scheme = _scheme(r)
        done = {e["stage"]: e for e in r.timeline}
        stages = [
            StageRead(
                code=s.code,
                name=s.name,
                recorded_by=s.recorded_by,
                reference_label=s.reference_label,
                done=s.code in done,
                occurred_on=date.fromisoformat(done[s.code]["occurred_on"])
                if s.code in done
                else None,
                reference=done[s.code].get("reference") if s.code in done else None,
            )
            for s in (scheme.stages if scheme else ())
        ]
        current = scheme.stage(r.current_stage) if scheme else None
        next_stage = None
        if scheme and r.status != RealisationStatus.COMPLETE.value:
            idx = scheme.index(r.current_stage)
            next_stage = scheme.stages[idx + 1].code if idx + 1 < len(scheme.stages) else None
        complete = r.status == RealisationStatus.COMPLETE.value
        return RealisationRead(
            id=r.id,
            pack_code=r.pack_code,
            scheme=scheme.name if scheme else None,
            invoice_id=r.invoice_id,
            invoice_ref=invoice_ref,
            payment_id=r.payment_id,
            shipment_id=r.shipment_id,
            currency=r.currency,
            amounts_visible=self._visible,
            amount=r.amount if self._visible else None,
            realised_on=r.realised_on,
            current_stage=r.current_stage,
            current_stage_label=current.name if current else r.current_stage,
            next_stage=next_stage,
            status=RealisationStatus(r.status),
            status_label=copy.REALISATION_STATUS_LABELS[r.status],
            stages=stages,
            deadline=r.deadline,
            deadline_passed=bool(r.deadline and r.deadline < today and not complete),
            declaration_ref=r.declaration_ref,
            declaration_date=r.declaration_date,
            filing_name=scheme.filing_name if scheme else None,
            filing_draft=r.filing_draft if self._visible else None,
            version=r.version,
        )
