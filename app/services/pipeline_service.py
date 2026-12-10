"""The sales pipeline (SAL-01, ADR 0089): enquiries, quotations and sales orders by stage, with
counts, value per currency and value in the workspace's base currency.

Values are never summed across currencies; each currency's total is converted once with the
newest rate the workspace recorded within `FX_MAX_AGE_DAYS` (shown with its date), rounded once to
the base currency's minor unit, and only then added. A currency without a recent rate is listed
as `unconverted` and left out of the base value, never guessed. Enquiries are valued at the
buyer's target prices (where stated). Archived drafts and superseded revisions don't count.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal

from app.core import copy
from app.core.order_constants import QuotationStatus, RequirementStatus, SalesOrderStatus
from app.core.sales_constants import FX_MAX_AGE_DAYS, PipelineKind
from app.repositories.sales import PipelineStat
from app.schemas.sales import (
    CurrencyAmount,
    Pipeline,
    PipelineFx,
    PipelineGroup,
    SalesPipelineStage,
)
from app.services.order_states import label
from app.services.order_support import OrderBase, today
from app.services.payments.matching import FxRate, find_rate
from app.services.pricing import round_money

R, Q, S = RequirementStatus, QuotationStatus, SalesOrderStatus

OPEN: dict[PipelineKind, tuple[str, ...]] = {
    PipelineKind.REQUIREMENT: (R.NEW, R.ANALYSING, R.QUOTED),
    PipelineKind.QUOTATION: (Q.DRAFT, Q.SENT),
    PipelineKind.SALES_ORDER: (S.DRAFT, S.PI_ISSUED, S.CONFIRMED, S.PARTIALLY_SHIPPED, S.SHIPPED),
}
CLOSED: dict[PipelineKind, tuple[str, ...]] = {
    PipelineKind.REQUIREMENT: (R.WON, R.LOST, R.CANCELLED),
    PipelineKind.QUOTATION: (Q.ACCEPTED, Q.REJECTED, Q.EXPIRED),
    PipelineKind.SALES_ORDER: (S.CLOSED, S.CANCELLED),
}


class PipelineService(OrderBase):
    async def pipeline(
        self, *, customer_id: uuid.UUID | None = None, include_closed: bool = False
    ) -> Pipeline:
        def statuses(kind: PipelineKind) -> tuple[str, ...]:
            return OPEN[kind] + (CLOSED[kind] if include_closed else ())

        q = self._sales.queries
        stats = {
            PipelineKind.REQUIREMENT: await q.requirement_counts(
                customer_id, statuses(PipelineKind.REQUIREMENT)
            ),
            PipelineKind.QUOTATION: await q.quotation_stats(
                customer_id, statuses(PipelineKind.QUOTATION)
            ),
            PipelineKind.SALES_ORDER: await q.sales_order_stats(
                customer_id, statuses(PipelineKind.SALES_ORDER)
            ),
        }
        base = await self._base_currency()
        on = today()
        currencies = sorted(
            {s.currency for rows in stats.values() for s in rows if s.currency} - {base}
        )
        rates = await self._rates(currencies, base)
        groups = [
            self._group(kind, statuses(kind), stats[kind], base, rates) for kind in PipelineKind
        ]
        return Pipeline(
            base_currency=base,
            as_of=on,
            fx=[
                PipelineFx(currency=c, rate=r.rate, rate_date=r.rate_date, rate_id=r.id)
                for c, r in sorted(rates.items())
            ],
            groups=groups,
        )

    async def _rates(self, currencies: Sequence[str], base: str) -> dict[str, FxRate]:
        if not currencies:
            return {}
        day = today()
        rows = await self._sales.fx_rates.around(
            [*currencies, base], on=day, max_age_days=FX_MAX_AGE_DAYS
        )
        recorded = [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows]
        out: dict[str, FxRate] = {}
        for cur in currencies:
            found = find_rate(recorded, cur, base, day, max_age_days=FX_MAX_AGE_DAYS)
            if found is not None:
                out[cur] = found
        return out

    @staticmethod
    def _group(
        kind: PipelineKind,
        statuses: tuple[str, ...],
        stats: Sequence[PipelineStat],
        base: str,
        rates: dict[str, FxRate],
    ) -> PipelineGroup:
        stages: list[SalesPipelineStage] = []
        for status in statuses:
            rows = [s for s in stats if s.status == status]
            totals: dict[str, Decimal] = {}
            for s in rows:
                if s.currency is not None and s.amount is not None:
                    totals[s.currency] = totals.get(s.currency, Decimal(0)) + s.amount
            value = Decimal(0)
            unconverted: list[str] = []
            for cur, amount in sorted(totals.items()):
                if cur == base:
                    value += round_money(amount, base)
                elif cur in rates:
                    value += round_money(amount * rates[cur].rate, base)
                else:
                    unconverted.append(cur)
            stages.append(
                SalesPipelineStage(
                    kind=kind,
                    status=status,
                    label=label(status),
                    count=sum(s.count for s in rows),
                    totals=[
                        CurrencyAmount(currency=c, amount=a) for c, a in sorted(totals.items())
                    ],
                    value_base=value if totals else None,
                    unconverted=unconverted,
                )
            )
        valued = [s.value_base for s in stages if s.value_base is not None]
        return PipelineGroup(
            kind=kind,
            label=copy.PIPELINE_LABELS[kind.value],
            count=sum(s.count for s in stages),
            value_base=sum(valued, Decimal(0)) if valued else None,
            unconverted=sorted({c for s in stages for c in s.unconverted}),
            stages=stages,
        )
