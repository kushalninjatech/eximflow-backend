"""Numbering series guessed from printed document numbers (#689). Pure, synthetic numbers."""

from __future__ import annotations

from app.core.constants import NumberingReset
from app.services.onboarding.numbering_guess import Guess, fits, guess


def test_fy_template() -> None:
    found = guess(["EXP/25-26/118", "EXP/25-26/119", "EXP/25-26/121", "EXP/24-25/402"])
    assert found == Guess("EXP/{fy}/{seq:3}", NumberingReset.FISCAL_YEAR, 122)


def test_calendar_year_and_plain_prefix() -> None:
    assert guess(["INV-2025-0007", "INV-2025-0008", "INV-2025-0010"]) == Guess(
        "INV-{yyyy}-{seq:4}", NumberingReset.CALENDAR_YEAR, 11
    )
    assert guess(["EXP-0418", "EXP-0419", "EXP-0420"]) == Guess(
        "EXP-{seq:4}", NumberingReset.NEVER, 421
    )


def test_suffix_and_duplicates() -> None:
    assert guess(["A/7/X", "A/8/X", "A/9/X", "A/9/X"]) == Guess(
        "A/{seq:1}/X", NumberingReset.NEVER, 10
    )
    # The same number twice is one number.
    assert guess(["EXP-0001", "EXP-0001", "EXP-0002"]) is None


def test_too_few_or_mixed() -> None:
    assert guess(["EXP/25-26/118", "EXP/25-26/119"]) is None
    assert guess(["EXP/25-26/118", "INV-7", "X9"]) is None
    assert guess([]) is None
    assert guess(["no digits", "none here", "still none"]) is None
    # Two shapes with three numbers each: nothing is safe to propose.
    assert guess(["A-001", "A-002", "A-003", "B/001", "B/002", "B/003"]) is None


def test_majority_shape_wins_over_stray_numbers() -> None:
    found = guess(["EXP-0001", "EXP-0002", "EXP-0003", "TEMP"])
    assert found is not None
    assert found.template == "EXP-{seq:4}"


def test_non_consecutive_period_stays_literal() -> None:
    # "25-30" is not a fiscal year: the digits stay text, so each number is its own shape.
    assert guess(["P/25-30/1", "P/25-31/1", "P/25-32/1"]) is None


def test_braces_and_huge_runs_are_refused() -> None:
    assert guess(["A{1}", "A{2}", "A{3}"]) is None
    assert guess(["A-1234567890", "A-1234567891", "A-1234567892"]) is None


def test_fits() -> None:
    assert fits("EXP/{fy}/{seq:3}", "EXP/24-25/402")
    assert not fits("EXP/{fy}/{seq:3}", "INV/24-25/402")


def test_two_digit_years_order_across_the_century() -> None:
    found = guess(["EXP/99-00/5", "EXP/00-01/1", "EXP/00-01/2", "EXP/00-01/3"])
    assert found is not None
    assert found.next_value == 4  # 00-01 is later than 99-00
    found = guess(["EXP/98-99/7", "EXP/99-00/8", "EXP/99-00/9", "EXP/99-00/10"])
    assert found is not None
    assert found.next_value == 11
