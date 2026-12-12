"""Incoming payments: recording (manual, bank advice, statement import), matching suggestions,
allocation to invoices, FX rates and the tenant's matching settings (ADR 0043).

Matching only suggests. A person confirms an allocation; the only exception is the tenant's
auto-apply threshold (off by default): a same-currency payment no larger than the limit whose best
suggestion is an exact single-invoice match with confidence at or above the tenant's minimum and
no warnings. Allocating records which invoice a receipt settles; it never moves money.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Awaitable, Callable, Sequence
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.money_constants import AdvanceStatus
from app.core.order_constants import SalesOrderStatus
from app.core.payment_constants import (
    OPEN_INVOICE_STATUSES,
    AllocationMethod,
    FxRateSource,
    InvoiceKind,
    InvoiceStatus,
    MatchKind,
    PaymentSource,
    PaymentStatus,
    RealisationStatus,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.money import OrderAdvance
from app.models.payments import FxRateRecord, Invoice, PaymentAllocation, PaymentReceived
from app.models.tenant import Tenant
from app.repositories.archive import Dependents
from app.repositories.fx_contract import FxContractRepository
from app.repositories.money import FxFilters
from app.repositories.payments import MatchableInvoice, PaymentLookups, PaymentRepositories
from app.repositories.scrip import ScripRepository
from app.schemas.money import AdvanceHold, AdvanceRead
from app.schemas.pagination import Page
from app.schemas.payments import (
    AllocateLine,
    AllocateRequest,
    AllocateResult,
    ForwardUtilisationRead,
    FxRateCreate,
    FxRateRead,
    FxRateUpdate,
    LabelledCode,
    PaymentCreate,
    PaymentDetail,
    PaymentRead,
    PaymentSettingsRead,
    PaymentSettingsUpdate,
    ScripSaleUseRead,
    StatementImportResult,
    StatementIssueRead,
    SuggestionLineRead,
    SuggestionList,
    SuggestionRead,
)
from app.schemas.statement_rule import StatementCsvRule  # --- #266 statement column rules
from app.services.bank_statement_service import BankStatementService  # --- #258
from app.services.money_support import advance_read, advance_status, payment_status
from app.services.payments.csv_rules import (
    RuleColumnsError,
    csv_account_hint,
    rule_columns_error,
    saved_rule,
)
from app.services.payments.matching import (
    FxRate,
    IncomingPayment,
    MatchSettings,
    OpenInvoice,
    Reason,
    Suggestion,
    charges_band,
    find_rate,
    suggest,
)
from app.services.payments.money import convert, fits_minor_unit, fmt, quantum, round_money
from app.services.payments.statements import (
    StatementError,
    parse_statement,
)
from app.services.payments_support import (
    INVOICE,
    PAYMENT,
    REALISATION,
    ShipmentSignals,
    allocation_read,
    current_settings,
    invoice_read,
    match_settings,
    payment_dedupe_key,
    payment_read,
    rebalance,
    settings_read,
    settlement_changed,
    tenant_today,
)
from app.services.realisation_service import RealisationService
from app.services.realised_fx_service import RealisedFxCalculator
from app.services.record_support import ensure_no_dependents
from app.validators.iso import validate_currency

MAX_STATEMENT_LINES = 2000
FX_MAX_AGE_DAYS = MatchSettings().fx_max_age_days
# Orders an advance can be held for (ADR 0121 §1): agreed and not finished.
ADVANCE_ORDER_STATUSES = frozenset(
    {
        SalesOrderStatus.PI_ISSUED,
        SalesOrderStatus.CONFIRMED,
        SalesOrderStatus.PARTIALLY_SHIPPED,
        SalesOrderStatus.SHIPPED,
    }
)


def _money_error(
    key: str, error: type[ConflictError | UnprocessableError], **params: str
) -> Exception:
    return error(copy.MONEY[key].format(**params), details={"code": key})


def _unprocessable(key: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.PAYMENTS[key].format(**params), details={"code": key})


def _labelled(reason: Reason) -> LabelledCode:
    template = copy.MATCH_REASONS[reason.code.value]
    try:
        label = template.format(**reason.params)
    except KeyError:
        label = template
    return LabelledCode(code=reason.code.value, label=label)


class PaymentService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        realisation: RealisationService,
        signals: ShipmentSignals,
        # --- #258 bank statements: builds the service that keeps an import's statement
        statements: Callable[[], Awaitable[BankStatementService]] | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._realisation = realisation
        self._signals = signals
        self._statements = statements

    async def _tenant(self) -> Tenant | None:
        return await self._l.tenants.get(self._ctx.tenant_id)

    # ================================================================ record

    def _check_currency(self, code: str) -> None:
        if not validate_currency(code, tradable=True).ok:
            raise _unprocessable("amount_precision", currency=code)

    def _check_precision(self, amount: Decimal | None, currency: str) -> None:
        if amount is not None and not fits_minor_unit(amount, currency):
            raise _unprocessable("amount_precision", currency=currency)

    async def record(self, data: PaymentCreate) -> PaymentDetail:
        self._check_currency(data.currency)
        self._check_precision(data.amount, data.currency)
        self._check_precision(data.bank_charges, data.currency)
        conversion = (
            data.converted_amount,
            data.converted_currency,
            data.fx_rate,
            data.fx_rate_date,
        )
        if any(v is not None for v in conversion):
            if any(v is None for v in conversion):
                raise _unprocessable("fx_incomplete")
            assert data.converted_currency is not None
            assert data.converted_amount is not None
            assert data.fx_rate is not None
            self._check_currency(data.converted_currency)
            if data.converted_currency == data.currency:
                raise _unprocessable("fx_same_currency")
            self._check_precision(data.converted_amount, data.converted_currency)
            expected = convert(data.amount, data.fx_rate, data.converted_currency)
            if abs(expected - data.converted_amount) > quantum(data.converted_currency):
                raise _unprocessable("fx_inconsistent")
        if (
            data.payer_party_id is not None
            and await self._l.parties.get_live(data.payer_party_id) is None
        ):
            raise _unprocessable("payer_not_found")
        key = payment_dedupe_key(
            bank_reference=data.bank_reference,
            amount=data.amount,
            currency=data.currency,
            value_date=data.value_date,
        )
        if key is not None and await self._r.payments.existing_dedupe_keys([key]):
            raise ConflictError(
                copy.PAYMENTS["duplicate_payment"], details={"code": "duplicate_payment"}
            )
        payment = await self._add(
            amount=data.amount,
            currency=data.currency,
            value_date=data.value_date,
            payer_party_id=data.payer_party_id,
            payer_name=data.payer_name,
            remitter_text=data.remitter_text,
            bank_reference=data.bank_reference,
            bank_charges=data.bank_charges,
            converted_amount=data.converted_amount,
            converted_currency=data.converted_currency,
            fx_rate=data.fx_rate,
            fx_rate_date=data.fx_rate_date,
            source=data.source,
            source_document_id=data.source_document_id,
            dedupe_key=key,
            bank_account_id=await self._receiving_account(data.bank_account_id, data.currency),
        )
        if data.sales_order_id is not None:
            # The whole receipt is an advance for the order (ADR 0121): never auto-applied.
            await self._hold(
                payment,
                AdvanceHold(
                    sales_order_id=data.sales_order_id,
                    amount=data.amount,
                    proforma_invoice_id=data.proforma_invoice_id,
                ),
            )
        else:
            await self._auto_apply(payment)
        return await self.get(payment.id)

    async def _receiving_account(self, chosen: uuid.UUID | None, currency: str) -> uuid.UUID | None:
        """The account a payment landed in: the one chosen (ours, same currency), else the
        default account of the currency (ADR 0078), else none."""
        if chosen is None:
            default = await self._l.bank_accounts.default_for(currency)
            return default.id if default is not None else None
        account = await self._l.bank_accounts.get_live(chosen)
        if account is None or account.currency != currency:
            raise _unprocessable("bank_account_invalid", currency=currency)
        return account.id

    async def _add(self, *, source: PaymentSource, **values: Any) -> PaymentReceived:
        if "bank_account_id" not in values:
            values["bank_account_id"] = await self._receiving_account(None, values["currency"])
        payment = await self._r.payments.add(
            PaymentReceived(
                tenant_id=self._ctx.tenant_id,
                source=source.value,
                status=PaymentStatus.UNALLOCATED.value,
                allocated_amount=Decimal(0),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        summary = f"Payment {fmt(payment.amount, payment.currency)} recorded"
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=summary,
        )
        await self._l.events.append(
            self._ctx,
            type="payment.recorded",
            subject_type=PAYMENT,
            subject_id=payment.id,
            payload={"label": copy.PAYMENT_EVENTS["payment.recorded"], "source": source.value},
        )
        return payment

    async def import_statement(
        self,
        data: bytes,
        *,
        default_currency: str | None,
        # --- #258 bank statements: the file's name, kept with the statement
        filename: str | None = None,
        # --- #266 statement column rules: the company account whose saved rule reads a CSV
        bank_account_id: uuid.UUID | None = None,
    ) -> StatementImportResult:
        rule, default_currency = await self._statement_rule(bank_account_id, default_currency)
        if bank_account_id is None and rule is None and self._statements is not None:
            # A CSV that names one of our accounts above its header is read by that rule.
            account = await (await self._statements()).resolve_account(csv_account_hint(data))
            if account is not None:
                rule = saved_rule(account)
                default_currency = default_currency or (account.currency if rule else None)
        try:
            parsed = parse_statement(data, default_currency=default_currency, rule=rule)
        except RuleColumnsError as err:
            raise rule_columns_error(err) from err
        except StatementError as err:
            if err.code in ("statement_unsupported", "statement_invalid"):
                raise UnprocessableError(
                    copy.PAYMENTS[err.code].format(detail=err.detail),
                    details={"code": err.code, "reason": err.code},
                ) from err
            raise UnprocessableError(
                copy.PAYMENTS["statement_unreadable"].format(detail=err.detail),
                details={"code": "statement_unreadable", "reason": err.code},
            ) from err
        issues = [
            StatementIssueRead(line_no=i.line_no, code=i.code, detail=i.detail)
            for i in parsed.issues
        ]
        lines = parsed.lines[:MAX_STATEMENT_LINES]
        keyed = [
            (
                line,
                payment_dedupe_key(
                    bank_reference=line.bank_reference,
                    amount=line.amount,
                    currency=line.currency,
                    value_date=line.value_date,
                    fallback=f"stmt:{line.description or ''}:{line.payer_name or ''}",
                ),
            )
            for line in lines
        ]
        existing = await self._r.payments.existing_dedupe_keys([k for _, k in keyed if k])
        created: builtins.list[PaymentReceived] = []
        duplicates = 0
        for line, key in keyed:
            if key in existing:
                duplicates += 1
                continue
            if not validate_currency(line.currency, tradable=True).ok or not fits_minor_unit(
                line.amount, line.currency
            ):
                issues.append(
                    StatementIssueRead(
                        line_no=line.line_no, code="bad_currency", detail=line.currency
                    )
                )
                continue
            if key is not None:
                existing.add(key)
            text = " ".join(t for t in (line.customer_reference, line.description) if t)
            created.append(
                await self._add(
                    amount=line.amount,
                    currency=line.currency,
                    value_date=line.value_date,
                    payer_name=line.payer_name[:300] if line.payer_name else None,
                    remitter_text=text[:2000] or None,
                    bank_reference=line.bank_reference[:120] if line.bank_reference else None,
                    source=PaymentSource.STATEMENT_LINE,
                    dedupe_key=key,
                )
            )
        for payment in created:
            await self._auto_apply(payment)
        for payment in created:
            await self._r.payments.refresh(payment)
        # --- #258 bank statements: credits link to the receipts above; debits are kept unmatched
        recorded = (
            await (await self._statements()).record_import(
                parsed,
                data,
                filename=filename,
                credits=keyed,
                created={p.dedupe_key: p.id for p in created if p.dedupe_key is not None},
                bank_account_id=bank_account_id,  # --- #266 statement column rules
            )
            if self._statements is not None
            else None
        )
        # --- end #258
        return StatementImportResult(
            format=parsed.format.value,
            account=parsed.account,
            created=[payment_read(p) for p in created],
            skipped_duplicates=duplicates,
            skipped_debits=parsed.skipped_debits,
            issues=issues,
            statement_id=recorded.id if recorded is not None else None,
            already_imported=recorded.existing if recorded is not None else False,
        )

    # --- #266 statement column rules
    async def _statement_rule(
        self, bank_account_id: uuid.UUID | None, default_currency: str | None
    ) -> tuple[StatementCsvRule | None, str | None]:
        """The saved rule (and the currency to assume) of the account named on the upload."""
        if bank_account_id is None:
            return None, default_currency
        account = await self._l.bank_accounts.get_live(bank_account_id)
        if account is None:
            raise NotFoundError(copy.BANK["account_not_found"])
        return saved_rule(account), default_currency or account.currency

    # --- end #266

    # ================================================================ read

    async def get(self, payment_id: uuid.UUID) -> PaymentDetail:
        payment = await self._r.payments.get_one(payment_id)
        if payment is None:
            raise NotFoundError(copy.PAYMENTS["payment_not_found"])
        await self._r.payments.refresh(payment)
        allocations = await self._r.allocations.for_payment(payment.id)
        reversed_ = await self._r.allocations.for_payment(payment.id, reversed_=True)
        advances = await self._r.advances.for_payment(payment.id)
        refs = await self._r.invoices.refs(
            [
                *(a.invoice_id for a in (*allocations, *reversed_)),
                *(a.proforma_invoice_id for a in advances if a.proforma_invoice_id is not None),
            ]
        )
        tenant = await self._tenant()
        base = tenant.base_currency if tenant is not None else payment.currency
        realised = await RealisedFxCalculator(self._r.realised_fx, self._r.fx_rates).detail(
            base, FxFilters(payment_id=payment.id)
        )
        scrip_uses, scrip_total = await self._scrip_sale_uses(payment.id)
        return PaymentDetail(
            **payment_read(payment).model_dump(),
            allocations=[
                allocation_read(a, payment_currency=payment.currency, invoices=refs)
                for a in allocations
            ],
            reversed_allocations=[
                allocation_read(a, payment_currency=payment.currency, invoices=refs)
                for a in reversed_
            ],
            advances=await self._advance_reads(advances, refs),
            realised_fx=realised,
            forward_utilisations=await self._forward_utilisations(payment.id),
            scrip_sale_uses=scrip_uses,
            scrip_sales_amount=scrip_total,
        )

    # --- #240 forward utilisation
    async def _forward_utilisations(self, payment_id: uuid.UUID) -> list[ForwardUtilisationRead]:
        rows = await FxContractRepository(self._r.payments.db).utilisations_for_payment(payment_id)
        return [
            ForwardUtilisationRead(
                fx_contract_id=c.id,
                ref=c.ref,
                amount=u.amount,
                rate=u.spot_rate,
                quote=c.quote,
                gain_loss=u.gain_loss,
            )
            for u, c in rows
        ]

    # --- #910 scrip-sale uses
    async def _scrip_sale_uses(
        self, payment_id: uuid.UUID
    ) -> tuple[builtins.list[ScripSaleUseRead], Decimal]:
        rows = await ScripRepository(self._r.payments.db).receipts_for_payment(payment_id)
        uses = [
            ScripSaleUseRead(
                receipt_id=r.id,
                scrip_id=s.id,
                scrip_number=s.number,
                programme_code=s.programme_code,
                scrip_archived=s.archived_at is not None,
                movement_id=m.id,
                counterparty=m.counterparty or "",
                buyer_party_id=m.buyer_party_id,
                amount=r.amount,
                received_on=r.received_on,
                reference=r.reference,
                reversed_at=r.reversed_at,
                reversal_reason=r.reversal_reason,
            )
            for r, m, s in rows
        ]
        return uses, sum((u.amount for u in uses if u.reversed_at is None), Decimal(0))

    async def _advance_reads(
        self,
        advances: Sequence[OrderAdvance],
        invoice_refs: dict[uuid.UUID, tuple[str | None, str]] | None = None,
    ) -> builtins.list[AdvanceRead]:
        if not advances:
            return []
        orders = await self._r.advances.order_refs(list({a.sales_order_id for a in advances}))
        names = await self._r.invoices.party_names(list({a.customer_id for a in advances}))
        if invoice_refs is None:
            invoice_refs = await self._r.invoices.refs(
                [a.proforma_invoice_id for a in advances if a.proforma_invoice_id is not None]
            )
        return [
            advance_read(a, order_refs=orders, names=names, invoice_refs=invoice_refs, visible=True)
            for a in advances
        ]

    async def list(
        self,
        *,
        statuses: Sequence[PaymentStatus] | None,
        payer_party_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[PaymentRead]:
        rows, next_cursor = await self._r.payments.search(
            statuses=[s.value for s in statuses] if statuses else None,
            payer_party_id=payer_party_id,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[payment_read(p) for p in rows], next_cursor=next_cursor)

    # ================================================================ suggestions

    async def _suggest(
        self, payment: PaymentReceived
    ) -> tuple[builtins.list[Suggestion], MatchSettings]:
        settings = match_settings(await current_settings(self._ctx, self._r.settings))
        left = payment.amount - payment.allocated_amount
        if left <= 0:
            return [], settings
        rows = await self._r.invoices.open_for_matching()
        invoices = [_open_invoice(r) for r in rows]
        currencies = sorted({payment.currency, *(i.currency for i in invoices)})
        rates = [
            FxRate(r.base, r.quote, r.rate_date, r.rate, r.id)
            for r in await self._r.fx_rates.around(
                currencies, on=payment.value_date, max_age_days=settings.fx_max_age_days
            )
        ]
        duplicate = bool(
            payment.bank_reference
            and await self._r.payments.other_with_reference(payment.bank_reference, payment.id)
        )
        incoming = IncomingPayment(
            id=payment.id,
            amount=left,
            currency=payment.currency,
            value_date=payment.value_date,
            payer_party_id=payment.payer_party_id,
            payer_name=payment.payer_name,
            remitter_text=payment.remitter_text,
            bank_reference=payment.bank_reference,
            bank_charges=payment.bank_charges,
        )
        found = suggest(
            incoming, invoices, fx_rates=rates, duplicate_reference=duplicate, settings=settings
        )
        return found, settings

    async def suggestions(self, payment_id: uuid.UUID) -> SuggestionList:
        payment = await self._r.payments.get_one(payment_id)
        if payment is None:
            raise NotFoundError(copy.PAYMENTS["payment_not_found"])
        found, _ = await self._suggest(payment)
        row = await current_settings(self._ctx, self._r.settings)
        currencies = {
            i: c
            for i, (_, c) in (
                await self._r.invoices.refs([line.invoice_id for s in found for line in s.lines])
            ).items()
        }
        return SuggestionList(
            payment=payment_read(payment),
            suggestions=[
                SuggestionRead(
                    kind=s.kind,
                    kind_label=copy.MATCH_KIND_LABELS[s.kind.value],
                    confidence=s.confidence,
                    reasons=[_labelled(r) for r in s.reasons],
                    warnings=[_labelled(Reason(w)) for w in s.warnings],
                    lines=[
                        SuggestionLineRead(
                            invoice_id=line.invoice_id,
                            invoice_ref=line.invoice_ref,
                            invoice_currency=currencies.get(line.invoice_id, payment.currency),
                            amount=line.amount,
                            invoice_amount=line.invoice_amount,
                            bank_charges=line.bank_charges,
                            fx_rate=line.fx_rate,
                            fx_rate_date=line.fx_rate_date,
                            fx_rate_id=line.fx_rate_id,
                        )
                        for line in s.lines
                    ],
                    unallocated=s.unallocated,
                    allocatable=s.allocatable,
                    auto_apply_eligible=_auto_eligible(
                        payment,
                        s,
                        row.auto_apply_max_amount,
                        row.auto_apply_currency,
                        row.auto_apply_min_confidence,
                    ),
                )
                for s in found
            ],
            label=copy.LABELS["suggested_by_ai"],
        )

    async def _auto_apply(self, payment: PaymentReceived) -> bool:
        """Apply the best suggestion without a person only under the tenant's threshold.

        Never for a payment taken from an advice email (ADR 0063): an email is untrusted and
        isn't proof the money arrived, so its allocation is always a person's call."""
        if payment.source == PaymentSource.ADVICE_EMAIL.value:
            return False
        row = await current_settings(self._ctx, self._r.settings)
        if row.auto_apply_max_amount is None:
            return False
        found, _ = await self._suggest(payment)
        if not found or not _auto_eligible(
            payment,
            found[0],
            row.auto_apply_max_amount,
            row.auto_apply_currency,
            row.auto_apply_min_confidence,
        ):
            return False
        best = found[0]
        await self.allocate(
            payment.id,
            AllocateRequest(
                lines=[
                    AllocateLine(invoice_id=line.invoice_id, amount=line.amount)
                    for line in best.lines
                ],
                confidence=best.confidence,
            ),
            expected_version=None,
            method=AllocationMethod.AUTO,
            reasons=[{"code": r.code.value, **r.params} for r in best.reasons],
        )
        return True

    # ================================================================ allocate

    async def allocate(
        self,
        payment_id: uuid.UUID,
        data: AllocateRequest,
        *,
        expected_version: int | None,
        method: AllocationMethod = AllocationMethod.CONFIRMED,
        reasons: builtins.list[dict[str, Any]] | None = None,
    ) -> AllocateResult:
        payment = await self._r.payments.get_one(payment_id, lock=True)
        if payment is None:
            raise NotFoundError(copy.PAYMENTS["payment_not_found"])
        if expected_version is not None:
            ensure_version(expected_version, payment.version)
        left = payment.amount - payment.allocated_amount
        if left <= 0:
            raise ConflictError(copy.PAYMENTS["nothing_left"], details={"code": "nothing_left"})
        for line in data.lines:
            if not fits_minor_unit(line.amount, payment.currency):
                raise _unprocessable("allocation_currency", currency=payment.currency)
        if sum((line.amount for line in data.lines), Decimal(0)) > left:
            raise _unprocessable("allocation_exceeds_payment")
        invoices = await self._r.invoices.lock_many([line.invoice_id for line in data.lines])
        missing = [line.invoice_id for line in data.lines if line.invoice_id not in invoices]
        if missing:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        settings = match_settings(await current_settings(self._ctx, self._r.settings))
        planned = [
            await self._plan_line(payment, invoices[line.invoice_id], line, settings)
            for line in data.lines
        ]
        tenant = await self._tenant()
        today = tenant_today(tenant)
        pairs: builtins.list[tuple[PaymentAllocation, Invoice]] = []
        for line, (invoice_amount, rate) in zip(data.lines, planned, strict=True):
            invoice = invoices[line.invoice_id]
            allocation = await self._r.allocations.add(
                PaymentAllocation(
                    tenant_id=self._ctx.tenant_id,
                    payment_id=payment.id,
                    invoice_id=invoice.id,
                    amount=line.amount,
                    invoice_amount=invoice_amount,
                    bank_charges=line.bank_charges,
                    fx_rate=rate.rate if rate else None,
                    fx_rate_date=rate.rate_date if rate else None,
                    fx_rate_id=rate.id if rate else None,
                    method=method.value,
                    confidence=data.confidence,
                    reasons=reasons or [],
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
            await self._settle(invoice, invoice_amount + line.bank_charges, payment, tenant)
            pairs.append((allocation, invoice))
        payment.allocated_amount += sum((line.amount for line in data.lines), Decimal(0))
        payment.status = (
            PaymentStatus.ALLOCATED.value
            if payment.allocated_amount == payment.amount
            else PaymentStatus.PARTIALLY_ALLOCATED.value
        )
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        await self._r.payments.flush()
        realisation_ids = await self._realisation.start(tenant, payment, pairs)
        for shipment_id in {i.shipment_id for _, i in pairs if i.shipment_id is not None}:
            await self._signals.refresh(shipment_id, today)
        event = "payment.auto_allocated" if method is AllocationMethod.AUTO else "payment.allocated"
        refs = ", ".join(i.ref or "" for _, i in pairs)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=f"{fmt(payment.allocated_amount, payment.currency)} matched to {refs}",
            changes={"allocations": [str(a.id) for a, _ in pairs], "method": method.value},
        )
        await self._l.events.append(
            self._ctx,
            type=event,
            subject_type=PAYMENT,
            subject_id=payment.id,
            payload={"label": copy.PAYMENT_EVENTS[event], "invoices": [i.ref for _, i in pairs]},
        )
        for _, invoice in pairs:
            await self._r.invoices.refresh(invoice)
        names = await self._r.invoices.party_names(list({i.customer_id for _, i in pairs}))
        return AllocateResult(
            payment=await self.get(payment.id),
            invoices=[
                invoice_read(i, customer_name=names.get(i.customer_id), today=today, visible=True)
                for _, i in pairs
            ],
            realisation_ids=realisation_ids,
        )

    async def _plan_line(
        self,
        payment: PaymentReceived,
        invoice: Invoice,
        line: AllocateLine,
        settings: MatchSettings,
    ) -> tuple[Decimal, FxRate | None]:
        """(invoice amount, FX rate used) for one line; refuses what can't be right."""
        if invoice.kind == InvoiceKind.PROFORMA.value:
            # A proforma is the request for an advance: money answering it is held for the
            # order, not stranded on the request (ADR 0121 §3).
            raise _money_error("proforma_takes_advance", ConflictError, invoice=invoice.ref or "")
        if InvoiceStatus(invoice.status) not in OPEN_INVOICE_STATUSES:
            raise ConflictError(
                copy.PAYMENTS["allocation_invoice_closed"].format(invoice=invoice.ref),
                details={"code": "allocation_invoice_closed"},
            )
        rate: FxRate | None = None
        if invoice.currency == payment.currency:
            invoice_amount = line.amount
        else:
            rate = await self._rate(payment, invoice, line.fx_rate_id)
            invoice_amount = convert(line.amount, rate.rate, invoice.currency)
        if not fits_minor_unit(line.bank_charges, invoice.currency):
            raise _unprocessable("amount_precision", currency=invoice.currency)
        band = charges_band(invoice.outstanding_amount, invoice.currency, settings)
        if payment.bank_charges is not None:
            reported = (
                payment.bank_charges
                if rate is None
                else convert(payment.bank_charges, rate.rate, invoice.currency)
            )
            band = max(band, reported)
        if line.bank_charges > band:
            raise _unprocessable(
                "allocation_charges_too_high",
                charges=fmt(line.bank_charges, invoice.currency),
                invoice=invoice.ref or "",
            )
        if invoice_amount <= 0 or invoice_amount + line.bank_charges > invoice.outstanding_amount:
            raise _unprocessable("allocation_exceeds_invoice", invoice=invoice.ref or "")
        return invoice_amount, rate

    async def _rate(
        self, payment: PaymentReceived, invoice: Invoice, rate_id: uuid.UUID | None
    ) -> FxRate:
        rows: builtins.list[FxRateRecord]
        if rate_id is not None:
            found = await self._r.fx_rates.get(rate_id)
            rows = [found] if found is not None and found.archived_at is None else []
            max_age = 3650
        else:
            rows = await self._r.fx_rates.around(
                [payment.currency, invoice.currency],
                on=payment.value_date,
                max_age_days=FX_MAX_AGE_DAYS,
            )
            max_age = FX_MAX_AGE_DAYS
        rate = find_rate(
            [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows],
            payment.currency,
            invoice.currency,
            payment.value_date,
            max_age_days=max_age,
        )
        if rate is None:
            raise _unprocessable(
                "allocation_needs_rate",
                invoice=invoice.ref or "",
                from_=payment.currency,
                to=invoice.currency,
                date=payment.value_date.isoformat(),
            )
        return rate

    async def _settle(
        self,
        invoice: Invoice,
        settled: Decimal,
        payment: PaymentReceived,
        tenant: Tenant | None,
    ) -> None:
        """Move the invoice's settled amount by `settled` (negative to undo) and follow up."""
        invoice.settled_amount += settled
        before = rebalance(invoice)
        await settlement_changed(
            self._ctx, self._l, invoice, before, settled_on=payment.value_date, tenant=tenant
        )
        invoice.version += 1
        invoice.updated_by = self._ctx.actor_id
        await self._r.invoices.flush()

    # ================================================================ advances (ADR 0121)

    async def hold_advance(
        self, payment_id: uuid.UUID, data: AdvanceHold, *, expected_version: int | None
    ) -> PaymentDetail:
        """Hold part of a receipt as an advance for a sales order (RCP-03)."""
        payment = await self._r.payments.get_one(payment_id, lock=True)
        if payment is None:
            raise NotFoundError(copy.PAYMENTS["payment_not_found"])
        if expected_version is not None:
            ensure_version(expected_version, payment.version)
        await self._hold(payment, data)
        return await self.get(payment.id)

    async def _hold(self, payment: PaymentReceived, data: AdvanceHold) -> OrderAdvance:
        self._check_precision(data.amount, payment.currency)
        left = payment.amount - payment.allocated_amount
        if data.amount > left:
            raise _money_error(
                "advance_exceeds_payment", UnprocessableError, left=fmt(left, payment.currency)
            )
        so = await self._l.sales_orders.get_one(data.sales_order_id)
        if so is None or so.archived_at is not None:
            raise NotFoundError(copy.PAYMENTS["sales_order_not_found"])
        if SalesOrderStatus(so.status) not in ADVANCE_ORDER_STATUSES:
            raise _money_error("advance_order_not_agreed", ConflictError)
        if payment.payer_party_id is not None and payment.payer_party_id != so.customer_id:
            raise _money_error("advance_other_customer", ConflictError)
        proforma = await self._answered_proforma(payment, data, so.id)
        tenant = await self._tenant()
        payer_before = payment.payer_party_id
        advance = await self._r.advances.add(
            OrderAdvance(
                tenant_id=self._ctx.tenant_id,
                payment_id=payment.id,
                sales_order_id=so.id,
                customer_id=so.customer_id,
                proforma_invoice_id=proforma.id if proforma is not None else None,
                currency=payment.currency,
                amount=data.amount,
                applied_amount=Decimal(0),
                received_on=payment.value_date,
                status=AdvanceStatus.HELD.value,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        allocated_before = payment.allocated_amount
        payment.payer_party_id = so.customer_id
        payment.allocated_amount += data.amount
        payment.status = payment_status(payment).value
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        await self._r.payments.flush()
        amount = fmt(data.amount, payment.currency)
        if proforma is not None:
            await self._settle(proforma, data.amount, payment, tenant)
            await self._signals.refresh(proforma.shipment_id, tenant_today(tenant))
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INVOICE,
                subject_id=proforma.id,
                summary=f"Advance of {amount} received for proforma {proforma.ref}",
                changes={"advances": [str(advance.id)]},
            )
        changes: dict[str, Any] = {
            "advances": [str(advance.id)],
            "allocated_amount": {
                "from": f"{allocated_before:f}",
                "to": f"{payment.allocated_amount:f}",
            },
        }
        if payer_before != payment.payer_party_id:
            changes["payer_party_id"] = {"from": None, "to": str(payment.payer_party_id)}
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=f"{amount} held as an advance for {so.ref}"
            + (f", answering {proforma.ref}" if proforma is not None else ""),
            changes=changes,
        )
        await self._l.events.append(
            self._ctx,
            type="advance.held",
            subject_type=PAYMENT,
            subject_id=payment.id,
            payload={
                "label": copy.PAYMENT_EVENTS["advance.held"],
                "advance_id": str(advance.id),
                "order": so.ref,
                "proforma": proforma.ref if proforma is not None else None,
            },
        )
        return advance

    async def _answered_proforma(
        self, payment: PaymentReceived, data: AdvanceHold, sales_order_id: uuid.UUID
    ) -> Invoice | None:
        if data.proforma_invoice_id is None:
            return None
        proforma = await self._r.invoices.get_one(data.proforma_invoice_id, lock=True)
        if proforma is None:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        if (
            proforma.kind != InvoiceKind.PROFORMA.value
            or proforma.sales_order_id != sales_order_id
            or InvoiceStatus(proforma.status) not in OPEN_INVOICE_STATUSES
        ):
            raise _money_error("advance_proforma_invalid", ConflictError)
        if proforma.currency != payment.currency:
            raise _money_error(
                "advance_proforma_currency",
                UnprocessableError,
                invoice=proforma.ref or "",
                currency=proforma.currency,
            )
        if data.amount > proforma.outstanding_amount:
            raise _money_error(
                "advance_proforma_exceeds", UnprocessableError, invoice=proforma.ref or ""
            )
        return proforma

    # Shared with the advances service (ADR 0121): plan a line, settle an invoice.

    async def plan_line(
        self, payment: PaymentReceived, invoice: Invoice, line: AllocateLine
    ) -> tuple[Decimal, FxRate | None]:
        settings = match_settings(await current_settings(self._ctx, self._r.settings))
        return await self._plan_line(payment, invoice, line, settings)

    async def settle(
        self, invoice: Invoice, settled: Decimal, payment: PaymentReceived, tenant: Tenant | None
    ) -> None:
        await self._settle(invoice, settled, payment, tenant)

    async def tenant(self) -> Tenant | None:
        return await self._tenant()

    @property
    def realisation(self) -> RealisationService:
        return self._realisation

    @property
    def signals(self) -> ShipmentSignals:
        return self._signals

    # ================================================================ undo (ADR 0102)

    async def undo_allocation(
        self,
        payment_id: uuid.UUID,
        allocation_id: uuid.UUID,
        *,
        expected_version: int,
        reason: str | None,
    ) -> PaymentDetail:
        """Undo a match: the allocation is kept as reversed, the invoice and the payment (or the
        advance it was drawn from) get back exactly what it applied, and the realisation it
        started is cancelled (refused once a later realisation step or a certificate is
        recorded)."""
        payment = await self._r.payments.get_one(payment_id, lock=True)
        if payment is None:
            raise NotFoundError(copy.PAYMENTS["payment_not_found"])
        ensure_version(expected_version, payment.version)
        allocation = await self._r.allocations.get_one(payment.id, allocation_id, lock=True)
        if allocation is None:
            raise NotFoundError(copy.PAYMENTS["allocation_not_found"])
        advance = None
        if allocation.advance_id is not None:
            advance = await self._r.advances.get_one(allocation.advance_id, lock=True)
        await self.reverse(payment, allocation, advance=advance, reason=reason)
        return await self.get(payment.id)

    async def reverse(
        self,
        payment: PaymentReceived,
        allocation: PaymentAllocation,
        *,
        advance: OrderAdvance | None,
        reason: str | None,
    ) -> None:
        """Reverse one live allocation. The caller holds the payment's (and the advance's) row
        lock, in that order."""
        if allocation.reversed_at is not None:
            raise ConflictError(
                copy.PAYMENTS["allocation_reversed"], details={"code": "allocation_reversed"}
            )
        invoice = await self._r.invoices.get_one(allocation.invoice_id, lock=True)
        assert invoice is not None  # FK RESTRICT
        record = await self._r.realisation.for_allocation(allocation.id, lock=True)
        if record is not None and record.status != RealisationStatus.CANCELLED.value:
            started = len(record.timeline) > 1 or record.certificate_id is not None
            if record.status == RealisationStatus.COMPLETE.value or started:
                raise ConflictError(
                    copy.PAYMENTS["realisation_in_progress"],
                    details={"code": "realisation_in_progress", "realisation_id": str(record.id)},
                )
        tenant = await self._tenant()
        today = tenant_today(tenant)
        now = clock.now()
        before_invoice = invoice.status
        await self._settle(
            invoice, -(allocation.invoice_amount + allocation.bank_charges), payment, tenant
        )
        allocated_before = payment.allocated_amount
        if advance is not None:
            # An application gives back to its advance, not to the receipt's free part.
            advance.applied_amount -= allocation.amount
            advance.status = advance_status(advance).value
            advance.version += 1
            advance.updated_by = self._ctx.actor_id
        else:
            payment.allocated_amount -= allocation.amount
            payment.status = payment_status(payment).value
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        allocation.reversed_at = now
        allocation.reversed_by = self._ctx.actor_id
        allocation.reversal_reason = reason
        allocation.updated_by = self._ctx.actor_id
        await self._r.payments.flush()
        if record is not None and record.status != RealisationStatus.CANCELLED.value:
            record.status = RealisationStatus.CANCELLED.value
            record.version += 1
            record.updated_by = self._ctx.actor_id
            await self._r.realisation.flush()
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=REALISATION,
                subject_id=record.id,
                summary=f"Realisation cancelled: the payment match to {invoice.ref} was undone",
                changes={"status": {"from": RealisationStatus.OPEN.value, "to": record.status}},
            )
            await self._l.events.append(
                self._ctx,
                type="realisation.cancelled",
                subject_type=REALISATION,
                subject_id=record.id,
                payload={"label": copy.PAYMENT_EVENTS["realisation.cancelled"]},
            )
        await self._signals.refresh(invoice.shipment_id, today)
        amount = fmt(allocation.amount, payment.currency)
        changes: dict[str, Any] = {"allocations": {"from": str(allocation.id), "to": None}}
        if advance is not None:
            changes["advance_applied_amount"] = {
                "from": f"{advance.applied_amount + allocation.amount:f}",
                "to": f"{advance.applied_amount:f}",
            }
        else:
            changes["allocated_amount"] = {
                "from": f"{allocated_before:f}",
                "to": f"{payment.allocated_amount:f}",
            }
        what = "Advance application" if advance is not None else "Match"
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=f"{what} of {amount} to {invoice.ref} undone"
            + (f": {reason}" if reason else ""),
            changes=changes,
        )
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=INVOICE,
            subject_id=invoice.id,
            summary=f"Payment match of {amount} undone",
            changes={"status": {"from": before_invoice, "to": invoice.status}}
            if before_invoice != invoice.status
            else {},
        )
        event = (
            "advance.application_reversed" if advance is not None else "payment.allocation_reversed"
        )
        await self._l.events.append(
            self._ctx,
            type=event,
            subject_type=PAYMENT,
            subject_id=payment.id,
            payload={
                "label": copy.PAYMENT_EVENTS[event],
                "allocation_id": str(allocation.id),
                "invoice": invoice.ref,
            },
        )

    # ================================================================ FX rates

    async def create_rate(self, data: FxRateCreate) -> FxRateRead:
        if data.base == data.quote:
            raise _unprocessable("fx_same_currency")
        self._check_currency(data.base)
        self._check_currency(data.quote)
        rate = data.rate.quantize(Decimal("0.00000001"))
        existing = await self._r.fx_rates.find(data.base, data.quote, data.rate_date, data.source)
        if existing is not None:
            if existing.rate != rate:
                # A rate that priced a settlement doesn't change underneath it (ADR 0102).
                await self._ensure_rate_unused(existing)
                existing.rate = rate
                existing.version += 1
                existing.updated_by = self._ctx.actor_id
                await self._r.fx_rates.flush()
                await self._audit_rate(existing, AuditAction.UPDATE)
            return FxRateRead.model_validate(existing)
        record = await self._r.fx_rates.add(
            FxRateRecord(
                tenant_id=self._ctx.tenant_id,
                base=data.base,
                quote=data.quote,
                rate_date=data.rate_date,
                rate=rate,
                source=data.source.value,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.fx_rates.refresh(record)
        await self._audit_rate(record, AuditAction.CREATE)
        return FxRateRead.model_validate(record)

    async def _audit_rate(self, record: FxRateRecord, action: AuditAction) -> None:
        await self._l.audit.record(
            self._ctx,
            action=action,
            subject_type="fx_rate",
            subject_id=record.id,
            summary=f"1 {record.base} = {record.rate.normalize():f} {record.quote} on "
            f"{record.rate_date.isoformat()}",
        )

    async def list_rates(
        self,
        *,
        base: str | None,
        quote: str | None,
        cursor: str | None,
        limit: int | None,
        include_archived: bool = False,
    ) -> Page[FxRateRead]:
        rows, next_cursor = await self._r.fx_rates.search(
            base=base,
            quote=quote,
            cursor=cursor,
            limit=limit,
            include_archived=include_archived,
        )
        return Page(items=[FxRateRead.model_validate(r) for r in rows], next_cursor=next_cursor)

    async def _ensure_rate_unused(self, record: FxRateRecord, *, archive: bool = False) -> None:
        count, refs = await self._r.allocations.using_rate(record.id)
        if count == 0:
            return
        if archive:
            ensure_no_dependents(
                [Dependents(SubjectType.INVOICE, count, refs)],
                message=copy.PAYMENTS["fx_rate_in_use"].format(refs=", ".join(refs)),
            )
        raise ConflictError(
            copy.PAYMENTS["fx_rate_in_use"].format(refs=", ".join(refs)),
            details={"code": "fx_rate_in_use", "allocations": count, "invoices": refs},
        )

    async def _live_rate(self, rate_id: uuid.UUID) -> FxRateRecord:
        record = await self._r.fx_rates.get_one(rate_id, lock=True)
        if record is None:
            raise NotFoundError(copy.PAYMENTS["fx_rate_not_found"])
        if record.archived_at is not None:
            raise ConflictError(
                copy.PAYMENTS["fx_rate_archived"], details={"code": "subject_archived"}
            )
        return record

    async def update_rate(
        self, rate_id: uuid.UUID, data: FxRateUpdate, *, expected_version: int
    ) -> FxRateRead:
        record = await self._live_rate(rate_id)
        ensure_version(expected_version, record.version)
        before = {
            "rate": f"{record.rate:f}",
            "rate_date": record.rate_date.isoformat(),
            "source": record.source,
        }
        rate = data.rate.quantize(Decimal("0.00000001")) if data.rate is not None else record.rate
        rate_date = data.rate_date or record.rate_date
        source = (data.source or FxRateSource(record.source)).value
        after = {"rate": f"{rate:f}", "rate_date": rate_date.isoformat(), "source": source}
        changes = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
        if not changes:
            return FxRateRead.model_validate(record)
        await self._ensure_rate_unused(record)
        clash = await self._r.fx_rates.find(
            record.base, record.quote, rate_date, source, exclude=record.id
        )
        if clash is not None:
            raise ConflictError(copy.PAYMENTS["fx_rate_taken"], details={"code": "fx_rate_taken"})
        record.rate, record.rate_date, record.source = rate, rate_date, source
        record.version += 1
        record.updated_by = self._ctx.actor_id
        await self._r.fx_rates.flush()
        await self._r.fx_rates.refresh(record)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="fx_rate",
            subject_id=record.id,
            summary=f"1 {record.base} = {record.rate.normalize():f} {record.quote} on "
            f"{record.rate_date.isoformat()} (corrected)",
            changes=changes,
        )
        await self._l.events.append(
            self._ctx,
            type="fx_rate.updated",
            subject_type="fx_rate",
            subject_id=record.id,
            payload={"label": copy.PAYMENT_EVENTS["fx_rate.updated"]},
        )
        return FxRateRead.model_validate(record)

    async def archive_rate(self, rate_id: uuid.UUID, *, expected_version: int) -> FxRateRead:
        record = await self._live_rate(rate_id)
        ensure_version(expected_version, record.version)
        await self._ensure_rate_unused(record, archive=True)
        record.archived_at = clock.now()
        record.version += 1
        record.updated_by = self._ctx.actor_id
        await self._r.fx_rates.flush()
        await self._r.fx_rates.refresh(record)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type="fx_rate",
            subject_id=record.id,
            summary=f"Exchange rate {record.base}/{record.quote} of "
            f"{record.rate_date.isoformat()} archived",
            changes={"archived_at": {"from": None, "to": record.archived_at.isoformat()}},
        )
        await self._l.events.append(
            self._ctx,
            type="fx_rate.archived",
            subject_type="fx_rate",
            subject_id=record.id,
            payload={"label": copy.PAYMENT_EVENTS["fx_rate.archived"]},
        )
        return FxRateRead.model_validate(record)

    # ================================================================ settings

    async def get_settings(self) -> PaymentSettingsRead:
        return settings_read(await current_settings(self._ctx, self._r.settings))

    async def update_settings(
        self, data: PaymentSettingsUpdate, *, expected_version: int | None
    ) -> PaymentSettingsRead:
        row = await current_settings(self._ctx, self._r.settings, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        if data.auto_apply_currency is not None:
            self._check_currency(data.auto_apply_currency)
            self._check_precision(data.auto_apply_max_amount, data.auto_apply_currency)
        before = settings_read(row).model_dump(mode="json")
        row.auto_apply_max_amount = data.auto_apply_max_amount
        row.auto_apply_currency = data.auto_apply_currency
        row.auto_apply_min_confidence = data.auto_apply_min_confidence
        row.charges_tolerance_pct = data.charges_tolerance_pct
        row.charges_caps = (
            {k: f"{v:f}" for k, v in data.charges_caps.items()}
            if data.charges_caps is not None
            else None
        )
        row.reminders_enabled = data.reminders_enabled
        row.reminder_min_gap_days = data.reminder_min_gap_days
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.settings.flush()
        after = settings_read(row).model_dump(mode="json")
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="payment_settings",
            subject_id=row.id,
            summary="Payment matching settings changed",
            changes={
                k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]
            },
        )
        return settings_read(row)


def _open_invoice(r: MatchableInvoice) -> OpenInvoice:
    i = r.invoice
    refs = tuple(
        x for x in (i.pi_number, i.buyer_reference, r.sales_order_ref, r.shipment_ref) if x
    )
    return OpenInvoice(
        id=i.id,
        ref=i.ref or "",
        customer_id=i.customer_id,
        customer_name=r.customer_name,
        currency=i.currency,
        outstanding=i.outstanding_amount,
        issue_date=i.issue_date,
        due_date=i.due_date,
        references=refs,
    )


def _auto_eligible(
    payment: PaymentReceived,
    s: Suggestion,
    max_amount: Decimal | None,
    currency: str | None,
    min_confidence: Decimal,
) -> bool:
    """Auto-apply only exact, single-invoice, same-currency matches under the tenant's limit."""
    if max_amount is None or currency is None or payment.currency != currency:
        return False
    return (
        s.allocatable
        and s.kind is MatchKind.EXACT
        and len(s.lines) == 1
        and s.lines[0].fx_rate is None
        and not s.warnings
        and s.confidence >= min_confidence
        and round_money(sum((line.amount for line in s.lines), Decimal(0)), payment.currency)
        <= max_amount
    )
