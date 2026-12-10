"""The owner dashboard (HOM-04, ADR 0123 §5-6): order book, cash, overdue receivables, proceeds
deadlines at risk, shipments at risk, approvals waiting and a ranked list of alerts.

Every figure is per currency first, then in the base currency at one listed rate per currency as of
today (ADR 0103 rule); a figure whose currencies lack a rate has no base value. Dates are the
tenant's. A fixed number of queries, whatever the size of the workspace.

A member limited to some legal entities (ADR 0130 §3) sees figures, lists and alerts from those
entities only (the repositories filter every entity-scoped read). Approvals waiting carry no
entity, so they are a workspace-wide figure: left out for such a member (#101).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.core import clock, copy
from app.core.money_constants import (
    ALERT_SEVERITY_ORDER,
    AlertCode,
    AlertSeverity,
    DashboardPeriod,
    PipelineStageKey,
)
from app.core.payment_constants import BUCKET_ORDER, AgeingBucket, FxRateSource
from app.core.shipment_constants import RiskLevel
from app.core.tenancy import TenantContext
from app.models.shipment import Shipment
from app.packs.registry import get_pack
from app.repositories.dashboard import (
    ApprovalStats,
    CustomerSumRow,
    DashboardRepository,
    ProgrammeSumRow,
)
from app.repositories.payments import AgeingRow, PaymentLookups, PaymentRepositories
from app.schemas.dashboard import (
    Alert,
    AlertLink,
    ApprovalsBlock,
    AttentionBlock,
    CashBlock,
    DashboardPipelineStage,
    IncentiveProgrammeRow,
    IncentivesPendingBlock,
    OrderBook,
    OverdueBlock,
    OverdueBucket,
    OwnerDashboard,
    ProceedsBlock,
    ShipmentsAtRisk,
    TopBuyer,
    TurnoverBlock,
)
from app.schemas.money import CurrencyFigure, MoneyFigure
from app.schemas.operations import AtRiskShipment
from app.schemas.shipment import tracks_of
from app.services.alerts.feed import AlertFeedService
from app.services.money_support import rate_used
from app.services.payments.ageing import REPORT_RATE_MAX_AGE_DAYS, RateRow
from app.services.payments.realised_fx import BaseRate, table_rate, to_base
from app.services.payments_support import pack_for, tenant_today
from app.services.proceeds_deadlines import PROCEEDS_WINDOW_DAYS, proceeds_at_risk

EXPECTED_DAYS = 30
TOP = 10
BLOCKING_ALERTS = 5
TOP_BUYERS = 5


def period_start(today: date, period: DashboardPeriod, fiscal_start_month: int) -> date:
    """First day of the month, the fiscal quarter or the fiscal year that contains `today`."""
    if period is DashboardPeriod.MONTH:
        return today.replace(day=1)
    # Months since the fiscal year started; a quarter starts at a multiple of three of them.
    elapsed = (today.month - fiscal_start_month) % 12
    offset = elapsed - elapsed % 3 if period is DashboardPeriod.QUARTER else 0
    month = (fiscal_start_month - 1 + offset) % 12 + 1
    year = today.year if month <= today.month else today.year - 1
    return date(year, month, 1)


@dataclass(frozen=True)
class Amount:
    currency: str
    amount: Decimal
    count: int


class OwnerDashboardService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: DashboardRepository,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        *,
        amounts_visible: bool,
        alerts: AlertFeedService,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._r = repos
        self._l = lookups
        self._visible = amounts_visible
        self._alerts = alerts

    async def dashboard(self, period: DashboardPeriod) -> OwnerDashboard:
        now = clock.now()
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        base = tenant.base_currency if tenant is not None else "USD"
        zone = tenant.timezone if tenant is not None else "UTC"
        fiscal_month = tenant.fiscal_year_start_month if tenant is not None else 1
        start = period_start(today, period, fiscal_month)

        book = await self._repo.order_book(today)
        received = await self._repo.received(start, today)
        expected = await self._repo.due_between(today, today + timedelta(days=EXPECTED_DAYS))
        ageing = await self._r.invoices.ageing(today)
        held = await self._r.advances.held_totals()
        unmatched = await self._repo.unmatched_receipts()
        closed_count, _ = await self._r.advances.on_closed_orders()
        risk_counts = await self._repo.risk_counts()
        at_risk = await self._repo.at_risk(limit=TOP)
        # --- #101 entity scope: approvals belong to no entity; a restricted member gets none, also
        # those whose subject is a record of their own entity. A deliberate limit until approvals
        # can be told apart by their subject's entity (follow-up noted on #101).
        approvals = (
            await self._repo.approvals(now)
            if self._ctx.entity_scope is None
            else ApprovalStats(count=0, oldest_at=None, over_a_day=0)
        )
        # --- end #101
        proceeds, proceeds_applies = await proceeds_at_risk(
            self._repo, tenant, today, visible=self._visible
        )

        # --- #652 owner dashboard figures
        fiscal_start = period_start(today, DashboardPeriod.YEAR, fiscal_month)
        turnover_period = await self._repo.turnover(start, today)
        turnover_year = await self._repo.turnover(fiscal_start, today)
        buyer_rows = await self._repo.turnover_by_customer(fiscal_start, today)
        pack = pack_for(tenant)
        incentives_apply = bool(pack.incentive_programs)
        incentive_rows = await self._repo.incentives_pending() if incentives_apply else []
        pipeline = await self._repo.pipeline_counts()
        attention = await self._alerts.count()
        # --- end #652

        overdue_rows = [r for r in ageing if r.bucket != AgeingBucket.CURRENT.value]
        money_currencies = {
            *(r.currency for r in received),
            *(r.currency for r in expected),
            *(r.currency for r in overdue_rows),
            *(h.currency for h in held),
            *(r.currency for r in unmatched),
            *(r.currency for r in turnover_period),
            *(r.currency for r in turnover_year),
            *(r.currency for r in buyer_rows),
            *(r.currency for r in incentive_rows),
        }
        currencies = {r.currency for r in book} | (money_currencies if self._visible else set())
        rates = await self._rates(currencies - {base}, base, today)
        missing = sorted(c for c in currencies - {base} if c not in rates)
        fig = _Figures(base, rates)

        book_figure = fig.make  # prices to customers: every reader sees them (ADR 0025)
        money = fig.make if self._visible else fig.hidden
        order_book = OrderBook(
            open_orders=sum(r.orders for r in book),
            delayed=sum(r.delayed for r in book),
            unpriced=sum(r.unpriced for r in book),
            value=book_figure(Amount(r.currency, r.value, r.orders) for r in book),
            invoiced=book_figure(Amount(r.currency, r.invoiced, r.orders) for r in book),
            balance=book_figure(Amount(r.currency, r.balance, r.orders) for r in book),
        )
        cash = CashBlock(
            period=period,
            period_label=copy.DASHBOARD_PERIOD_LABELS[period.value],
            date_from=start,
            date_to=today,
            received=money(Amount(r.currency, r.amount, r.count) for r in received),
            expected_next_30_days=money(Amount(r.currency, r.amount, r.count) for r in expected),
            advances_held=money(Amount(h.currency, h.remaining, h.count) for h in held),
            unmatched_receipts=money(Amount(r.currency, r.amount, r.count) for r in unmatched),
        )
        buckets = [
            OverdueBucket(
                bucket=b,
                label=copy.BUCKET_LABELS[b.value],
                count=sum(r.count for r in overdue_rows if r.bucket == b.value),
                figure=money(
                    Amount(r.currency, r.outstanding, r.count)
                    for r in overdue_rows
                    if r.bucket == b.value
                ),
            )
            for b in BUCKET_ORDER
            if b is not AgeingBucket.CURRENT
        ]
        overdue = OverdueBlock(
            count=sum(r.count for r in overdue_rows),
            total=money(_by_currency(overdue_rows)),
            buckets=buckets,
        )
        shipments = ShipmentsAtRisk(
            count=sum(risk_counts.values()),
            blocking=risk_counts.get(RiskLevel.BLOCKING.value, 0),
            watch=risk_counts.get(RiskLevel.WATCH.value, 0),
            items=[_at_risk(s) for s in at_risk],
        )
        approvals_block = ApprovalsBlock(
            count=approvals.count,
            oldest_at=approvals.oldest_at,
            waiting_over_a_day=approvals.over_a_day,
        )
        passed = sum(1 for p in proceeds if p.days_left < 0)
        proceeds_block = ProceedsBlock(
            applies=proceeds_applies,
            window_days=PROCEEDS_WINDOW_DAYS,
            passed=passed,
            near=len(proceeds) - passed,
            items=proceeds[:TOP],
        )
        alerts = _alerts(
            overdue=overdue,
            at_risk=shipments,
            proceeds=proceeds_block,
            approvals=approvals_block,
            missing=missing if self._visible else [],
            base=base,
            unmatched=sum(r.count for r in unmatched) if self._visible else 0,
            advances_on_closed=closed_count,
        )
        return OwnerDashboard(
            generated_at=now,
            as_of=today,
            time_zone=zone,
            base_currency=base,
            amounts_visible=self._visible,
            rates=sorted((rate_used(r) for r in rates.values()), key=lambda r: r.currency),
            missing_rates=missing,
            order_book=order_book,
            cash=cash,
            overdue=overdue,
            proceeds=proceeds_block,
            shipments_at_risk=shipments,
            approvals=approvals_block,
            alerts=alerts,
            # --- #652
            turnover=TurnoverBlock(
                period=money(Amount(r.currency, r.amount, r.count) for r in turnover_period),
                fiscal_year=money(Amount(r.currency, r.amount, r.count) for r in turnover_year),
                fiscal_year_from=fiscal_start,
            ),
            top_buyers=_top_buyers(
                buyer_rows,
                fig,
                money,
                total=fig.make(Amount(r.currency, r.amount, r.count) for r in turnover_year).base
                if self._visible
                else None,
                visible=self._visible,
            ),
            incentives_pending=_incentives(incentive_rows, money, applies=incentives_apply),
            pipeline=[
                DashboardPipelineStage(
                    stage=key,
                    label=copy.PIPELINE_STAGE_LABELS[key.value],
                    count=count,
                    href=href,
                )
                for key, count, href in (
                    (PipelineStageKey.QUOTED, pipeline.quoted, "/sales/quotations?status=sent"),
                    (PipelineStageKey.ORDERED, pipeline.ordered, "/sales/orders"),
                    (PipelineStageKey.IN_PRODUCTION, pipeline.in_production, "/sales/orders"),
                    (
                        PipelineStageKey.READY_TO_SHIP,
                        pipeline.ready_to_ship,
                        "/shipments?phase=pre_shipment",
                    ),
                    (
                        PipelineStageKey.ON_THE_WATER,
                        pipeline.on_the_water,
                        "/shipments?phase=in_transit",
                    ),
                )
            ],
            attention=AttentionBlock(**attention.model_dump(), href="/alerts"),
            # --- end #652
        )

    async def _rates(self, currencies: set[str], base: str, today: date) -> dict[str, BaseRate]:
        if not currencies:
            return {}
        rows = [
            RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
            for r in await self._r.fx_rates.around(
                [*sorted(currencies), base], on=today, max_age_days=REPORT_RATE_MAX_AGE_DAYS
            )
        ]
        out: dict[str, BaseRate] = {}
        for code in currencies:
            found = table_rate(rows, code, base, today)
            if found is not None:
                out[code] = found
        return out


class _Figures:
    """Builds money figures per currency and in the base currency at the listed rates."""

    def __init__(self, base: str, rates: dict[str, BaseRate]) -> None:
        self._base = base
        self._rates = rates

    def make(self, amounts: Iterable[Amount]) -> MoneyFigure:
        rows = _merge(amounts)
        total = Decimal(0)
        missing: list[str] = []
        for row in rows:
            if row.currency == self._base:
                total += row.amount
                continue
            rate = self._rates.get(row.currency)
            if rate is None:
                missing.append(row.currency)
                continue
            total += to_base(row.amount, row.currency, self._base, rate)
        return MoneyFigure(
            amounts=[
                CurrencyFigure(currency=r.currency, amount=r.amount, count=r.count) for r in rows
            ],
            base=None if missing else total,
            missing_rates=missing,
        )

    def hidden(self, amounts: Iterable[Amount]) -> MoneyFigure:
        rows = _merge(amounts)
        return MoneyFigure(
            amounts=[CurrencyFigure(currency=r.currency, amount=None, count=r.count) for r in rows],
            base=None,
        )


# --- #652 owner dashboard figures
def _top_buyers(
    rows: Sequence[CustomerSumRow],
    fig: _Figures,
    money: Callable[[Iterable[Amount]], MoneyFigure],
    *,
    total: Decimal | None,
    visible: bool,
) -> list[TopBuyer]:
    """The five customers with the most fiscal-year turnover in the base currency; those whose
    currencies lack a rate come last. Without `finance:read` there are no rates, so buyers are
    ranked by their invoice count (no amount leaks through the order)."""
    by_party: dict[uuid.UUID, tuple[str, list[Amount]]] = {}
    for r in rows:
        by_party.setdefault(r.party_id, (r.name, []))[1].append(
            Amount(r.currency, r.amount, r.count)
        )
    ranked = []
    for party_id, (name, amounts) in by_party.items():
        figure = fig.make(amounts)
        ranked.append((party_id, name, amounts, figure))

    def order(item: tuple[uuid.UUID, str, list[Amount], MoneyFigure]) -> tuple[int, Decimal, str]:
        _, name, amounts, figure = item
        if not visible:
            return (0, Decimal(-sum(a.count for a in amounts)), name)
        if figure.base is None:
            return (1, Decimal(0), name)
        return (0, -figure.base, name)

    out: list[TopBuyer] = []
    for party_id, name, amounts, figure in sorted(ranked, key=order)[:TOP_BUYERS]:
        share = None
        if total is not None and figure.base is not None and total != 0:
            share = (figure.base * 100 / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        out.append(
            TopBuyer(
                party_id=party_id,
                name=name,
                turnover=money(amounts),
                share_pct=share,
                href=f"/parties/{party_id}",
            )
        )
    return out


def _incentives(
    rows: Sequence[ProgrammeSumRow],
    money: Callable[[Iterable[Amount]], MoneyFigure],
    *,
    applies: bool,
) -> IncentivesPendingBlock:
    """Pending incentive money per programme (names from each claim's own pack)."""
    names: dict[str, str] = {}
    amounts: dict[str, list[Amount]] = {}
    for r in rows:
        program = get_pack(r.pack_code).incentive_program(r.programme_code)
        names.setdefault(r.programme_code, program.name if program else r.programme_code)
        amounts.setdefault(r.programme_code, []).append(Amount(r.currency, r.amount, r.count))
    return IncentivesPendingBlock(
        applies=applies,
        total=money(a for rows_ in amounts.values() for a in rows_),
        programmes=[
            IncentiveProgrammeRow(
                programme_code=code,
                programme_name=names[code],
                count=sum(a.count for a in amounts[code]),
                pending=money(amounts[code]),
            )
            for code in sorted(amounts)
        ],
        href="/payments/incentives",
    )


# --- end #652


def _merge(amounts: Iterable[Amount]) -> list[Amount]:
    sums: dict[str, tuple[Decimal, int]] = {}
    for a in amounts:
        total, count = sums.get(a.currency, (Decimal(0), 0))
        sums[a.currency] = (total + a.amount, count + a.count)
    return [Amount(c, v, n) for c, (v, n) in sorted(sums.items())]


def _by_currency(rows: Sequence[AgeingRow]) -> list[Amount]:
    return [Amount(r.currency, r.outstanding, r.count) for r in rows]


def _at_risk(s: Shipment) -> AtRiskShipment:
    return AtRiskShipment.model_validate(
        {
            "id": s.id,
            "ref": s.ref,
            "phase": s.phase,
            "tracks": tracks_of(s)["tracks"],
            "risk_level": RiskLevel(s.risk_level),
            "risk_label": copy.RISK_LABELS[s.risk_level],
            "reason": str(s.risk_reasons[0].get("message")) if s.risk_reasons else None,
            "etd": s.etd,
        }
    )


def _alert(
    code: AlertCode, severity: AlertSeverity, title: str, count: int, link: AlertLink
) -> Alert:
    return Alert(
        code=code,
        severity=severity,
        severity_label=copy.ALERT_SEVERITY_LABELS[severity.value],
        title=title,
        count=count,
        link=link,
    )


def _alerts(
    *,
    overdue: OverdueBlock,
    at_risk: ShipmentsAtRisk,
    proceeds: ProceedsBlock,
    approvals: ApprovalsBlock,
    missing: Sequence[str],
    base: str,
    unmatched: int,
    advances_on_closed: int,
) -> list[Alert]:
    """The ranked alert list: critical first, then warnings, then information."""
    out: list[Alert] = []
    late90 = next(b for b in overdue.buckets if b.bucket is AgeingBucket.D90_PLUS).count
    if late90:
        out.append(
            _alert(
                AlertCode.OVERDUE_90_PLUS,
                AlertSeverity.CRITICAL,
                copy.ALERTS["overdue_90_plus"].format(count=late90),
                late90,
                AlertLink(href="/payments/ageing?bucket=90_plus"),
            )
        )
    for s in at_risk.items:
        if s.risk_level is not RiskLevel.BLOCKING:
            continue
        if sum(1 for a in out if a.code is AlertCode.SHIPMENT_BLOCKING) >= BLOCKING_ALERTS:
            break
        title = (
            copy.ALERTS["shipment_blocking"].format(ref=s.ref, reason=s.reason)
            if s.reason
            else copy.ALERTS["shipment_blocking_no_reason"].format(ref=s.ref)
        )
        out.append(
            _alert(
                AlertCode.SHIPMENT_BLOCKING,
                AlertSeverity.CRITICAL,
                title,
                1,
                AlertLink(href=f"/shipments/{s.id}", subject_type="shipment", subject_id=s.id),
            )
        )
    if proceeds.passed:
        out.append(
            _alert(
                AlertCode.PROCEEDS_DEADLINE_PASSED,
                AlertSeverity.CRITICAL,
                copy.ALERTS["proceeds_deadline_passed"].format(count=proceeds.passed),
                proceeds.passed,
                AlertLink(href="/payments/realisation"),
            )
        )
    if proceeds.near:
        out.append(
            _alert(
                AlertCode.PROCEEDS_DEADLINE_NEAR,
                AlertSeverity.WARNING,
                copy.ALERTS["proceeds_deadline_near"].format(
                    count=proceeds.near, days=proceeds.window_days
                ),
                proceeds.near,
                AlertLink(href="/payments/realisation"),
            )
        )
    other_overdue = overdue.count - late90
    if other_overdue:
        out.append(
            _alert(
                AlertCode.OVERDUE,
                AlertSeverity.WARNING,
                copy.ALERTS["overdue"].format(count=other_overdue),
                other_overdue,
                AlertLink(href="/payments/ageing"),
            )
        )
    if approvals.waiting_over_a_day:
        out.append(
            _alert(
                AlertCode.APPROVALS_WAITING,
                AlertSeverity.WARNING,
                copy.ALERTS["approvals_waiting"].format(count=approvals.waiting_over_a_day),
                approvals.waiting_over_a_day,
                AlertLink(href="/approvals"),
            )
        )
    if advances_on_closed:
        out.append(
            _alert(
                AlertCode.ADVANCE_ON_CLOSED_ORDER,
                AlertSeverity.WARNING,
                copy.ALERTS["advance_on_closed_order"].format(count=advances_on_closed),
                advances_on_closed,
                AlertLink(href="/payments/receipts"),
            )
        )
    if missing:
        out.append(
            _alert(
                AlertCode.FX_RATES_MISSING,
                AlertSeverity.WARNING,
                copy.ALERTS["fx_rates_missing"].format(base=base, currencies=", ".join(missing)),
                len(missing),
                AlertLink(href="/settings/fx-rates"),
            )
        )
    if unmatched:
        out.append(
            _alert(
                AlertCode.RECEIPTS_UNMATCHED,
                AlertSeverity.INFO,
                copy.ALERTS["receipts_unmatched"].format(count=unmatched),
                unmatched,
                AlertLink(href="/payments/receipts?status=unallocated"),
            )
        )
    rank = {s: n for n, s in enumerate(ALERT_SEVERITY_ORDER)}
    return sorted(out, key=lambda a: rank[a.severity])
