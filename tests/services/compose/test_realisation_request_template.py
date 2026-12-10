"""The letter to the bank about a realisation request (#291, ADR 0375): what the built-in
template prints for each kind, exact amounts, the enclosure list and the label catalog. Hermetic;
all data is synthetic."""

from __future__ import annotations

import html as html_lib
import re
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.compose_constants import REALISATION_REQUEST_TYPES, ComposeDocType
from app.services.compose.context import (
    RealisationLetterDeclarationSnap,
    RealisationLetterInvoiceSnap,
    RealisationLetterSnap,
    build_view,
)
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

TYPE = ComposeDocType.REALISATION_REQUEST


def _letter(**changes: Any) -> RealisationLetterSnap:
    base = sample_context(TYPE).master.realisation_letter
    assert base is not None
    return base.model_copy(update=changes)


def _html(letter: RealisationLetterSnap, language: str = "en") -> str:
    ctx = sample_context(TYPE)
    ctx = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"realisation_letter": letter})}
    )
    out = render(builtin(TYPE).source, build_view(ctx, language=language), language=language)
    return html_lib.unescape(out)


def test_the_type_is_registered_with_its_template() -> None:
    assert TYPE in REALISATION_REQUEST_TYPES
    assert builtin(TYPE).name == "Letter to the bank: realisation request"


def test_an_extension_letter_prints_declarations_invoices_reason_and_date() -> None:
    out = _html(_letter())
    assert "Request for extension of the realisation period — SB 1234567, SB 1234568" in out
    for ref in ("SB 1234567", "SB 1234568", "INV/26-27/0001", "INV/26-27/0002"):
        assert ref in out
    assert "2026-12-03" in out
    for amount in ("1,000.00", "600.00", "750.00"):
        assert amount in out
    assert "USD 1,350.00" in out
    assert "Buyer's bank delayed payment under an LC discrepancy (synthetic)" in out
    assert "extended to 2027-12-31" in out
    assert "The period now ends on 2027-09-01." in out
    assert "Synthetic Exports" in out  # on the company letterhead


def test_the_pack_rules_required_documents_are_the_enclosure_list() -> None:
    out = _html(_letter(enclosures=["Form A", "Copy of the shipping bills"]))
    assert re.search(r"<ol><li>Form A</li><li>Copy of the shipping bills</li></ol>", out)
    assert "Enclosures" not in _html(_letter(enclosures=[]))


@pytest.mark.parametrize(
    ("kind", "amount", "currency", "printed", "ask"),
    [
        (
            "write_off",
            "1234.5000",
            "USD",
            "USD 1,234.50",
            "We request that USD 1,234.50 be written off.",
        ),
        ("reduction", "50000", "JPY", "JPY 50,000", "reduced by JPY 50,000"),
        ("write_off", "12.3450", "KWD", "KWD 12.345", "We request that KWD 12.345 be written off."),
    ],
)
def test_a_write_off_or_reduction_states_the_amount_and_currency_as_the_request(
    kind: str, amount: str, currency: str, printed: str, ask: str
) -> None:
    letter = _letter(
        kind=kind,
        amount=Decimal(amount),
        currency=currency,
        requested_date=None,
        current_deadline=None,
        outstanding=Decimal(amount) * 2,
    )
    out = _html(letter)
    assert ask in out
    assert printed in out
    assert "extended to" not in out


def test_a_letter_without_bills_has_a_plain_subject() -> None:
    letter = _letter(declarations=[])
    out = _html(letter)
    assert "Request for extension of the realisation period" in out
    assert "—" not in out
    assert "Shipping bills" not in out


def test_the_letter_never_says_agent() -> None:
    assert "agent" not in _html(_letter()).lower()


def test_the_invoice_table_lists_each_invoice_once() -> None:
    letter = _letter(
        invoices=[
            RealisationLetterInvoiceSnap(
                ref="INV/1",
                issue_date=date(2026, 12, 1),
                currency="EUR",
                total=Decimal("10.50"),
                outstanding=Decimal("5.25"),
            )
        ],
        declarations=[RealisationLetterDeclarationSnap(ref="SB 1")],
        currency="EUR",
        outstanding=Decimal("5.25"),
    )
    out = _html(letter)
    assert out.count("INV/1") == 1
    assert "EUR 5.25" in out
