"""Hermetic tests for ADR 0121-0123 helpers: the statement builder, the dashboard's period and
figures, advance and receipt statuses, payments-out transitions and the request schemas."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.money_constants import (
    AdvanceStatus,
    AlertCode,
    AlertSeverity,
    DashboardPeriod,
    FxRateBasis,
    OutgoingPaymentStatus,
    OutgoingPaymentTransition,
    StatementLineKind,
)
from app.core.payment_constants import AgeingBucket, PaymentStatus
from app.core.shipment_constants import RiskLevel, ShipmentPhase
from app.models.money import OrderAdvance
from app.models.payments import PaymentReceived
from app.schemas.advances import AdvanceApply
from app.schemas.dashboard import (
    ApprovalsBlock,
    OverdueBlock,
    OverdueBucket,
    ProceedsBlock,
    ShipmentsAtRisk,
)
from app.schemas.money import (
    AdvanceHold,
    MoneyFigure,
    OutgoingPaymentCreate,
    OutgoingPaymentTransitionRequest,
    OutgoingPaymentUpdate,
)
from app.schemas.operations import AtRiskShipment
from app.schemas.payments import PaymentCreate
from app.services.money_support import advance_read, advance_status, payment_status
from app.services.outgoing_payment_service import transition_allowed
from app.services.owner_dashboard_service import Amount, _alerts, _Figures, period_start
from app.services.payments.realised_fx import BaseRate
from app.services.statement_service import Entry, build

D = Decimal
K = StatementLineKind
SINCE = datetime(2026, 11, 1, tzinfo=UTC)


# ---------------------------------------------------------------- statement builder


def entry(on: str, currency: str, kind: K, debit: str = "0", credit: str = "0") -> Entry:
    return Entry(date.fromisoformat(on), currency, kind, kind.value, None, D(debit), D(credit))


def test_statement_runs_a_balance_per_currency_in_date_order() -> None:
    entries = [
        entry("2026-11-10", "USD", K.INVOICE, debit="10000"),
        entry("2026-10-01", "USD", K.ADVANCE_RECEIVED, credit="3000"),
        entry("2026-11-10", "USD", K.ADVANCE_APPLIED, debit="3000", credit="3000"),
        entry("2026-11-20", "USD", K.RECEIPT, credit="4000"),
        entry("2026-11-20", "EUR", K.UNMATCHED_RECEIPT, credit="50"),
    ]
    (eur, usd) = build(entries, date_from=None, currency=None)
    assert eur.currency == "EUR"
    assert eur.closing_balance == D("-50")
    assert [line.kind for line in usd.lines] == [
        K.ADVANCE_RECEIVED,
        K.INVOICE,
        K.ADVANCE_APPLIED,
        K.RECEIPT,
    ]
    assert [line.balance for line in usd.lines] == [D(-3000), D(7000), D(7000), D(3000)]
    assert (usd.opening_balance, usd.debits, usd.credits, usd.closing_balance) == (
        D(0),
        D(13000),
        D(10000),
        D(3000),
    )


def test_statement_opens_with_everything_before_the_start_date() -> None:
    entries = [
        entry("2026-09-01", "USD", K.INVOICE, debit="500"),
        entry("2026-09-15", "USD", K.CREDIT_NOTE, credit="100"),
        entry("2026-10-02", "USD", K.DEBIT_NOTE, debit="25"),
    ]
    (usd,) = build(entries, date_from=date(2026, 10, 1), currency=None)
    assert usd.opening_balance == D(400)
    assert [line.balance for line in usd.lines] == [D(425)]
    assert usd.closing_balance == D(425)


def test_statement_keeps_only_the_currency_asked_for() -> None:
    entries = [
        entry("2026-11-01", "USD", K.INVOICE, debit="1"),
        entry("2026-11-01", "EUR", K.INVOICE, debit="2"),
    ]
    assert [c.currency for c in build(entries, date_from=None, currency="EUR")] == ["EUR"]
    assert build([], date_from=None, currency=None) == []


# ---------------------------------------------------------------- dashboard


@pytest.mark.parametrize(
    ("today", "period", "fy_start", "expected"),
    [
        ("2026-12-02", DashboardPeriod.MONTH, 4, "2026-12-01"),
        ("2026-12-02", DashboardPeriod.QUARTER, 4, "2026-10-01"),
        ("2026-12-02", DashboardPeriod.QUARTER, 1, "2026-10-01"),
        ("2027-02-10", DashboardPeriod.QUARTER, 4, "2027-01-01"),
        ("2026-05-31", DashboardPeriod.QUARTER, 2, "2026-05-01"),
        ("2026-12-02", DashboardPeriod.YEAR, 4, "2026-04-01"),
        ("2027-03-31", DashboardPeriod.YEAR, 4, "2026-04-01"),
        ("2026-04-01", DashboardPeriod.YEAR, 4, "2026-04-01"),
        ("2026-12-02", DashboardPeriod.YEAR, 1, "2026-01-01"),
        ("2026-06-30", DashboardPeriod.YEAR, 7, "2025-07-01"),
    ],
)
def test_period_starts_follow_the_fiscal_year(
    today: str, period: DashboardPeriod, fy_start: int, expected: str
) -> None:
    assert period_start(date.fromisoformat(today), period, fy_start) == date.fromisoformat(expected)


def _rate(currency: str, value: str) -> BaseRate:
    return BaseRate(currency, "INR", D(value), date(2026, 12, 1), FxRateBasis.RATE_TABLE)


def test_figures_convert_each_currency_once_and_name_missing_rates() -> None:
    figures = _Figures("INR", {"USD": _rate("USD", "84.1234")})
    made = figures.make(
        [
            Amount("USD", D("100.00"), 1),
            Amount("USD", D("0.01"), 1),
            Amount("INR", D("500.00"), 2),
        ]
    )
    assert [(a.currency, a.amount, a.count) for a in made.amounts] == [
        ("INR", D("500.00"), 2),
        ("USD", D("100.01"), 2),
    ]
    # 100.01 x 84.1234 = 8413.181234 -> 8413.18, plus INR 500.00.
    assert made.base == D("8913.18")
    missing = figures.make([Amount("EUR", D("1"), 1), Amount("INR", D("1"), 1)])
    assert (missing.base, missing.missing_rates) == (None, ["EUR"])
    hidden = figures.hidden([Amount("USD", D("5"), 3)])
    assert hidden == MoneyFigure(amounts=[hidden.amounts[0]], base=None, missing_rates=[])
    assert (hidden.amounts[0].amount, hidden.amounts[0].count) == (None, 3)


def _empty_figure() -> MoneyFigure:
    return MoneyFigure(amounts=[], base=None)


def _overdue(late90: int, other: int) -> OverdueBlock:
    buckets = [
        OverdueBucket(bucket=b, label=b.value, count=0, figure=_empty_figure())
        for b in (AgeingBucket.D1_30, AgeingBucket.D31_60, AgeingBucket.D61_90)
    ]
    buckets[0] = OverdueBucket(
        bucket=AgeingBucket.D1_30, label="1-30", count=other, figure=_empty_figure()
    )
    buckets.append(
        OverdueBucket(
            bucket=AgeingBucket.D90_PLUS, label="90+", count=late90, figure=_empty_figure()
        )
    )
    return OverdueBlock(count=late90 + other, total=_empty_figure(), buckets=buckets)


def _shipment(level: RiskLevel, reason: str | None) -> AtRiskShipment:
    return AtRiskShipment.model_validate(
        {
            "id": uuid.uuid4(),
            "ref": "EXP-0001",
            "phase": ShipmentPhase.PRE_SHIPMENT,
            "tracks": {
                t: {"state": state, "label": "x", "since": SINCE, "complete": False}
                for t, state in (
                    ("ops", "planning"),
                    ("documents", "not_started"),
                    ("money", "not_invoiced"),
                    ("regulatory", "not_started"),
                )
            },
            "risk_level": level,
            "risk_label": level.value,
            "reason": reason,
            "etd": None,
        }
    )


def test_alerts_are_ranked_critical_first_with_links() -> None:
    blocking = _shipment(RiskLevel.BLOCKING, "Cut-off missed")
    alerts = _alerts(
        overdue=_overdue(late90=2, other=3),
        at_risk=ShipmentsAtRisk(
            count=2, blocking=1, watch=1, items=[blocking, _shipment(RiskLevel.WATCH, None)]
        ),
        proceeds=ProceedsBlock(applies=True, window_days=30, passed=1, near=2, items=[]),
        approvals=ApprovalsBlock(
            count=4, oldest_at=datetime(2026, 11, 1, tzinfo=UTC), waiting_over_a_day=4
        ),
        missing=["EUR"],
        base="INR",
        unmatched=5,
        advances_on_closed=1,
    )
    codes = [a.code for a in alerts]
    assert codes == [
        AlertCode.OVERDUE_90_PLUS,
        AlertCode.SHIPMENT_BLOCKING,
        AlertCode.PROCEEDS_DEADLINE_PASSED,
        AlertCode.PROCEEDS_DEADLINE_NEAR,
        AlertCode.OVERDUE,
        AlertCode.APPROVALS_WAITING,
        AlertCode.ADVANCE_ON_CLOSED_ORDER,
        AlertCode.FX_RATES_MISSING,
        AlertCode.RECEIPTS_UNMATCHED,
    ]
    severities = [a.severity for a in alerts]
    assert severities == sorted(severities, key=list(AlertSeverity).index)
    ship = alerts[1]
    assert (ship.title, ship.link.href, ship.link.subject_type) == (
        "EXP-0001: Cut-off missed",
        f"/shipments/{blocking.id}",
        "shipment",
    )
    assert alerts[4].count == 3  # overdue less than 90 days
    assert "EUR" in alerts[7].title
    assert "INR" in alerts[7].title


def test_no_alerts_when_all_is_well() -> None:
    alerts = _alerts(
        overdue=_overdue(0, 0),
        at_risk=ShipmentsAtRisk(count=0, blocking=0, watch=0, items=[]),
        proceeds=ProceedsBlock(applies=False, window_days=30, passed=0, near=0, items=[]),
        approvals=ApprovalsBlock(count=1, oldest_at=None, waiting_over_a_day=0),
        missing=[],
        base="INR",
        unmatched=0,
        advances_on_closed=0,
    )
    assert alerts == []


# ---------------------------------------------------------------- statuses and reads


def _advance(amount: str, applied: str, status: AdvanceStatus) -> OrderAdvance:
    return OrderAdvance(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        payment_id=uuid.uuid4(),
        sales_order_id=uuid.uuid4(),
        customer_id=uuid.uuid4(),
        currency="USD",
        amount=D(amount),
        applied_amount=D(applied),
        received_on=date(2026, 11, 1),
        status=status.value,
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        version=1,
    )


@pytest.mark.parametrize(
    ("amount", "applied", "before", "after"),
    [
        ("100", "0", AdvanceStatus.APPLIED, AdvanceStatus.HELD),
        ("100", "40", AdvanceStatus.HELD, AdvanceStatus.PARTIALLY_APPLIED),
        ("100", "100", AdvanceStatus.PARTIALLY_APPLIED, AdvanceStatus.APPLIED),
        ("100", "0", AdvanceStatus.RELEASED, AdvanceStatus.RELEASED),
    ],
)
def test_advance_status_follows_its_balance(
    amount: str, applied: str, before: AdvanceStatus, after: AdvanceStatus
) -> None:
    assert advance_status(_advance(amount, applied, before)) is after


@pytest.mark.parametrize(
    ("allocated", "status"),
    [
        ("0", PaymentStatus.UNALLOCATED),
        ("10", PaymentStatus.PARTIALLY_ALLOCATED),
        ("100", PaymentStatus.ALLOCATED),
    ],
)
def test_payment_status_follows_what_is_assigned(allocated: str, status: PaymentStatus) -> None:
    p = PaymentReceived(amount=D(100), allocated_amount=D(allocated))
    assert payment_status(p) is status


def test_advance_read_hides_amounts_without_finance_access() -> None:
    a = _advance("100", "40", AdvanceStatus.PARTIALLY_APPLIED)
    kw: dict[str, Any] = {"order_refs": {a.sales_order_id: "SO/1"}, "names": {}, "invoice_refs": {}}
    shown = advance_read(a, visible=True, **kw)
    hidden = advance_read(a, visible=False, **kw)
    assert (shown.amount, shown.applied_amount, shown.remaining_amount) == (
        D(100),
        D(40),
        D(60),
    )
    assert (hidden.amount, hidden.applied_amount, hidden.remaining_amount) == (None, None, None)
    assert hidden.sales_order_ref == "SO/1"
    released = advance_read(_advance("100", "0", AdvanceStatus.RELEASED), visible=True, **kw)
    assert released.remaining_amount == D(0)


@pytest.mark.parametrize(
    ("status", "to", "allowed"),
    [
        (OutgoingPaymentStatus.DRAFTED, OutgoingPaymentTransition.RECORDED, True),
        (OutgoingPaymentStatus.DRAFTED, OutgoingPaymentTransition.CANCELLED, True),
        (OutgoingPaymentStatus.RECORDED, OutgoingPaymentTransition.CANCELLED, True),
        (OutgoingPaymentStatus.RECORDED, OutgoingPaymentTransition.RECORDED, False),
        (OutgoingPaymentStatus.CANCELLED, OutgoingPaymentTransition.RECORDED, False),
        (OutgoingPaymentStatus.CANCELLED, OutgoingPaymentTransition.CANCELLED, False),
    ],
)
def test_outgoing_payment_moves(
    status: OutgoingPaymentStatus, to: OutgoingPaymentTransition, allowed: bool
) -> None:
    assert transition_allowed(status, to) is allowed


# ---------------------------------------------------------------- request schemas


def test_amounts_are_strings_never_floats() -> None:
    with pytest.raises(ValidationError):
        AdvanceHold.model_validate({"sales_order_id": str(uuid.uuid4()), "amount": 100.5})
    with pytest.raises(ValidationError):
        AdvanceHold.model_validate({"sales_order_id": str(uuid.uuid4()), "amount": "0"})
    ok = AdvanceHold.model_validate({"sales_order_id": str(uuid.uuid4()), "amount": "100.50"})
    assert ok.amount == D("100.50")


def test_an_advance_is_applied_once_per_invoice() -> None:
    invoice = str(uuid.uuid4())
    with pytest.raises(ValidationError, match="once"):
        AdvanceApply.model_validate(
            {
                "lines": [
                    {"invoice_id": invoice, "amount": "1"},
                    {"invoice_id": invoice, "amount": "2"},
                ]
            }
        )
    with pytest.raises(ValidationError):
        AdvanceApply.model_validate({"lines": []})


def test_a_proforma_goes_with_its_order_on_a_receipt() -> None:
    body = {"amount": "10", "currency": "usd", "value_date": "2026-12-01"}
    with pytest.raises(ValidationError, match="sales_order_id"):
        PaymentCreate.model_validate({**body, "proforma_invoice_id": str(uuid.uuid4())})
    made = PaymentCreate.model_validate({**body, "sales_order_id": str(uuid.uuid4())})
    assert made.currency == "USD"


def test_cancelling_a_payment_out_needs_a_reason() -> None:
    with pytest.raises(ValidationError, match="reason"):
        OutgoingPaymentTransitionRequest.model_validate({"to": "cancelled"})
    assert OutgoingPaymentTransitionRequest.model_validate({"to": "recorded"}).reason is None


def test_a_payment_outs_required_fields_cannot_be_cleared() -> None:
    with pytest.raises(ValidationError, match="amount"):
        OutgoingPaymentUpdate.model_validate({"amount": None})
    cleared = OutgoingPaymentUpdate.model_validate({"bank_reference": None, "notes": None})
    assert cleared.model_fields_set == {"bank_reference", "notes"}


def test_payment_out_rejects_unknown_fields_and_floats() -> None:
    body = {
        "payee_party_id": str(uuid.uuid4()),
        "amount": "10",
        "currency": "EUR",
        "payment_date": "2026-12-01",
    }
    assert OutgoingPaymentCreate.model_validate(body).record is False
    with pytest.raises(ValidationError):
        OutgoingPaymentCreate.model_validate({**body, "amount": 10.0})
    with pytest.raises(ValidationError):
        OutgoingPaymentCreate.model_validate({**body, "status": "recorded"})
