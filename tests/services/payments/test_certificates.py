"""Matching an imported certificate to open realisation records (ADR 0104 §5): references,
currency, exact sums to the minor unit, subsets, ambiguity."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.payment_constants import CertificateMatch
from app.services.payments.certificates import (
    MAX_SUBSET_CANDIDATES,
    Candidate,
    CertificateFacts,
    match_certificate,
    names_it,
    normalise_ref,
)

D = Decimal
DAY = date(2026, 6, 20)


def cert(
    amount: str, *, sb: str | None = "7800001", bill: str | None = None, **kw: object
) -> CertificateFacts:
    values: dict[str, object] = {
        "currency": "USD",
        "amount": D(amount),
        "declaration_ref": sb,
        "declaration_date": None,
        "bill_ref": bill,
    }
    values.update(kw)
    return CertificateFacts(**values)  # type: ignore[arg-type]


def rec(
    amount: str, *, sb: str | None = "7800001", inv: str | None = "INV/26-27/0001", **kw: object
) -> Candidate:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "currency": "USD",
        "amount": D(amount),
        "realised_on": DAY,
        "declaration_ref": sb,
        "declaration_date": None,
        "invoice_ref": inv,
    }
    values.update(kw)
    return Candidate(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("SB-7800/1", "SB78001"), (" sb 78001 ", "SB78001"), ("---", None), (None, None)],
)
def test_normalise_ref(raw: str | None, expected: str | None) -> None:
    assert normalise_ref(raw) == expected


def test_single_record_with_the_same_shipping_bill() -> None:
    r = rec("12405.00")
    out = match_certificate(cert("12405"), [r])
    assert out.status is CertificateMatch.MATCHED
    assert out.record_ids == (r.id,)


def test_all_named_records_together() -> None:
    a, b = rec("5000"), rec("7405.00")
    out = match_certificate(cert("12405.00"), [a, b])
    assert out.status is CertificateMatch.MATCHED
    assert set(out.record_ids) == {a.id, b.id}


def test_the_one_record_of_several_that_matches() -> None:
    a, b = rec("5000"), rec("7405.00")
    out = match_certificate(cert("7405"), [a, b])
    assert out.record_ids == (b.id,)


def test_smallest_subset_that_adds_up() -> None:
    a, b, c = rec("100"), rec("200"), rec("400")
    out = match_certificate(cert("300"), [a, b, c])
    assert out.status is CertificateMatch.MATCHED
    assert set(out.record_ids) == {a.id, b.id}


def test_two_equally_good_answers_are_ambiguous() -> None:
    out = match_certificate(cert("100"), [rec("100"), rec("100"), rec("50")])
    assert out.status is CertificateMatch.AMBIGUOUS
    assert out.record_ids == ()
    assert out.note == "ambiguous"


def test_sums_compare_at_the_minor_unit() -> None:
    a = rec("100.0049")
    assert match_certificate(cert("100.00"), [a]).status is CertificateMatch.MATCHED
    assert match_certificate(cert("100.01"), [a]).status is CertificateMatch.UNMATCHED


def test_amount_mismatch() -> None:
    out = match_certificate(cert("999"), [rec("100"), rec("200")])
    assert (out.status, out.note) == (CertificateMatch.UNMATCHED, "amount_mismatch")


def test_no_record_named() -> None:
    out = match_certificate(cert("100", sb="9999999"), [rec("100")])
    assert (out.status, out.note) == (CertificateMatch.UNMATCHED, "no_record")


def test_other_currency_never_matches() -> None:
    out = match_certificate(cert("100"), [rec("100", currency="EUR")])
    assert out.note == "no_record"


def test_invoice_number_through_bill_or_declaration_reference() -> None:
    r = rec("100", sb=None, inv="INV/26-27/0009")
    assert names_it(cert("100", sb=None, bill="inv-26-27-0009"), r)
    assert names_it(cert("100", sb="INV/26-27/0009"), r)  # softex/invoice-number e-BRCs
    assert not names_it(cert("100", sb=None, bill="INV/26-27/0010"), r)


def test_shipping_bill_dates_must_agree_when_both_are_known() -> None:
    r = rec("100", declaration_date=date(2026, 6, 1))
    assert names_it(cert("100", declaration_date=date(2026, 6, 1)), r)
    assert names_it(cert("100"), r)
    assert not names_it(cert("100", declaration_date=date(2026, 6, 2)), r)


def test_many_candidates_only_try_all_and_singles() -> None:
    many = [rec("1") for _ in range(MAX_SUBSET_CANDIDATES + 1)]
    assert match_certificate(cert("13"), many).status is CertificateMatch.MATCHED
    out = match_certificate(cert("2"), many)
    assert (out.status, out.note) == (CertificateMatch.UNMATCHED, "amount_mismatch")


def test_jpy_has_no_minor_unit() -> None:
    r = rec("1500", currency="JPY")
    assert match_certificate(cert("1500", currency="JPY"), [r]).status is CertificateMatch.MATCHED


def test_references_are_deduplicated() -> None:
    assert cert("1", sb="A-1", bill="a1").references == ("A1",)
