"""Profit of the shipments invoiced in a period, for the owner dashboard (HOM-04, #670).

The per-shipment margin is #223's `MarginService`; this sums it, so the dashboard's number is the
sum of the numbers on the shipment pages. A shipment counts once, in the period of its first
issued export commercial invoice (the #652 turnover set), at most `PROFIT_SHIPMENTS_MAX` of them,
most recent first. Money is in the workspace's base currency.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from app.core import copy
from app.core.money_constants import DashboardPeriod
from app.core.tenancy import TenantContext
from app.repositories.dashboard import OwnerProfitRepository
from app.repositories.payments import PaymentLookups
from app.schemas.dashboard import OwnerProfit, ShipmentProfitRow
from app.schemas.margin import MarginRead
from app.services.margin_service import MarginService
from app.services.owner_dashboard_service import period_start
from app.services.payments_support import tenant_today

PROFIT_SHIPMENTS_MAX: Final = 200
RANKED: Final = 5
ZERO = Decimal(0)
_PCT = Decimal("0.01")


def _revenue(read: MarginRead) -> Decimal:
    line = next((x for x in read.lines if x.key == "revenue"), None)
    return line.actual if line is not None and line.actual is not None else ZERO


class OwnerProfitService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: OwnerProfitRepository,
        lookups: PaymentLookups,
        margins: MarginService,
        *,
        amounts_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._l = lookups
        self._margins = margins
        self._visible = amounts_visible

    async def profit(self, period: DashboardPeriod) -> OwnerProfit:
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        base = tenant.base_currency if tenant is not None else "USD"
        fiscal_month = tenant.fiscal_year_start_month if tenant is not None else 1
        start = period_start(today, period, fiscal_month)
        rows = await self._repo.shipments_invoiced_between(start, today, PROFIT_SHIPMENTS_MAX + 1)
        truncated = len(rows) > PROFIT_SHIPMENTS_MAX
        rows = rows[:PROFIT_SHIPMENTS_MAX]

        included: list[tuple[ShipmentProfitRow, Decimal, Decimal]] = []
        provisional = excluded = 0
        hidden = not self._visible
        reads: list[MarginRead] = []
        if not hidden:
            for row in rows:
                read = await self._margins.shipment(row.shipment_id)
                if not read.amounts_visible:
                    hidden = True
                    break
                reads.append(read)

        if not hidden:
            for row, read in zip(rows, reads, strict=True):
                if read.actual_margin is None or read.unconverted:
                    excluded += 1
                    continue
                if read.provisional:
                    provisional += 1
                included.append(
                    (
                        ShipmentProfitRow(
                            shipment_id=row.shipment_id,
                            ref=row.ref,
                            actual_margin=read.actual_margin,
                            actual_margin_pct=read.actual_margin_pct,
                            provisional=read.provisional,
                            href=f"/shipments/{row.shipment_id}/money",
                        ),
                        read.actual_margin,
                        _revenue(read),
                    )
                )

        margin: Decimal | None = None
        revenue: Decimal | None = None
        pct: Decimal | None = None
        best: list[ShipmentProfitRow] = []
        worst: list[ShipmentProfitRow] = []
        if hidden:
            provisional_out = excluded_out = None
        else:
            provisional_out, excluded_out = provisional, excluded
            margin = sum((m for _, m, _ in included), ZERO)
            revenue = sum((r for _, _, r in included), ZERO)
            if revenue != 0:
                pct = (margin * 100 / revenue).quantize(_PCT, rounding=ROUND_HALF_UP)
            # A shipment is listed once per list; with fewer than ten included the lists overlap.
            # Ties keep the newest-invoiced first (the repository's order); sorts are stable.
            best = [r for r, _, _ in sorted(included, key=lambda x: x[1], reverse=True)[:RANKED]]
            worst = [r for r, _, _ in sorted(included, key=lambda x: x[1])[:RANKED]]
        return OwnerProfit(
            period=period,
            period_label=copy.DASHBOARD_PERIOD_LABELS[period.value],
            date_from=start,
            date_to=today,
            currency=base,
            amounts_visible=not hidden,
            shipments=len(rows),
            provisional=provisional_out,
            excluded=excluded_out,
            truncated=truncated,
            revenue=revenue,
            actual_margin=margin,
            margin_pct=pct,
            best=best,
            worst=worst,
        )
