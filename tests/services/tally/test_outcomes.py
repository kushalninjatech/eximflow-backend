"""Bridge outcomes and Tally's errors in readable words (ADR 0116)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.tally_constants import ItemOutcome, SyncKind, TallySyncStatus
from app.services.tally.outcomes import MAX_ATTEMPTS, lease_expired, read_rejection, transition

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def go(outcome: ItemOutcome, attempts: int = 1, **kw: object) -> object:
    params: dict[str, object] = {
        "kind": SyncKind.SALES_VOUCHER,
        "ref": "INV/26-27/0001",
        "attempts": attempts,
        "now": NOW,
        "line_errors": [],
        "message": None,
        "counters": None,
        "rand": lambda: 0.0,
    }
    params.update(kw)
    return transition(outcome, **params)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "outcome",
    [ItemOutcome.CREATED, ItemOutcome.ALTERED, ItemOutcome.CANCELLED, ItemOutcome.EXPORTED],
)
def test_success_is_final(outcome: ItemOutcome) -> None:
    t = go(outcome, counters={"created": 1})
    assert t.status is TallySyncStatus.SUCCEEDED  # type: ignore[attr-defined]
    assert t.error_code is None  # type: ignore[attr-defined]
    assert t.detail == {"counters": {"created": 1}}  # type: ignore[attr-defined]


def test_documented_totals_error_is_read() -> None:
    line = "Voucher totals do not match! Dr: 20,394.00 Dr Cr: 20,395.00 Cr Diff: 1.00 Cr         "
    t = go(ItemOutcome.REJECTED, line_errors=[line])
    assert t.status is TallySyncStatus.FAILED  # type: ignore[attr-defined]
    assert t.error_code == "totals_mismatch"  # type: ignore[attr-defined]
    assert "Dr: 20,394.00 Dr Cr: 20,395.00 Cr Diff: 1.00 Cr" in t.error_message  # type: ignore[attr-defined]
    assert t.detail["line_errors"] == [  # type: ignore[attr-defined]
        "Voucher totals do not match! Dr: 20,394.00 Dr Cr: 20,395.00 Cr Diff: 1.00 Cr"
    ]


@pytest.mark.parametrize(
    ("line", "code", "fragment"),
    [
        (
            "Ledger 'Export Sales' does not exist!",
            "ledger_missing",
            "no ledger named “Export Sales”",
        ),
        ("Ledger “Rhein Chemie” does not exist", "ledger_missing", "“Rhein Chemie”"),
        (
            "Voucher Type 'EximFlow Sales' does not exist",
            "voucher_type_missing",
            "“EximFlow Sales”",
        ),
        ("Rhein Chemie already exists", "duplicate_ledger", "already exists in Tally"),
        ("Could not find Company", "company_not_open", "isn't open in Tally"),
        ("DESC not found", "tally_rejected", "Tally refused this: DESC not found"),
    ],
)
def test_known_tally_errors(line: str, code: str, fragment: str) -> None:
    reading = read_rejection([line], None)
    assert reading.code == code
    assert fragment in reading.message


def test_unrecognised_errors_keep_tally_s_words_and_message_fallback() -> None:
    assert read_rejection([], "Exception: something odd").message == (
        "Tally refused this: Exception: something odd"
    )
    assert read_rejection([], None).message == "Tally refused this: no reason given"
    long = "x" * 1000
    assert len(read_rejection([long], None).message) < 400


def test_unreachable_backs_off_then_fails() -> None:
    first = go(ItemOutcome.UNREACHABLE, attempts=1)
    assert first.status is TallySyncStatus.PENDING  # type: ignore[attr-defined]
    assert first.next_attempt_at == NOW + timedelta(seconds=15)  # type: ignore[attr-defined]
    third = go(ItemOutcome.UNREACHABLE, attempts=3)
    assert third.next_attempt_at == NOW + timedelta(seconds=60)  # type: ignore[attr-defined]
    last = go(ItemOutcome.UNREACHABLE, attempts=MAX_ATTEMPTS)
    assert last.status is TallySyncStatus.FAILED  # type: ignore[attr-defined]
    assert last.error_code == "tally_unreachable"  # type: ignore[attr-defined]
    assert "after 8 tries" in last.error_message  # type: ignore[attr-defined]


def test_in_doubt_needs_a_person() -> None:
    t = go(ItemOutcome.IN_DOUBT, kind=SyncKind.RECEIPT_VOUCHER, ref="INV/1/R1")
    assert t.status is TallySyncStatus.NEEDS_ATTENTION  # type: ignore[attr-defined]
    assert t.error_code == "in_doubt"  # type: ignore[attr-defined]
    assert "receipt voucher INV/1/R1" in t.error_message  # type: ignore[attr-defined]


def test_lease_expiry() -> None:
    assert lease_expired(1, NOW).status is TallySyncStatus.PENDING
    expired = lease_expired(MAX_ATTEMPTS, NOW)
    assert expired.status is TallySyncStatus.FAILED
    assert expired.error_code == "lease_expired"
