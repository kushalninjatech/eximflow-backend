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

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.core import clock, copy
from app.core.constants import TradeDirection
from app.core.money_constants import (
    ALERT_SEVERITY_ORDER,
    AlertCode,
    AlertSeverity,
    DashboardPeriod,
    ProceedsSource,
)
from app.core.payment_constants import BUCKET_ORDER, AgeingBucket, FxRateSource
from app.core.shipment_constants import RiskLevel
from app.core.tenancy import TenantContext
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.repositories.dashboard import (
    ApprovalStats,
    DashboardRepository,
    ProceedsInvoice,
    ProceedsRecord,
)
from app.repositories.payments import AgeingRow, PaymentLookups, PaymentRepositories
from app.schemas.dashboard import (
    Alert,
    AlertLink,
    ApprovalsBlock,
    CashBlock,
    OrderBook,
    OverdueBlock,
    OverdueBucket,
    OwnerDashboard,
    ProceedsBlock,
    ProceedsItem,
    ShipmentsAtRisk,
)
from app.schemas.money import CurrencyFigure, MoneyFigure
from app.schemas.operations import AtRiskShipment
from app.schemas.shipment import tracks_of
from app.services.money_support import rate_used
from app.services.payments.ageing import REPORT_RATE_MAX_AGE_DAYS, RateRow
from app.services.payments.realised_fx import BaseRate, table_rate, to_base
from app.services.payments_support import add_months, pack_for, tenant_today

EXPECTED_DAYS = 30
PROCEEDS_WINDOW_DAYS = 30
TOP = 10
BLOCKING_ALERTS = 5
# Upper bound on old open export invoices read to find proceeds deadlines (oldest first).
PROCEEDS_SCAN = 2000
PROCEEDS_RECORDS = 500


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
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._r = repos
        self._l = lookups
        self._visible = amounts_visible

    async def dashboard(self, period: DashboardPeriod) -> OwnerDashboard:
        now = clock.now()
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        base = tenant.base_currency if tenant is not None else "USD"
        zone = tenant.timezone if tenant is not None else "UTC"
        start = period_start(
            today, period, tenant.fiscal_year_start_month if tenant is not None else 1
        )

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
        proceeds, proceeds_applies = await self._proceeds(tenant, today)

        overdue_rows = [r for r in ageing if r.bucket != AgeingBucket.CURRENT.value]
        money_currencies = {
            *(r.currency for r in received),
            *(r.currency for r in expected),
            *(r.currency for r in overdue_rows),
            *(h.currency for h in held),
            *(r.currency for r in unmatched),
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

    async def _proceeds(
        self, tenant: Tenant | None, today: date
    ) -> tuple[list[ProceedsItem], bool]:
        """Export proceeds whose deadline passed or falls within the window, most urgent first."""
        scheme = pack_for(tenant).realisation_for(TradeDirection.EXPORT)
        months = (
            [p.months for p in scheme.periods]
            + ([scheme.deadline_months] if scheme.deadline_months else [])
            if scheme is not None
            else []
        )
        if scheme is None or not months:
            return [], False
        horizon = today + timedelta(days=PROCEEDS_WINDOW_DAYS)
        # No invoice issued after this can have a deadline inside the window (3 days of slack for
        # month ends).
        cutoff = add_months(horizon, -min(months)) + timedelta(days=3)
        items: list[ProceedsItem] = []
        for inv in await self._repo.proceeds_invoices(cutoff, limit=PROCEEDS_SCAN):
            period = scheme.deadline_months_for(inv.issue_date, inv.currency)
            if period is None:
                continue
            deadline = add_months(inv.issue_date, period)
            if deadline <= horizon:
                items.append(self._invoice_item(inv, deadline, today))
        for rec in await self._repo.proceeds_records(horizon, limit=PROCEEDS_RECORDS):
            items.append(self._record_item(rec, today))
        items.sort(key=lambda i: (i.deadline, i.invoice_ref or "", i.source.value))
        return items, True

    def _invoice_item(self, inv: ProceedsInvoice, deadline: date, today: date) -> ProceedsItem:
        return ProceedsItem(
            source=ProceedsSource.INVOICE,
            source_label=copy.PROCEEDS_SOURCE_LABELS[ProceedsSource.INVOICE.value],
            invoice_id=inv.id,
            invoice_ref=inv.ref,
            realisation_id=None,
            customer_name=inv.customer_name,
            shipment_id=inv.shipment_id,
            currency=inv.currency,
            amount=inv.outstanding if self._visible else None,
            deadline=deadline,
            days_left=(deadline - today).days,
            href=f"/payments/invoices/{inv.id}",
        )

    def _record_item(self, rec: ProceedsRecord, today: date) -> ProceedsItem:
        return ProceedsItem(
            source=ProceedsSource.REALISATION,
            source_label=copy.PROCEEDS_SOURCE_LABELS[ProceedsSource.REALISATION.value],
            invoice_id=rec.invoice_id,
            invoice_ref=rec.invoice_ref,
            realisation_id=rec.id,
            customer_name=rec.customer_name,
            shipment_id=rec.shipment_id,
            currency=rec.currency,
            amount=rec.amount if self._visible else None,
            deadline=rec.deadline,
            days_left=(rec.deadline - today).days,
            href="/payments/realisation",
        )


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
