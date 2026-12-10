"""Realised FX gain or loss (ADR 0123): per allocation, on an invoice, on a receipt, and summed
per period, customer, shipment, invoice or receipt.

Reads only. Every rate used is listed with its date and source; a missing rate leaves that line's
gain empty and says which rate to record, never a guessed number.
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.core import copy
from app.core.exceptions import UnprocessableError
from app.core.money_constants import RealisedFxGroupBy, RealisedFxKind, RealisedFxStatus
from app.core.payment_constants import FxRateSource
from app.core.tenancy import TenantContext
from app.models.payments import Invoice
from app.repositories.fx_contract import FxContractRepository
from app.repositories.money import FxFilters, FxRow, RealisedFxRepository
from app.repositories.payments import FxRateRepository, PaymentLookups, PaymentRepositories
from app.schemas.money import (
    FxRateUsed,
    MissingRate,
    RealisedFx,
    RealisedFxGroup,
    RealisedFxLine,
    RealisedFxReport,
    RealisedFxTotals,
)
from app.services.money_support import fx_line, rate_used
from app.services.payments.ageing import REPORT_RATE_MAX_AGE_DAYS, RateRow
from app.services.payments.realised_fx import (
    BaseRate,
    FxResult,
    StoredRate,
    booked_rate,
    has_fx,
    realise,
    realised_rate,
    totals,
)
from app.services.payments_support import tenant_today

_CENT4 = Decimal("0.0001")

# One call computes at most this many allocations; a longer period is refused (422).
MAX_LINES = 5000
# Lines one invoice or receipt detail shows.
DETAIL_LINES = 500


@dataclass
class Computed:
    base: str
    lines: list[RealisedFxLine] = field(default_factory=list)
    results: list[FxResult] = field(default_factory=list)
    rates: dict[tuple[object, ...], FxRateUsed] = field(default_factory=dict)
    missing: dict[tuple[str, date], MissingRate] = field(default_factory=dict)


def _stored(invoice: Invoice) -> StoredRate:
    return StoredRate(
        invoice.booked_fx_rate,
        invoice.booked_fx_rate_date,
        invoice.booked_fx_rate_source,
        invoice.booked_fx_rate_id,
        invoice.booked_base_currency,
    )


def _rate_key(rate: BaseRate) -> tuple[object, ...]:
    return (rate.basis.value, rate.currency, rate.fx_rate_id, rate.rate_date, rate.rate)


def totals_read(results: Sequence[FxResult], base: str) -> RealisedFxTotals:
    t = totals(results, base)
    return RealisedFxTotals(
        base_currency=base,
        net=t.net,
        gains=t.gains,
        losses=t.losses,
        count=t.count,
        missing=t.missing,
    )


class RealisedFxCalculator:
    """Turns allocations into lines: one rate query for the whole set."""

    def __init__(self, repo: RealisedFxRepository, fx_rates: FxRateRepository) -> None:
        self._repo = repo
        self._fx = fx_rates

    async def _rows_for(self, rows: Sequence[FxRow], base: str) -> list[RateRow]:
        currencies = {
            c for r in rows for c in (r.invoice.currency, r.payment.currency) if c != base
        }
        if not currencies:
            return []
        dates = [d for r in rows for d in (r.invoice.issue_date, r.payment.value_date)]
        first, last = min(dates), max(dates)
        return [
            RateRow(x.id, x.base, x.quote, x.rate_date, x.rate, FxRateSource(x.source))
            for x in await self._fx.around(
                [*sorted(currencies), base],
                on=last,
                max_age_days=(last - first).days + REPORT_RATE_MAX_AGE_DAYS,
            )
        ]

    async def compute(self, rows: Sequence[FxRow], base: str) -> Computed:
        rows = [r for r in rows if has_fx(r.invoice.currency, r.payment.currency, base)]
        table = await self._rows_for(rows, base)
        out = Computed(base)
        for row in rows:
            a, p, i = row.allocation, row.payment, row.invoice
            kind = RealisedFxKind.ADVANCE if a.advance_id is not None else RealisedFxKind.RECEIPT
            realised = realised_rate(
                currency=p.currency,
                value_date=p.value_date,
                base=base,
                converted_currency=p.converted_currency,
                converted_rate=p.fx_rate,
                converted_on=p.fx_rate_date,
                rows=table,
            )
            booked = (
                realised
                if kind is RealisedFxKind.ADVANCE
                else booked_rate(
                    currency=i.currency,
                    issue_date=i.issue_date,
                    base=base,
                    stored=_stored(i),
                    rows=table,
                )
            )
            result = realise(
                kind=kind,
                invoice_amount=a.invoice_amount,
                invoice_currency=i.currency,
                amount=a.amount,
                payment_currency=p.currency,
                base=base,
                booked=booked if kind is RealisedFxKind.RECEIPT else None,
                realised=realised,
            )
            missing: MissingRate | None = None
            if result.status is RealisedFxStatus.BOOKED_RATE_MISSING:
                missing = MissingRate(currency=i.currency, base_currency=base, on=i.issue_date)
            elif result.status is RealisedFxStatus.REALISED_RATE_MISSING:
                missing = MissingRate(currency=p.currency, base_currency=base, on=p.value_date)
            if missing is not None:
                out.missing[(missing.currency, missing.on)] = missing
            for rate in (booked, realised):
                if rate is not None and rate.currency != base:
                    out.rates.setdefault(_rate_key(rate), rate_used(rate))
            out.results.append(result)
            out.lines.append(
                fx_line(
                    allocation_id=a.id,
                    payment=p,
                    invoice=i,
                    advance_id=a.advance_id,
                    amount=a.amount,
                    invoice_amount=a.invoice_amount,
                    bank_charges=a.bank_charges,
                    base=base,
                    kind=kind,
                    booked=booked,
                    realised=realised,
                    result=result,
                    missing=missing,
                )
            )
        return out

    async def detail(self, base: str, filters: FxFilters) -> RealisedFx:
        computed = await self.compute(await self._repo.rows(filters, limit=DETAIL_LINES), base)
        return RealisedFx(
            base_currency=base,
            totals=totals_read(computed.results, base),
            lines=computed.lines,
        )

    async def invoice_rate(self, invoice: Invoice, base: str) -> BaseRate | None:
        """The rate an invoice is booked at: its copy, else the lookup on its issue date."""
        stored = _stored(invoice)
        if invoice.currency == base or (stored.rate is not None and stored.base == base):
            return booked_rate(
                currency=invoice.currency,
                issue_date=invoice.issue_date,
                base=base,
                stored=stored,
                rows=[],
            )
        rows = [
            RateRow(x.id, x.base, x.quote, x.rate_date, x.rate, FxRateSource(x.source))
            for x in await self._fx.around(
                [invoice.currency, base],
                on=invoice.issue_date,
                max_age_days=REPORT_RATE_MAX_AGE_DAYS,
            )
        ]
        return booked_rate(
            currency=invoice.currency,
            issue_date=invoice.issue_date,
            base=base,
            stored=stored,
            rows=rows,
        )


class RealisedFxService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        fx: RealisedFxRepository,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._fx = fx
        self._calc = RealisedFxCalculator(fx, repos.fx_rates)

    async def report(
        self,
        *,
        date_from: date | None,
        date_to: date | None,
        group_by: RealisedFxGroupBy | None,
        customer_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        currency: str | None,
        lines: bool,
    ) -> RealisedFxReport:
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        base = tenant.base_currency if tenant is not None else "USD"
        zone = tenant.timezone if tenant is not None else "UTC"
        today = tenant_today(tenant)
        end = date_to or today
        start = date_from or end.replace(day=1)
        if start > end:
            raise UnprocessableError(copy.MONEY["range_order"], details={"code": "range_order"})
        rows = await self._fx.rows(
            FxFilters(
                date_from=start,
                date_to=end,
                customer_id=customer_id,
                shipment_id=shipment_id,
                invoice_currency=currency,
            ),
            limit=MAX_LINES + 1,
        )
        if len(rows) > MAX_LINES:
            raise UnprocessableError(
                copy.MONEY["range_too_large"], details={"code": "range_too_large"}
            )
        computed = await self._calc.compute(rows, base)
        forward = await self._forward_by_line(computed)
        forward_total = await FxContractRepository(self._fx.db).forward_gain_in_window(
            start, end, base
        )
        groups = await self._groups(computed, group_by, forward) if group_by is not None else []
        return RealisedFxReport(
            base_currency=base,
            time_zone=zone,
            date_from=start,
            date_to=end,
            group_by=group_by,
            totals=totals_read(computed.results, base),
            groups=groups,
            rates=sorted(computed.rates.values(), key=lambda r: (r.currency, r.rate_date)),
            missing_rates=sorted(computed.missing.values(), key=lambda m: (m.currency, m.on)),
            lines=computed.lines if lines else [],
            forward_gain_loss=forward_total,
        )

    async def _groups(
        self,
        computed: Computed,
        group_by: RealisedFxGroupBy,
        forward: Sequence[Decimal],
    ) -> builtins.list[RealisedFxGroup]:
        buckets: dict[str, list[FxResult]] = defaultdict(list)
        forward_sums: dict[str, Decimal] = defaultdict(Decimal)
        labels: dict[str, str] = {}
        for line, result, fwd in zip(computed.lines, computed.results, forward, strict=True):
            key, label = _group_key(line, group_by)
            buckets[key].append(result)
            forward_sums[key] += fwd
            labels.setdefault(key, label)
        if group_by is RealisedFxGroupBy.CUSTOMER:
            names = await self._r.invoices.party_names([uuid.UUID(k) for k in buckets])
            labels = {k: names.get(uuid.UUID(k), k) for k in buckets}
        elif group_by is RealisedFxGroupBy.SHIPMENT:
            refs = await self._fx.shipment_refs([uuid.UUID(k) for k in buckets if k != "none"])
            labels = {
                k: refs.get(uuid.UUID(k), k) if k != "none" else copy.MONEY_LABELS["no_shipment"]
                for k in buckets
            }
        ordered = sorted(buckets, key=lambda k: (labels[k], k))
        if group_by is RealisedFxGroupBy.MONTH:
            ordered = sorted(buckets)
        return [
            RealisedFxGroup(
                key=k,
                label=labels[k],
                totals=totals_read(buckets[k], computed.base),
                forward_gain_loss=forward_sums[k],
            )
            for k in ordered
        ]

    # --- #240 forward utilisation
    async def _forward_by_line(self, computed: Computed) -> builtins.list[Decimal]:
        """Each line's share of its receipt's forward gain or loss (ADR 0373), aligned with
        `computed.lines`. Separate from the realised figures, so nothing is counted twice. A
        receipt's gain is spread over ALL its live allocations, so a report filtered to one
        customer shows only that customer's share."""
        repo = FxContractRepository(self._fx.db)
        ids = sorted({line.payment_id for line in computed.lines}, key=str)
        gains = await repo.forward_gain_by_payment(ids, computed.base)
        totals = await repo.live_allocated_by_payment([i for i in ids if gains.get(i)])
        return split_forward_gain(
            [(ln.payment_id, ln.amount) for ln in computed.lines], gains, totals
        )


def split_forward_gain(
    lines: Sequence[tuple[uuid.UUID, Decimal]],
    gains: dict[uuid.UUID, Decimal],
    totals: dict[uuid.UUID, Decimal],
) -> builtins.list[Decimal]:
    """Spread each receipt's forward gain over its live allocations pro rata to the amounts they
    cover (`totals`: all of them, not only the lines shown), rounded to 4 places. When the lines
    shown are all of the receipt's allocations, the last takes the remainder so the shares add up
    exactly."""
    out = [Decimal(0)] * len(lines)
    by_payment: dict[uuid.UUID, builtins.list[int]] = defaultdict(list)
    for i, (payment_id, _) in enumerate(lines):
        by_payment[payment_id].append(i)
    for payment_id, idx in by_payment.items():
        gain = gains.get(payment_id)
        shown = sum((lines[i][1] for i in idx), Decimal(0))
        total = totals.get(payment_id, shown)
        if not gain or total <= 0:
            continue
        complete = shown == total
        left = gain
        for i in idx[:-1] if complete else idx:
            share = (gain * lines[i][1] / total).quantize(_CENT4, rounding=ROUND_HALF_UP)
            out[i] = share
            left -= share
        if complete:
            out[idx[-1]] = left
    return out


def _group_key(line: RealisedFxLine, group_by: RealisedFxGroupBy) -> tuple[str, str]:
    match group_by:
        case RealisedFxGroupBy.MONTH:
            key = line.realised_on.strftime("%Y-%m")
            return key, line.realised_on.strftime("%B %Y")
        case RealisedFxGroupBy.CUSTOMER:
            return str(line.customer_id), str(line.customer_id)
        case RealisedFxGroupBy.SHIPMENT:
            return (str(line.shipment_id) if line.shipment_id else "none"), ""
        case RealisedFxGroupBy.INVOICE:
            return str(line.invoice_id), line.invoice_ref or str(line.invoice_id)
        case RealisedFxGroupBy.PAYMENT:
            label = copy.MONEY_LABELS["payment_of"].format(date=line.realised_on.isoformat())
            if line.payment_reference:
                label = f"{line.payment_reference} ({line.realised_on.isoformat()})"
            return str(line.payment_id), label
