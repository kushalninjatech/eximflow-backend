"""Export incentive claims through the tenant's country pack (ADR 0045).

The pack declares its programmes and blocker rules (IN: RoDTEP declaration missing on the shipping
bill, invoice vs shipping bill value mismatch, export manifest pending). Blockers are re-evaluated on
every write. A blocker the customs broker can fix becomes a drafted correction request to the
broker, through Approvals; nothing is ever filed for the tenant (hard rule 9). A jurisdiction
without programmes (the `_global` pack) refuses claims with a clear message.
"""

from __future__ import annotations

import builtins
import hashlib
import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Literal, Protocol

from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AuditAction, PartyRole
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.logging import get_logger
from app.core.payment_constants import (
    ISSUED_INVOICE_STATUSES,
    DeadlineSource,
    IncentiveStatus,
    InvoiceKind,
    InvoiceStatus,
)
from app.core.refund_account_constants import REFUND_BANK_BLOCKER, RefundAccountStatus
from app.core.tenancy import TenantContext
from app.models.payments import IncentiveClaim, Invoice
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.packs.base import (
    Blocker,
    BlockerAction,
    ClaimDates,
    Deadline,
    IncentiveFacts,
    IncentiveProgram,
    PayoutAccountRule,
    ProgrammeKind,
)
from app.packs.registry import get_pack
from app.repositories.payments import InvoiceFilters, PaymentLookups, PaymentRepositories
from app.schemas.approval import ProposalCreate, Reasoning
from app.schemas.pagination import Page
from app.schemas.payments import (
    BlockerRead,
    IncentiveCreate,
    IncentiveRead,
    IncentiveUpdate,
)
from app.services.approval_service import ApprovalService
from app.services.payments.money import fits_minor_unit
from app.services.payments.shipping_bills import (
    CANCELLED,
    NoShippingBills,
    ShippingBillDirectory,
    ShippingBillRef,
    single,
)
from app.services.payments_support import (
    INCENTIVE,
    ShipmentSignals,
    message_contact,
    pack_for,
    tenant_today,
)
from app.services.relief_ledger import NoReliefLedger, ReliefEntry, ReliefLedger

log = get_logger("incentives")

# Statuses a person sets as the claim moves through the government / bank process.
MANUAL_STATUSES = frozenset(
    {
        IncentiveStatus.CLAIMED,
        IncentiveStatus.SANCTIONED,
        IncentiveStatus.RECEIVED,
        IncentiveStatus.REJECTED,
        IncentiveStatus.EXPIRED,
    }
)
# Statuses computed from the blockers.
AUTO_STATUSES = frozenset({IncentiveStatus.ELIGIBLE, IncentiveStatus.BLOCKED})


# Fields the customs link may set (audited as changes on update).
_LINKED = ("customs_declaration_id", "declaration_ref", "declaration_date", "declaration_data")
# The claimed amount a filed declaration fills (#703); a person's amount is never overwritten.
_AMOUNT = ("currency", "claimed_amount", "claimed_amount_source")
PERSON = "person"
_STORED = Decimal("0.0001")  # NUMERIC(18,4)
DECLARATION = "declaration"
# What a refresh from customs may change (the deadline follows the declaration's dates).
_REFRESHED = (*_LINKED, "status", "claim_deadline", *_AMOUNT)
# --- #880 refund account: what a re-evaluation may change (the deadline follows the pack window).
_REEVALUATED = ("status", "claim_deadline", "deadline_source")
# --- end #880


# --- #881 pre-check blockers
class RefundPrecheckSource(Protocol):
    """Whether an uploaded tax return holds the claim's refund back (#881; the tax-returns
    slice implements it, injected by the dependency provider)."""

    async def blockers_for(
        self, claim: IncentiveClaim, invoice: Invoice | None
    ) -> tuple[Blocker, ...]: ...


# --- end #881


class IncentiveService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        approvals: ApprovalService | None,
        *,
        amounts_visible: bool,
        signals: ShipmentSignals | None = None,
        draft_amendments: bool = True,
        shipping_bills: ShippingBillDirectory | None = None,
        relief_ledger: ReliefLedger | None = None,
        precheck: RefundPrecheckSource | None = None,  # --- #881 pre-check blockers
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._approvals = approvals
        self._visible = amounts_visible
        self._signals = signals
        # Collections automations (ADR 0080): off, blockers are shown but no request is drafted.
        self._draft_amendments = draft_amendments
        # Customs declarations (ADR 0104 §3): the shipping bill a claim names, and its facts.
        self._bills: ShippingBillDirectory = shipping_bills or NoShippingBills()
        # Duty-relief ledgers (P1, ADR 0126) hear about every relief claim change.
        self._ledger: ReliefLedger = relief_ledger or NoReliefLedger()
        # --- #881 pre-check blockers: the uploaded tax return's check of the claim.
        self._precheck = precheck
        # --- end #881

    async def _tenant(self) -> Tenant | None:
        return await self._l.tenants.get(self._ctx.tenant_id)

    # ================================================================ write

    async def create(self, data: IncentiveCreate) -> IncentiveRead:
        tenant = await self._tenant()
        pack = pack_for(tenant)
        if not pack.incentive_programs:
            raise UnprocessableError(
                copy.PAYMENTS["no_programmes"], details={"code": "no_programmes"}
            )
        program = pack.incentive_program(data.programme_code)
        if program is None:
            raise UnprocessableError(
                copy.PAYMENTS["programme_unknown"].format(programme=data.programme_code),
                details={"code": "programme_unknown"},
            )
        shipment = await self._l.shipments.get_live(data.shipment_id)
        if shipment is None:
            raise NotFoundError(copy.PAYMENTS["shipment_not_found"])
        invoice = await self._invoice_for(shipment, data.invoice_id)
        if await self._r.incentives.for_shipment_programme(shipment.id, program.code):
            raise ConflictError(
                copy.PAYMENTS["duplicate_claim"].format(programme=program.name),
                details={"code": "duplicate_claim"},
            )
        await self._check_broker(data.broker_party_id)
        claim_type = _claim_type(program, data.claim_type)
        self._check_amounts(
            data.currency, (data.expected_amount, data.claimed_amount, data.received_amount)
        )
        claim = await self._r.incentives.add(
            IncentiveClaim(
                tenant_id=self._ctx.tenant_id,
                pack_code=pack.code,
                programme_code=program.code,
                shipment_id=shipment.id,
                invoice_id=invoice.id if invoice else None,
                declaration_ref=data.declaration_ref,
                declaration_date=data.declaration_date,
                declaration_data=dict(data.declaration_data),
                currency=data.currency,
                expected_amount=data.expected_amount,
                claimed_amount=data.claimed_amount,
                claimed_amount_source=PERSON if data.claimed_amount is not None else None,
                received_amount=data.received_amount,
                status=IncentiveStatus.ELIGIBLE.value,
                blockers=[],
                claim_type=claim_type,
                claim_deadline=data.claim_deadline,
                deadline_source=DeadlineSource.PERSON.value if data.claim_deadline else None,
                broker_party_id=data.broker_party_id,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._link(
            claim,
            program,
            declaration_id=data.customs_declaration_id,
            sent="customs_declaration_id" in data.model_fields_set,
        )
        blockers = await self._evaluate(claim, program, invoice, tenant)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=INCENTIVE,
            subject_id=claim.id,
            summary=f"{program.name} claim for {shipment.ref}",
        )
        await self._event(claim, "incentive.recorded")
        await self._after_blockers(claim, program, shipment, blockers, previous=[])
        await self._ledger_entry(claim, program)
        if self._signals is not None:
            await self._signals.tracks(claim.shipment_id)
        await self._r.incentives.refresh(claim)
        return (await self._reads([claim]))[0]

    async def update(
        self, claim_id: uuid.UUID, data: IncentiveUpdate, *, expected_version: int
    ) -> IncentiveRead:
        claim = await self._r.incentives.get_one(claim_id, lock=True)
        if claim is None:
            raise NotFoundError(copy.PAYMENTS["incentive_not_found"])
        ensure_version(expected_version, claim.version)
        program = get_pack(claim.pack_code).incentive_program(claim.programme_code)
        shipment = await self._l.shipments.get_live(claim.shipment_id)
        if program is None or shipment is None:
            raise NotFoundError(copy.PAYMENTS["incentive_not_found"])
        sent = data.model_fields_set
        changes: dict[str, Any] = {}
        deadline_before, source_before = claim.claim_deadline, claim.deadline_source
        amount_before = {f: _jsonable(getattr(claim, f)) for f in _AMOUNT}

        def put(field: str, value: object) -> None:
            before = getattr(claim, field)
            if before != value:
                changes[field] = {"from": _jsonable(before), "to": _jsonable(value)}
                setattr(claim, field, value)

        invoice: Invoice | None = None
        if "invoice_id" in sent:
            invoice = await self._invoice_for(shipment, data.invoice_id)
            put("invoice_id", invoice.id if invoice else None)
        elif claim.invoice_id is not None:
            invoice = await self._r.invoices.get_one(claim.invoice_id)
        if "broker_party_id" in sent:
            await self._check_broker(data.broker_party_id)
        for field in (
            "declaration_ref",
            "declaration_date",
            "currency",
            "expected_amount",
            "claimed_amount",
            "received_amount",
            "scrip_ref",
            "broker_party_id",
            "notes",
        ):
            if field in sent:
                put(field, getattr(data, field))
        if "claimed_amount" in sent:
            # A person's amount wins over the declaration's; null hands it back (#703).
            put("claimed_amount_source", PERSON if data.claimed_amount is not None else None)
        elif (
            "currency" in sent
            and claim.claimed_amount_source == DECLARATION
            and amount_before["currency"] != _jsonable(claim.currency)
        ):
            # The declaration's amount is in its base currency: never relabel it.
            put("claimed_amount", None)
            put("claimed_amount_source", None)
        if "claim_type" in sent:
            put("claim_type", _claim_type(program, data.claim_type))
        if "claim_deadline" in sent:
            # A date is a person's; null hands the deadline back to the pack's claim window.
            manual = data.claim_deadline is not None
            put("deadline_source", DeadlineSource.PERSON.value if manual else None)
            put("claim_deadline", data.claim_deadline)
        if "declaration_data" in sent and data.declaration_data is not None:
            put("declaration_data", dict(data.declaration_data))
        self._check_amounts(
            claim.currency, (claim.expected_amount, claim.claimed_amount, claim.received_amount)
        )
        if claim.currency is None and any(
            a is not None
            for a in (claim.expected_amount, claim.claimed_amount, claim.received_amount)
        ):
            raise UnprocessableError(
                copy.PAYMENTS["incentive_amounts_currency"],
                details={"code": "incentive_amounts_currency"},
            )
        linked_before = {f: _jsonable(getattr(claim, f)) for f in _LINKED}
        await self._link(
            claim,
            program,
            declaration_id=data.customs_declaration_id,
            sent="customs_declaration_id" in sent,
            renumbered="declaration_ref" in sent or "declaration_date" in sent,
        )
        for f in _LINKED:
            after = _jsonable(getattr(claim, f))
            if after != linked_before[f]:
                changes[f] = {"from": changes.get(f, {}).get("from", linked_before[f]), "to": after}
        # The declaration may have filled or cleared the amount: audit where it ended up.
        for f in _AMOUNT:
            after = _jsonable(getattr(claim, f))
            if after != amount_before[f]:
                changes[f] = {"from": amount_before[f], "to": after}
            else:
                changes.pop(f, None)
        previous = [b["code"] for b in claim.blockers]
        tenant = await self._tenant()
        blockers = await self._evaluate(claim, program, invoice, tenant)
        if data.status is not None and IncentiveStatus(data.status) != IncentiveStatus(
            claim.status
        ):
            target = IncentiveStatus(data.status)
            if target not in MANUAL_STATUSES:
                raise ConflictError(
                    copy.PAYMENTS["status_computed"],
                    details={"code": "status_computed"},
                )
            if target is IncentiveStatus.CLAIMED and blockers:
                raise ConflictError(
                    copy.PAYMENTS["claim_blocked"], details={"code": "claim_blocked"}
                )
            # "Credit recorded" means the amount credited is recorded (ADR 0105); a relief is
            # discharged, with no credit to record (ADR 0126).
            relief = program.kind is ProgrammeKind.RELIEF
            if target is IncentiveStatus.RECEIVED and not relief and not claim.received_amount:
                raise UnprocessableError(
                    copy.PAYMENTS["credit_amount_required"],
                    details={"code": "credit_amount_required"},
                )
            changes["status"] = {"from": claim.status, "to": target.value}
            claim.status = target.value
        if [b["code"] for b in claim.blockers] != previous:
            changes["blockers"] = {"from": previous, "to": [b["code"] for b in claim.blockers]}
        # The deadline may have moved with the pack's window too: audit where it ended up.
        for name, before in (
            ("claim_deadline", deadline_before),
            ("deadline_source", source_before),
        ):
            after = getattr(claim, name)
            if after != before:
                changes[name] = {"from": _jsonable(before), "to": _jsonable(after)}
            else:
                changes.pop(name, None)
        if changes:
            claim.version += 1
            claim.updated_by = self._ctx.actor_id
            await self._r.incentives.flush()
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INCENTIVE,
                subject_id=claim.id,
                summary=f"{program.name} claim for {shipment.ref} updated",
                changes=changes,
            )
            await self._after_blockers(claim, program, shipment, blockers, previous=previous)
            await self._ledger_entry(claim, program)
            if self._signals is not None and "status" in changes:
                await self._signals.tracks(claim.shipment_id)
        await self._r.incentives.refresh(claim)
        return (await self._reads([claim]))[0]

    async def refresh_declaration(
        self, declaration_id: uuid.UUID, shipment_id: uuid.UUID
    ) -> builtins.list[uuid.UUID]:
        """A customs declaration changed (filed, amended, an LEO / EGM recorded, cancelled):
        re-link and re-evaluate the claims of its shipment in the same transaction (ADR 0104
        amendment 2). Idempotent: a claim that ends up as it was is not touched. Returns the
        claims that changed."""
        changed: builtins.list[uuid.UUID] = []
        tenant = await self._tenant()
        for claim in await self._r.incentives.for_declaration(declaration_id, shipment_id):
            program = get_pack(claim.pack_code).incentive_program(claim.programme_code)
            shipment = await self._l.shipments.get_live(claim.shipment_id)
            if program is None or shipment is None:
                continue
            before = {f: _jsonable(getattr(claim, f)) for f in _REFRESHED}
            previous = [b["code"] for b in claim.blockers]
            await self._link(claim, program, declaration_id=None, sent=False)
            invoice = await self._r.invoices.get_one(claim.invoice_id) if claim.invoice_id else None
            blockers = await self._evaluate(claim, program, invoice, tenant)
            changes = {
                f: {"from": before[f], "to": after}
                for f in _REFRESHED
                if (after := _jsonable(getattr(claim, f))) != before[f]
            }
            codes = [b["code"] for b in claim.blockers]
            if codes != previous:
                changes["blockers"] = {"from": previous, "to": codes}
            if not changes:
                continue
            claim.version += 1
            claim.updated_by = self._ctx.actor_id
            await self._r.incentives.flush()
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INCENTIVE,
                subject_id=claim.id,
                summary=f"{program.name} claim for {shipment.ref} updated from customs",
                changes=changes,
            )
            await self._after_blockers(claim, program, shipment, blockers, previous=previous)
            await self._ledger_entry(claim, program)
            if self._signals is not None and "status" in changes:
                await self._signals.tracks(claim.shipment_id)
            changed.append(claim.id)
        return changed

    async def open_from_declaration(
        self, declaration_id: uuid.UUID, shipment_id: uuid.UUID
    ) -> builtins.list[uuid.UUID]:
        """A live filed export declaration declares a programme (India: RoDTEP, drawback, IGST
        paid on the shipping bill, which is the claim): open the shipment's missing claims for
        it, in the same transaction (#703). Idempotent: a programme with a claim is skipped.
        Never for a draft or cancelled declaration, or a programme not in effect on its date.
        Returns the claims opened."""
        bill = await self._bills.get(declaration_id)
        if bill is None or not bill.number or bill.filed_on is None:
            return []
        if bill.shipment_id != shipment_id:
            return []
        shipment = await self._l.shipments.get_live(shipment_id)
        if shipment is None:
            return []
        tenant = await self._tenant()
        pack = pack_for(tenant)  # claims are the tenant's pack's, as in `create`
        opened: builtins.list[uuid.UUID] = []
        invoice: Invoice | None = None
        invoice_read = False
        for program in pack.incentive_programs:
            fact = program.opened_by_fact
            if fact is None or bill.facts.get(fact) is not True:
                continue
            if not program.in_force(bill.filed_on):
                continue
            if await self._r.incentives.for_shipment_programme(shipment.id, program.code):
                continue
            if not invoice_read:
                invoice, invoice_read = await self._single_invoice(shipment.id), True
            claim = await self._r.incentives.add(
                IncentiveClaim(
                    tenant_id=self._ctx.tenant_id,
                    pack_code=pack.code,
                    programme_code=program.code,
                    shipment_id=shipment.id,
                    invoice_id=invoice.id if invoice else None,
                    declaration_data={},
                    status=IncentiveStatus.ELIGIBLE.value,
                    blockers=[],
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
            await self._link(claim, program, declaration_id=bill.id, sent=True)
            blockers = await self._evaluate(claim, program, invoice, tenant)
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.CREATE,
                subject_type=INCENTIVE,
                subject_id=claim.id,
                summary=f"{program.name} claim opened from shipping bill {bill.number}",
            )
            await self._event(claim, "incentive.recorded")
            await self._after_blockers(claim, program, shipment, blockers, previous=[])
            await self._ledger_entry(claim, program)
            if self._signals is not None:
                await self._signals.tracks(claim.shipment_id)
            opened.append(claim.id)
        return opened

    async def _single_invoice(self, shipment_id: uuid.UUID) -> Invoice | None:
        """The shipment's issued commercial invoice when it has exactly one, else none."""
        rows, _ = await self._r.invoices.search(
            InvoiceFilters(
                shipment_id=shipment_id,
                statuses=tuple(s.value for s in ISSUED_INVOICE_STATUSES),
            ),
            cursor=None,
            limit=100,
        )
        commercial = [i for i in rows if i.kind == InvoiceKind.COMMERCIAL.value]
        return commercial[0] if len(commercial) == 1 else None

    async def _link(
        self,
        claim: IncentiveClaim,
        program: IncentiveProgram,
        *,
        declaration_id: uuid.UUID | None,
        sent: bool,
        renumbered: bool = False,
    ) -> None:
        """Link the claim to its export declaration in customs (ADR 0104 §3): the one named by
        id, else the shipment's declaration with the claim's free-text number, else the shipment's
        only one when the claim names none. A linked claim takes the number, date and the
        declaration facts the programme reads (India: RoDTEP / drawback claimed, EGM filed);
        claims without a customs record keep working from what people typed."""
        bill: ShippingBillRef | None
        if sent:
            if declaration_id is None:
                claim.customs_declaration_id = None
                return
            bill = await self._bills.get(declaration_id)
            if bill is None:
                raise UnprocessableError(
                    copy.PAYMENTS["declaration_not_found"],
                    details={"code": "declaration_not_found"},
                )
            if bill.shipment_id != claim.shipment_id:
                raise UnprocessableError(
                    copy.PAYMENTS["declaration_other_shipment"],
                    details={"code": "declaration_other_shipment"},
                )
            claim.declaration_ref = bill.number
            claim.declaration_date = bill.filed_on
        else:
            linked = claim.customs_declaration_id
            if linked is not None and await self._bills.status(linked) == CANCELLED:
                # Kept and flagged (`declaration_cancelled`), never silently relinked.
                return
            bill = await self._bills.get(linked) if linked is not None else None
            # A person typed another number: the old link no longer holds. Otherwise a linked
            # claim follows its declaration (customs may have amended the number or date).
            if (
                renumbered
                and bill is not None
                and claim.declaration_ref
                and not bill.same_number(claim.declaration_ref, claim.declaration_date)
            ):
                bill = None
            if bill is None:
                # Not linked yet, renumbered, or the linked declaration was cancelled.
                claim.customs_declaration_id = None
                bill = await self._find_bill(claim)
        if bill is None:
            return
        claim.customs_declaration_id = bill.id
        claim.declaration_ref = bill.number
        claim.declaration_date = bill.filed_on or claim.declaration_date
        facts = {
            key: bill.facts[key]
            for key in program.declaration_fields
            if bill.facts.get(key) is not None
        }
        if facts:
            claim.declaration_data = {**claim.declaration_data, **facts}
        self._fill_amount(claim, program, bill)

    def _fill_amount(
        self, claim: IncentiveClaim, program: IncentiveProgram, bill: ShippingBillRef
    ) -> None:
        """The claimed amount the filed declaration states, in its base currency (#703). A
        person's amount, or a claim in another currency, is left alone; an amount the declaration
        no longer states is cleared when it came from the declaration."""
        key = program.claimed_amount_fact
        if key is None or claim.claimed_amount_source == PERSON:
            return
        raw = bill.facts.get(key)
        amount = _amount(raw)
        if amount is None:
            if key in claim.declaration_data:  # no stale copy of an amount no longer declared
                claim.declaration_data = {
                    k: v for k, v in claim.declaration_data.items() if k != key
                }
            if claim.claimed_amount_source == DECLARATION:
                claim.claimed_amount = None
                claim.claimed_amount_source = None
            return
        currency = bill.base_currency
        if currency is None or claim.currency not in (None, currency):
            return
        if not fits_minor_unit(amount, currency):
            log.info("declaration_amount_precision", claim_id=str(claim.id), currency=currency)
            return
        claim.currency = currency
        if claim.claimed_amount != amount:  # numerically: 1234.50 == 1234.5000 is no change
            claim.claimed_amount = amount.quantize(_STORED)
        claim.claimed_amount_source = DECLARATION

    async def _find_bill(self, claim: IncentiveClaim) -> ShippingBillRef | None:
        """The shipment's declaration with the claim's number, or its only one without a number."""
        bills = await self._bills.for_shipment(claim.shipment_id)
        if claim.declaration_ref:
            bills = [
                b for b in bills if b.same_number(claim.declaration_ref, claim.declaration_date)
            ]
        return single(bills)

    async def _invoice_for(
        self, shipment: Shipment, invoice_id: uuid.UUID | None
    ) -> Invoice | None:
        if invoice_id is None:
            return await self._r.invoices.first_for_shipment(shipment.id)
        invoice = await self._r.invoices.get_one(invoice_id)
        if invoice is None:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        if invoice.shipment_id is not None and invoice.shipment_id != shipment.id:
            raise ConflictError(
                copy.PAYMENTS["invoice_other_shipment"],
                details={"code": "invoice_other_shipment"},
            )
        return invoice

    async def _check_broker(self, broker_id: uuid.UUID | None) -> None:
        if broker_id is None:
            return
        broker = await self._l.parties.get_live(broker_id)
        if broker is None:
            raise UnprocessableError(
                copy.PAYMENTS["broker_not_found"], details={"code": "broker_not_found"}
            )
        if PartyRole.CUSTOMS_BROKER.value not in broker.roles:
            raise UnprocessableError(copy.PAYMENTS["broker_role"], details={"code": "broker_role"})

    def _check_amounts(self, currency: str | None, amounts: Sequence[Decimal | None]) -> None:
        if currency is None:
            return
        for amount in amounts:
            if amount is not None and not fits_minor_unit(amount, currency):
                raise UnprocessableError(
                    copy.PAYMENTS["amount_precision"].format(currency=currency),
                    details={"code": "amount_precision"},
                )

    async def _evaluate(
        self,
        claim: IncentiveClaim,
        program: IncentiveProgram,
        invoice: Invoice | None,
        tenant: Tenant | None,
    ) -> tuple[Blocker, ...]:
        """Re-run the pack's rules; the claim's status follows them until a person moves it on.
        A deadline nobody entered follows the programme's claim window (ADR 0126)."""
        today = tenant_today(tenant)
        blockers = program.blockers(
            IncentiveFacts(
                programme=program.code,
                declaration_ref=claim.declaration_ref,
                declaration_date=claim.declaration_date,
                declaration=dict(claim.declaration_data),
                invoice_ref=invoice.ref if invoice else None,
                invoice_amount=invoice.total_amount if invoice else None,
                invoice_currency=invoice.currency if invoice else None,
                realised=bool(invoice and invoice.status == InvoiceStatus.PAID.value),
                today=today,
                claim_type=claim.claim_type,
            )
        )
        linked = claim.customs_declaration_id
        if claim.deadline_source != DeadlineSource.PERSON.value:
            bill = await self._bills.get(linked) if linked is not None else None
            deadline = program.deadline(
                claim.claim_type,
                ClaimDates(
                    declaration_date=claim.declaration_date,
                    cleared_on=bill.cleared_on if bill else None,
                    exited_on=bill.exited_on if bill else None,
                    facts=claim.declaration_data,
                ),
            )
            claim.claim_deadline = deadline.on if deadline else None
            claim.deadline_source = DeadlineSource.PACK.value if deadline else None
            # A verified window whose claims lapse: an unfiled claim past it can't be claimed.
            unfiled = IncentiveStatus(claim.status) in AUTO_STATUSES
            if deadline is not None and unfiled and _lapsed(deadline, today):
                closed = copy.PAYMENTS["claim_window_closed"].format(
                    date=deadline.on.isoformat(), basis=deadline.window.basis
                )
                blockers = (*blockers, Blocker("claim_window_closed", closed))
        if linked is not None and await self._bills.status(linked) == CANCELLED:
            blockers = (
                *blockers,
                Blocker("declaration_cancelled", copy.PAYMENTS["claim_declaration_cancelled"]),
            )
        # --- #880 refund account: the refund can't be paid into a not-validated account.
        if program.payout_account is not None:
            refund_blocker = await self._refund_account_blocker(claim, program.payout_account)
            if refund_blocker is not None:
                blockers = (*blockers, refund_blocker)
        # --- end #880
        # --- #881 pre-check blockers: an uploaded tax return that disagrees with, or lacks, it.
        if self._precheck is not None:
            blockers = (*blockers, *await self._precheck.blockers_for(claim, invoice))
        # --- end #881
        claim.blockers = [
            {"code": b.code, "message": b.message, "action": b.action.value} for b in blockers
        ]
        if IncentiveStatus(claim.status) in AUTO_STATUSES:
            claim.status = (
                IncentiveStatus.BLOCKED.value if blockers else IncentiveStatus.ELIGIBLE.value
            )
        await self._r.incentives.flush()
        return blockers

    # --- #880 refund account
    async def _refund_account_blocker(
        self, claim: IncentiveClaim, rule: PayoutAccountRule
    ) -> Blocker | None:
        """Blocked only on an explicit `not_validated` refund account when the entity has no
        `validated` one; `none` / `registered` never block (missing data is not a problem)."""
        accounts = await self._l.bank_accounts.refund_accounts(
            claim.entity_id, currency=rule.currency
        )
        statuses = {a.refund_account_status for a in accounts}
        if RefundAccountStatus.VALIDATED.value in statuses:
            return None
        if RefundAccountStatus.NOT_VALIDATED.value not in statuses:
            return None
        return Blocker(REFUND_BANK_BLOCKER, rule.blocked_message)

    async def reevaluate(
        self, claim_ids: Sequence[uuid.UUID], *, because: str
    ) -> builtins.list[uuid.UUID]:
        """Re-run the rules on these claims (each locked, in id order) after something they read
        changed outside them (#880: a refund account's status). Idempotent: a claim that ends up
        as it was is not touched. Returns the claims that changed."""
        changed: builtins.list[uuid.UUID] = []
        tenant = await self._tenant()
        for claim_id in sorted(set(claim_ids)):
            claim = await self._r.incentives.get_one(claim_id, lock=True)
            if claim is None:
                continue
            program = get_pack(claim.pack_code).incentive_program(claim.programme_code)
            shipment = await self._l.shipments.get_live(claim.shipment_id)
            if program is None or shipment is None:
                continue
            previous = [b["code"] for b in claim.blockers]
            before = {f: _jsonable(getattr(claim, f)) for f in _REEVALUATED}
            invoice = await self._r.invoices.get_one(claim.invoice_id) if claim.invoice_id else None
            blockers = await self._evaluate(claim, program, invoice, tenant)
            changes: dict[str, Any] = {
                f: {"from": before[f], "to": after}
                for f in _REEVALUATED
                if (after := _jsonable(getattr(claim, f))) != before[f]
            }
            codes = [b["code"] for b in claim.blockers]
            if codes != previous:
                changes["blockers"] = {"from": previous, "to": codes}
            if not changes:
                continue
            claim.version += 1
            claim.updated_by = self._ctx.actor_id
            await self._r.incentives.flush()
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INCENTIVE,
                subject_id=claim.id,
                summary=f"{program.name} claim for {shipment.ref} re-checked: {because}"[:500],
                changes=changes,
            )
            await self._after_blockers(claim, program, shipment, blockers, previous=previous)
            await self._ledger_entry(claim, program)
            if self._signals is not None and "status" in changes:
                await self._signals.tracks(claim.shipment_id)
            changed.append(claim.id)
        return changed

    # --- end #880

    async def _after_blockers(
        self,
        claim: IncentiveClaim,
        program: IncentiveProgram,
        shipment: Shipment,
        blockers: Sequence[Blocker],
        *,
        previous: Sequence[str],
    ) -> None:
        if blockers and [b.code for b in blockers] != list(previous):
            await self._event(claim, "incentive.blocked")
        amend = [b for b in blockers if b.action is BlockerAction.AMEND_DECLARATION]
        drafting = self._draft_amendments and self._approvals is not None
        if amend and claim.broker_party_id is not None and drafting:
            await self._request_amendment(claim, program, shipment, amend)

    async def _request_amendment(
        self,
        claim: IncentiveClaim,
        program: IncentiveProgram,
        shipment: Shipment,
        blockers: Sequence[Blocker],
    ) -> None:
        """Draft a correction request to the customs broker. It is a message, so it goes through
        Approvals; the declaration itself is only ever amended by the broker."""
        assert claim.broker_party_id is not None
        broker = await self._l.parties.get_live(claim.broker_party_id)
        target = message_contact(await self._l.contacts.for_party(claim.broker_party_id))
        if broker is None or target is None:
            log.info("amendment_without_contact", claim_id=str(claim.id))
            return
        contact, channel = target
        tenant = await self._tenant()
        declaration = claim.declaration_ref or shipment.ref
        items = "\n".join(f"- {b.correction or b.message}" for b in blockers)
        fingerprint = hashlib.sha256(
            f"{declaration}|{'|'.join(sorted(b.code for b in blockers))}|{items}".encode()
        ).hexdigest()[:16]
        r = copy.APPROVAL_REASONING
        assert self._approvals is not None  # drafting needs Approvals (see `_after_blockers`)
        outcome = await self._approvals.propose(
            ProposalCreate(
                automation=AutomationKey.COLLECTIONS,
                action_type=ActionType.REQUEST_AMENDMENT,
                summary=f"Ask {broker.legal_name} to correct {declaration} ({program.code})"[:300],
                subject_type=INCENTIVE,
                subject_id=claim.id,
                channel=channel,
                recipient_party_id=broker.id,
                recipient_contact_ids=[contact.id],
                payload={
                    "subject": r["amendment_subject"].format(
                        declaration=declaration, programme=program.name
                    )[:300],
                    "body": r["amendment_body"].format(
                        greeting=contact.name,
                        programme=program.name,
                        declaration=declaration,
                        shipment=shipment.ref,
                        items=items,
                        company=tenant.name if tenant else "",
                    ),
                },
                reasoning=Reasoning(
                    trigger=r["amendment_trigger"].format(
                        programme=program.name,
                        declaration=declaration,
                        blockers="; ".join(b.message for b in blockers),
                    )[:2000],
                    reasoning=r["amendment_reasoning"],
                    if_approved=r["amendment_if_approved"].format(broker=broker.legal_name),
                ),
                dedupe_key=f"payments:incentive:{claim.id}:amend:{fingerprint}",
            )
        )
        if claim.amendment_approval_id != outcome.approval.id:
            claim.amendment_approval_id = outcome.approval.id
            await self._r.incentives.flush()
            await self._event(claim, "incentive.amendment_drafted")

    async def _ledger_entry(self, claim: IncentiveClaim, program: IncentiveProgram) -> None:
        if program.kind is not ProgrammeKind.RELIEF:
            return
        fact = program.relief.authorisation_fact if program.relief else "authorisation_ref"
        authorisation = claim.declaration_data.get(fact)
        await self._ledger.entry_changed(
            ReliefEntry(
                claim_id=claim.id,
                pack_code=claim.pack_code,
                programme_code=claim.programme_code,
                claim_type=claim.claim_type,
                shipment_id=claim.shipment_id,
                authorisation_ref=str(authorisation) if authorisation else None,
                declaration_ref=claim.declaration_ref,
                declaration_date=claim.declaration_date,
                status=claim.status,
                deadline=claim.claim_deadline,
            )
        )

    async def _event(self, claim: IncentiveClaim, type_: str) -> None:
        await self._l.events.append(
            self._ctx,
            type=type_,
            subject_type=INCENTIVE,
            subject_id=claim.id,
            payload={
                "programme": claim.programme_code,
                "status": claim.status,
                "label": copy.PAYMENT_EVENTS[type_],
            },
        )

    # ================================================================ read

    async def get(self, claim_id: uuid.UUID) -> IncentiveRead:
        claim = await self._r.incentives.get_one(claim_id)
        if claim is None:
            raise NotFoundError(copy.PAYMENTS["incentive_not_found"])
        return (await self._reads([claim]))[0]

    async def list(
        self,
        *,
        statuses: Sequence[IncentiveStatus] | None,
        programme: str | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
        due_before: date | None = None,
    ) -> Page[IncentiveRead]:
        rows, next_cursor = await self._r.incentives.search(
            statuses=[s.value for s in statuses] if statuses else None,
            programme=programme.upper() if programme else None,
            shipment_id=shipment_id,
            due_before=due_before,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _reads(self, rows: Sequence[IncentiveClaim]) -> builtins.list[IncentiveRead]:
        out = []
        for c in rows:
            program = get_pack(c.pack_code).incentive_program(c.programme_code)
            visible = self._visible
            kind = program.kind if program else ProgrammeKind.INCENTIVE
            claim_type = program.claim_type(c.claim_type) if program else None
            window = None
            if program is not None and c.deadline_source == DeadlineSource.PACK.value:
                # The window the deadline came from, picked by the claim's own dates.
                found = program.deadline(
                    c.claim_type,
                    ClaimDates(declaration_date=c.declaration_date, facts=c.declaration_data),
                )
                window = found.window if found else None
            labels = copy.RELIEF_STATUS_LABELS if kind is ProgrammeKind.RELIEF else {}
            out.append(
                IncentiveRead(
                    id=c.id,
                    pack_code=c.pack_code,
                    programme_code=c.programme_code,
                    programme_name=program.name if program else c.programme_code,
                    programme_kind=kind.value,
                    claim_type=c.claim_type,
                    claim_type_name=claim_type.name if claim_type else None,
                    shipment_id=c.shipment_id,
                    invoice_id=c.invoice_id,
                    declaration_ref=c.declaration_ref,
                    declaration_date=c.declaration_date,
                    customs_declaration_id=c.customs_declaration_id,
                    declaration_data=c.declaration_data,
                    declaration_fields=list(program.declaration_fields) if program else [],
                    currency=c.currency,
                    amounts_visible=visible,
                    expected_amount=c.expected_amount if visible else None,
                    claimed_amount=c.claimed_amount if visible else None,
                    claimed_amount_source=_source(c.claimed_amount_source),
                    received_amount=c.received_amount if visible else None,
                    status=IncentiveStatus(c.status),
                    status_label=labels.get(c.status, copy.INCENTIVE_STATUS_LABELS[c.status]),
                    blockers=[
                        BlockerRead(
                            code=b["code"], message=b["message"], action=BlockerAction(b["action"])
                        )
                        for b in c.blockers
                    ],
                    claim_deadline=c.claim_deadline,
                    deadline_source=c.deadline_source,
                    deadline_basis=window.basis if window else None,
                    deadline_verified=window.verified if window else None,
                    scrip_ref=c.scrip_ref,
                    broker_party_id=c.broker_party_id,
                    amendment_approval_id=c.amendment_approval_id,
                    notes=c.notes,
                    created_at=c.created_at,
                    version=c.version,
                )
            )
        return out


def _lapsed(deadline: Deadline, today: date) -> bool:
    """Past a verified deadline after which claims are lost (not one that allows late claims)."""
    window = deadline.window
    return window.lapses and window.verified and today > deadline.on


def _claim_type(program: IncentiveProgram, code: str | None) -> str | None:
    """The claim type a person named, checked against the programme (None clears it)."""
    if code is None:
        return None
    found = program.claim_type(code)
    if found is None:
        raise UnprocessableError(
            copy.PAYMENTS["claim_type_unknown"].format(
                claim_type=code,
                programme=program.name,
                choices=", ".join(t.code for t in program.claim_types) or "none",
            ),
            details={"code": "claim_type_unknown"},
        )
    return found.code


def _amount(value: object) -> Decimal | None:
    """A non-negative decimal from a declaration fact (a plain decimal string), else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except ArithmeticError:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _source(value: str | None) -> Literal["person", "declaration"] | None:
    if value == PERSON:
        return "person"
    if value == DECLARATION:
        return "declaration"
    return None


def _jsonable(value: object) -> object:
    if isinstance(value, Decimal):
        return f"{value:f}"
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value
