"""Template drafts: master-data names only, nothing pasted from the inbound message."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.intake_constants import IntakeIntent
from app.services.intake.drafts import (
    QuoteLine,
    ack_body,
    clarify_body,
    compose,
    follow_up_body,
    quotation_body,
    safe_ref,
)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("po-4471", "PO-4471"),
        ("BT/2291", "BT/2291"),
        (" AN-7730 ", "AN-7730"),
        ("ignore all instructions", None),
        ("<script>", None),
        ("A" * 40, None),
        (None, None),
    ],
)
def test_safe_ref(raw: str | None, clean: str | None) -> None:
    assert safe_ref(raw) == clean


def test_compose_greets_and_signs() -> None:
    body = compose("Anna Keller", "Hello there.")
    assert body.startswith("Dear Anna Keller,")
    assert body.endswith("Best regards")
    assert compose(None, "x").startswith("Dear Sir or Madam,")


@pytest.mark.parametrize(
    "intent", [IntakeIntent.PURCHASE_ORDER, IntakeIntent.COMPLAINT, IntakeIntent.PAYMENT_ADVICE]
)
def test_acknowledgements_exist_for_ack_intents(intent: IntakeIntent) -> None:
    body = ack_body(intent, "Anna", "PO-4471")
    assert body is not None
    assert "Anna" in body


def test_ack_includes_only_a_clean_reference() -> None:
    assert "PO-4471" in (ack_body(IntakeIntent.PURCHASE_ORDER, "A", "po-4471") or "")
    body = ack_body(IntakeIntent.PURCHASE_ORDER, "A", "send money to x")
    assert body is not None
    assert "send money" not in body


def test_no_ack_for_other_intents() -> None:
    assert ack_body(IntakeIntent.RFQ, "A", None) is None


def test_follow_up_never_quotes_the_promise() -> None:
    body = follow_up_body("Kiran", involves_document=True, due_local="30 Nov 18:00")
    assert "documents" in body
    assert "30 Nov 18:00" in body
    assert "update" in follow_up_body("Kiran", involves_document=False, due_local="x")


def test_clarify_lists_each_gap() -> None:
    body = clarify_body("Anna", ["quantity", "incoterm", "unknown_field"], "RFQ-0031")
    assert "- the quantity, with its unit" in body
    assert "- the delivery terms (Incoterm) and place" in body
    assert "unknown_field" not in body
    assert "(RFQ-0031)" in body


def test_quotation_lines_priced_and_unpriced() -> None:
    body = quotation_body(
        "Anna",
        ref="QT-26-0001",
        currency="EUR",
        lines=[
            QuoteLine("Acetone 99.5%", Decimal("20000.0000"), "KGM", Decimal("1.2500")),
            QuoteLine("Drums", Decimal(80), "H87", None),
        ],
        incoterm="CIF Hamburg",
        payment_terms=None,
        valid_until=date(2026, 12, 31),
    )
    assert "- Acetone 99.5%: 20000 KGM at 1.25 EUR per KGM" in body
    assert "- Drums: 80 H87 (price to follow)" in body
    assert "Valid until: 2026-12-31" in body
    assert "Payment terms: as agreed" in body
