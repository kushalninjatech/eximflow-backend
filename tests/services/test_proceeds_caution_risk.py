"""#885: `caution_risk`, the rule behind the `proceeds_caution_risk` alert (pure, hermetic).

Two pack limits on `CautionRule`: the caution list (`after_days_overdue`) and the regulator's
restriction on further exports (`restriction_after_months`). A warning within 30 days of a limit,
critical past it (or in the `caution` band); the more severe wins, a tie goes to the caution list."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.core.alert_constants import PROCEEDS_NEAR_DAYS
from app.core.export_proceeds_constants import CautionRiskReason, ProceedsBand
from app.core.money_constants import AlertSeverity
from app.packs.base import CautionRule, add_months
from app.services.export_proceeds_rules import CautionRisk, band_for, caution_risk

DUE = date(2025, 12, 20)
LIMIT = add_months(DUE, 12)  # 2026-12-20
SRC = ("https://example.test/regulation",)
RESTRICTION = CautionRule(
    label="Caution list",
    after_days_overdue=None,
    sources=SRC,
    restriction_after_months=12,
    restriction_label="Further exports only against advance payment",
)
CAUTION_90 = CautionRule(label="Caution list", after_days_overdue=90, sources=SRC)
BOTH = CautionRule(
    label="Caution list",
    after_days_overdue=90,
    sources=SRC,
    restriction_after_months=3,
    restriction_label="Further exports only against advance payment",
)
NEITHER = CautionRule(label="Caution list", after_days_overdue=None, sources=SRC)


def risk(
    today: date,
    caution: CautionRule | None,
    *,
    due: date | None = DUE,
    open_: bool = True,
    owed: bool = True,
) -> CautionRisk | None:
    days_left = (due - today).days if due is not None else None
    return caution_risk(
        due_date=due,
        days_left=days_left,
        band=band_for(days_left, caution),
        caution=caution,
        today=today,
        open_=open_,
        owed=owed,
    )


def test_caution_band_is_critical() -> None:
    today = DUE + timedelta(days=91)
    assert band_for((DUE - today).days, CAUTION_90) is ProceedsBand.CAUTION
    assert risk(today, CAUTION_90) == CautionRisk(
        AlertSeverity.CRITICAL, CautionRiskReason.CAUTION_LIST, DUE + timedelta(days=90)
    )


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        pytest.param(add_months(DUE, 11) - timedelta(days=31), None, id="d_plus_11m_minus_31"),
        pytest.param(LIMIT - timedelta(days=31), None, id="minus_31"),
        pytest.param(LIMIT - timedelta(days=30), AlertSeverity.WARNING, id="minus_30"),
        pytest.param(LIMIT - timedelta(days=9), AlertSeverity.WARNING, id="minus_9"),
        pytest.param(LIMIT, AlertSeverity.WARNING, id="limit_day"),
        pytest.param(LIMIT + timedelta(days=1), AlertSeverity.CRITICAL, id="plus_1"),
        pytest.param(LIMIT + timedelta(days=400), AlertSeverity.CRITICAL, id="long_past"),
    ],
)
def test_restriction_boundaries(today: date, expected: AlertSeverity | None) -> None:
    assert date(2026, 12, 20) == LIMIT
    found = risk(today, RESTRICTION)
    if expected is None:
        assert found is None
        return
    assert found == CautionRisk(expected, CautionRiskReason.RESTRICTION, LIMIT)


def test_restriction_counts_from_an_extended_due_date() -> None:
    # The row's due date already holds an approved extension: the limit moves with it.
    extended = date(2026, 9, 30)
    assert risk(date(2026, 12, 11), RESTRICTION, due=extended) is None
    found = risk(date(2027, 9, 30), RESTRICTION, due=extended)
    assert found is not None
    assert (found.severity, found.limit_on) == (AlertSeverity.WARNING, date(2027, 9, 30))


def test_restriction_clamps_the_month_end() -> None:
    found = risk(date(2025, 2, 28), RESTRICTION, due=date(2024, 2, 29))
    assert found is not None
    assert found.limit_on == date(2025, 2, 28)


def test_near_caution_threshold_warns() -> None:
    limit = DUE + timedelta(days=90)
    # Overdue by 60: 30 days before the caution list -> warning.
    assert risk(DUE + timedelta(days=60), CAUTION_90) == CautionRisk(
        AlertSeverity.WARNING, CautionRiskReason.CAUTION_LIST, limit
    )
    # Overdue by 90 (the threshold day itself, still `overdue`) -> warning.
    on_day = risk(DUE + timedelta(days=90), CAUTION_90)
    assert on_day is not None
    assert on_day.severity is AlertSeverity.WARNING
    # Overdue by 59: 31 days before -> none; due soon -> none.
    assert risk(DUE + timedelta(days=59), CAUTION_90) is None
    assert risk(DUE - timedelta(days=5), CAUTION_90) is None
    assert PROCEEDS_NEAR_DAYS == 30


@pytest.mark.parametrize(
    ("kwargs", "caution"),
    [
        pytest.param({"open_": False}, RESTRICTION, id="closed"),
        pytest.param({"owed": False}, RESTRICTION, id="nothing_outstanding"),
        pytest.param({"due": None}, RESTRICTION, id="no_due_date"),
        pytest.param({}, NEITHER, id="pack_with_neither_limit"),
        pytest.param({}, None, id="pack_without_caution_rule"),
    ],
)
def test_no_risk_cases(kwargs: dict[str, object], caution: CautionRule | None) -> None:
    # Well past both limits, so only the case itself keeps the alert away.
    today = LIMIT + timedelta(days=200)
    assert risk(today, caution, **kwargs) is None  # type: ignore[arg-type]


def test_critical_wins() -> None:
    restriction_limit = add_months(DUE, 3)  # 2026-03-20
    caution_limit = DUE + timedelta(days=90)  # 2026-03-20 as well
    assert restriction_limit == caution_limit
    # Both warnings (10 days before both limits): tie -> caution list.
    tie = risk(caution_limit - timedelta(days=10), BOTH)
    assert tie == CautionRisk(AlertSeverity.WARNING, CautionRiskReason.CAUTION_LIST, caution_limit)
    # Both critical: tie -> caution list.
    both = risk(caution_limit + timedelta(days=5), BOTH)
    assert both == CautionRisk(
        AlertSeverity.CRITICAL, CautionRiskReason.CAUTION_LIST, caution_limit
    )
    # Restriction critical, caution list only a warning: the restriction wins.
    early = CautionRule(
        label="Caution list",
        after_days_overdue=120,
        sources=SRC,
        restriction_after_months=3,
        restriction_label="Further exports only against advance payment",
    )
    today = DUE + timedelta(days=100)  # restriction passed on 2026-03-20; caution list in 20 days
    assert risk(today, early) == CautionRisk(
        AlertSeverity.CRITICAL, CautionRiskReason.RESTRICTION, restriction_limit
    )
    # Caution band (critical) while the restriction is only near: the caution list wins.
    late = CautionRule(
        label="Caution list",
        after_days_overdue=30,
        sources=SRC,
        restriction_after_months=2,
        restriction_label="Further exports only against advance payment",
    )
    today = DUE + timedelta(days=40)  # caution list passed; restriction (2026-02-20) in 22 days
    assert risk(today, late) == CautionRisk(
        AlertSeverity.CRITICAL, CautionRiskReason.CAUTION_LIST, DUE + timedelta(days=30)
    )


def test_amount_text_lists_every_currency_with_outstanding() -> None:
    from datetime import UTC, datetime
    from decimal import Decimal

    from app.core.access_policy import AccessPolicy
    from app.core.constants import Role
    from app.services.alerts.registry import AlertContext
    from app.services.alerts.sources.proceeds_caution import _amount_text, countdown_href

    def ctx(visible: bool) -> AlertContext:
        return AlertContext(
            today=date(2026, 12, 11),
            now=datetime(2026, 12, 11, tzinfo=UTC),
            base_currency="INR",
            amounts_visible=visible,
            tenant=None,
            policy=AccessPolicy.for_role(Role.FINANCE),
            user_id=None,
        )

    owed = [("USD", Decimal("7400")), ("EUR", Decimal("1200.5"))]
    assert _amount_text(ctx(True), owed) == "USD 7,400.00 and EUR 1,200.50"
    assert _amount_text(ctx(False), owed) == "an amount in USD and an amount in EUR"
    assert countdown_href("abc") == "/payments/realisation/countdown?declaration_id=abc"
