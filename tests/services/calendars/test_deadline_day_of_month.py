"""A deadline on a fixed day of the month the period ends in (#512): "by the 25th of the month
after the supply". All data is synthetic."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.packs.facts import (
    Deadline,
    Destination,
    EvidenceRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    verified,
)
from app.packs.registry import get_pack
from app.services.calendars import calendar_for, due_date
from app.services.invoice_tax.selection import Option
from app.services.invoice_tax.service import option_read
from app.services.pack_facts import pack_facts, tax_treatment

PL = calendar_for("PL", date(2026, 1, 1))
SOURCE = "https://example.test/synthetic-vat-act"
RULE = "Proof in hand before the return for the period is due (the 25th of the month after)"


def fixed_day(day_of_month: int, months: int = 1) -> Deadline:
    return Deadline(
        start=StartEvent.TIME_OF_SUPPLY, months=months, day_of_month=day_of_month, rule=RULE
    )


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        (date(2026, 12, 5), date(2027, 1, 25)),
        (date(2026, 12, 31), date(2027, 1, 25)),
        (date(2027, 1, 31), date(2027, 2, 25)),
    ],
)
def test_ac1_fixed_day_of_following_month(start: date, expected: date) -> None:
    assert due_date(fixed_day(25), start, PL) == expected


def test_ac1_example_two_months() -> None:
    assert due_date(fixed_day(15, months=2), date(2026, 12, 20), PL) == date(2027, 2, 15)


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        (date(2027, 1, 15), date(2027, 2, 28)),
        (date(2028, 1, 15), date(2028, 2, 29)),  # leap year
    ],
)
def test_ac2_clamped_to_month_end(start: date, expected: date) -> None:
    assert due_date(fixed_day(31), start, PL) == expected


def test_ac2_a_fixed_day_is_not_rolled_over_a_holiday() -> None:
    # 2027-04-25 is a Sunday: the fixed day stays (packs that roll forward say so in `rule`).
    assert date(2027, 4, 25).weekday() == 6
    assert due_date(fixed_day(25), date(2027, 3, 1), PL) == date(2027, 4, 25)


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"months": 1, "day_of_month": 0}, "1 to 31"),
        ({"months": 1, "day_of_month": 32}, "1 to 31"),
        ({"days": 30, "day_of_month": 25}, "needs a deadline in months"),
        ({"months": 1, "day_of_month": 25, "end_of_month": True}, "not both"),
    ],
)
def test_ac3_invalid_day_of_month(values: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        Deadline(start=StartEvent.TIME_OF_SUPPLY, rule=RULE, **values)


def _treatment(deadline: Deadline) -> TaxTreatment:
    return TaxTreatment(
        code="SYN_EXPORT_ZERO",
        name="Synthetic export, zero-rated",
        applies_when="Goods leave the country",
        legal_basis="Synthetic VAT Act art. 41",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=EvidenceRule(
            documents=("EXPORT_DECL",), deadline=deadline, provenance=verified(SOURCE)
        ),
        provenance=verified(SOURCE),
    )


def test_ac5_reads_carry_day_of_month() -> None:
    today = date(2026, 12, 5)
    treatment = _treatment(fixed_day(25))

    # GET /country-packs/{code}: the pack's deadline read.
    pack_read = tax_treatment(treatment, today)
    assert pack_read.evidence is not None
    assert pack_read.evidence.deadline is not None
    assert pack_read.evidence.deadline.day_of_month == 25
    assert pack_read.evidence.deadline.model_dump()["months"] == 1

    # GET /invoices/{invoice_id}/tax-treatments: the option's evidence.
    option = option_read(Option(treatment=treatment, why_not=None))
    assert option.evidence is not None
    assert option.evidence.day_of_month == 25
    assert option.evidence.due == "P1M"
    assert option.evidence.end_of_month is False

    # Deadlines without a fixed day read null.
    plain = _treatment(Deadline(start=StartEvent.EXPORT, months=3, rule="Within three months"))
    plain_read = tax_treatment(plain, today).evidence
    assert plain_read is not None
    assert plain_read.deadline is not None
    assert "day_of_month" in plain_read.deadline.model_dump()
    assert plain_read.deadline.day_of_month is None
    plain_option = option_read(Option(treatment=plain, why_not=None)).evidence
    assert plain_option is not None
    assert "day_of_month" in plain_option.model_dump()
    assert plain_option.day_of_month is None


@pytest.mark.parametrize("code", ["PL", "DE", "IN"])
def test_ac5_real_packs_read_day_of_month_null(code: str) -> None:
    facts = pack_facts(get_pack(code), date(2026, 12, 5))
    deadlines = [
        t.evidence.deadline
        for t in facts.tax_treatments
        if t.evidence is not None and t.evidence.deadline is not None
    ]
    for d in deadlines:
        assert d.day_of_month is None
