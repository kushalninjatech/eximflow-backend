"""Receivables ageing in each currency and in the workspace's base currency (AGE-01, RPT-06;
ADR 0103). Buckets as ADR 0044, today in the tenant's time zone. Conversions use one explicit,
listed rate per currency; a missing rate leaves the base figures empty rather than partial. Each
base figure is rounded once from the exact conversion of what it covers, so the receivables-ageing
report (ADR 0109) shows the same figures to the minor unit."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from decimal import Decimal

from app.core import copy
from app.core.payment_constants import BUCKET_ORDER, AgeingGroupBy, FxRateSource
from app.core.tenancy import TenantContext
from app.repositories.payments import AgeingCell, PaymentLookups, PaymentRepositories
from app.schemas.payments import (
    AgeingAmount,
    AgeingBase,
    AgeingCurrency,
    AgeingGroup,
    AgeingRateUsed,
    AgeingReport,
    LabelledCode,
)
from app.services.payments.ageing import (
    REPORT_RATE_MAX_AGE_DAYS,
    RateRow,
    ReportRate,
    exact_base,
    report_rate,
)
from app.services.payments.money import round_money
from app.services.payments_support import tenant_today


class AgeingReportService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        *,
        amounts_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._visible = amounts_visible

    async def report(
        self,
        *,
        group_by: AgeingGroupBy | None,
        currency: str | None,
        rate_source: FxRateSource | None,
        cursor: str | None,
        limit: int | None,
    ) -> AgeingReport:
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        base = tenant.base_currency if tenant is not None else "USD"
        zone = tenant.timezone if tenant is not None else "UTC"
        totals = await self._r.invoices.ageing_totals(today, currency)
        currencies = sorted({c.currency for c in totals})
        rates: dict[str, ReportRate] = {}
        missing: list[str] = []
        foreign = [c for c in currencies if c != base]
        if foreign:
            rows = [
                RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
                for r in await self._r.fx_rates.around(
                    [*foreign, base], on=today, max_age_days=REPORT_RATE_MAX_AGE_DAYS
                )
            ]
            for code in foreign:
                found = report_rate(rows, code, base, today, source=rate_source)
                if found is None:
                    missing.append(code)
                else:
                    rates[code] = found
        groups: builtins.list[AgeingGroup] = []
        next_cursor = None
        if group_by is AgeingGroupBy.BUYER:
            buyers, next_cursor = await self._r.invoices.ageing_buyers(
                currency, cursor=cursor, limit=limit
            )
            cells = await self._r.invoices.ageing_by_buyer(today, currency, [b for b, _ in buyers])
            by_buyer: dict[uuid.UUID | None, builtins.list[AgeingCell]] = defaultdict(list)
            for cell in cells:
                by_buyer[cell.customer_id].append(cell)
            for buyer_id, name in buyers:
                mine = by_buyer.get(buyer_id, [])
                groups.append(
                    AgeingGroup(
                        key=str(buyer_id),
                        label=name,
                        currencies=self._blocks(mine),
                        base=self._base(mine, base, rates, missing),
                    )
                )
        return AgeingReport(
            as_of=today,
            time_zone=zone,
            base_currency=base,
            amounts_visible=self._visible,
            group_by=group_by.value if group_by is not None else None,
            buckets=[
                LabelledCode(code=b.value, label=copy.BUCKET_LABELS[b.value]) for b in BUCKET_ORDER
            ],
            totals=self._blocks(totals),
            base=self._base(totals, base, rates, missing),
            rates=[
                AgeingRateUsed(
                    currency=r.currency,
                    rate=r.rate,
                    rate_date=r.rate_date,
                    source=r.source,
                    fx_rate_id=r.fx_rate_id,
                    inverse=r.inverse,
                )
                for r in sorted(rates.values(), key=lambda r: r.currency)
            ]
            if self._visible
            else [],
            missing_rates=sorted(missing),
            groups=groups,
            next_cursor=next_cursor,
        )

    def _amount(self, value: Decimal | None) -> Decimal | None:
        return value if self._visible else None

    def _buckets(self, sums: dict[str, tuple[Decimal, int]]) -> builtins.list[AgeingAmount]:
        return [
            AgeingAmount(
                bucket=b,
                label=copy.BUCKET_LABELS[b.value],
                amount=self._amount(sums.get(b.value, (Decimal(0), 0))[0]),
                count=sums.get(b.value, (Decimal(0), 0))[1],
            )
            for b in BUCKET_ORDER
        ]

    def _blocks(self, cells: Iterable[AgeingCell]) -> builtins.list[AgeingCurrency]:
        by_currency: dict[str, builtins.list[AgeingCell]] = defaultdict(list)
        for cell in cells:
            by_currency[cell.currency].append(cell)
        out = []
        for code in sorted(by_currency):
            mine = by_currency[code]
            sums = {c.bucket: (c.outstanding, c.count) for c in mine}
            total = sum((c.outstanding for c in mine), Decimal(0))
            secured = sum((c.secured for c in mine), Decimal(0))
            out.append(
                AgeingCurrency(
                    currency=code,
                    buckets=self._buckets(sums),
                    total=self._amount(total),
                    count=sum(c.count for c in mine),
                    secured=self._amount(secured),
                    unsecured=self._amount(total - secured),
                )
            )
        return out

    def _base(
        self,
        cells: Sequence[AgeingCell],
        base: str,
        rates: dict[str, ReportRate],
        missing: Sequence[str],
    ) -> AgeingBase | None:
        """Every figure in the base currency, each rounded once (half up, ISO 4217 minor units)
        from the exact conversion of what it covers (ADR 0103 amendment 1): a bucket from all its
        currencies, the total from every cell. None while a rate the cells need is missing (never
        a partial total) or amounts are hidden."""
        if not self._visible or any(c.currency in missing for c in cells):
            return None
        exact: dict[str, tuple[Decimal, int]] = {}
        total = secured = Decimal(0)
        for cell in cells:
            converted = exact_base(cell.outstanding, cell.currency, base, rates.get(cell.currency))
            converted_secured = exact_base(
                cell.secured, cell.currency, base, rates.get(cell.currency)
            )
            assert converted is not None
            assert converted_secured is not None
            amount, count = exact.get(cell.bucket, (Decimal(0), 0))
            exact[cell.bucket] = (amount + converted, count + cell.count)
            total += converted
            secured += converted_secured
        return AgeingBase(
            currency=base,
            buckets=self._buckets({b: (round_money(v, base), n) for b, (v, n) in exact.items()}),
            total=round_money(total, base),
            secured=round_money(secured, base),
            unsecured=round_money(total - secured, base),
        )
