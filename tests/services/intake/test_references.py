"""Reference extraction regexes: containers (ISO 6346), BL, booking, invoice, PO, our series."""

from __future__ import annotations

import pytest

from app.core.integration_constants import ReferenceKind
from app.services.intake.references import MAX_REFERENCES, extract_references, is_valid_container

K = ReferenceKind


def refs(subject: str | None, body: str | None = None) -> set[tuple[ReferenceKind, str]]:
    return {(r.kind, r.value) for r in extract_references(subject, body)}


@pytest.mark.parametrize("number", ["CSQU3054383", "CSQU 305438 3", "csqu305438-3", "MSCU1234566"])
def test_valid_container_numbers(number: str) -> None:
    assert is_valid_container(number)


@pytest.mark.parametrize("number", ["CSQU3054384", "CSQA3054383", "CSQ3054383", "CSQU305438"])
def test_invalid_container_numbers(number: str) -> None:
    assert not is_valid_container(number)


def test_container_in_text_with_spaces() -> None:
    assert refs("Container CSQU 305438 3 gated in") == {(K.CONTAINER, "CSQU3054383")}


def test_container_with_bad_check_digit_is_ignored() -> None:
    assert refs("Container CSQU3054384") == set()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("B/L No: MEDUAB123456", {(K.BILL_OF_LADING, "MEDUAB123456")}),
        ("BL# HLCUBSC2412345", {(K.BILL_OF_LADING, "HLCUBSC2412345")}),
        ("Bill of Lading number 245678912", {(K.BILL_OF_LADING, "245678912")}),
        ("HBL: SAV-0091", {(K.BILL_OF_LADING, "SAV-0091")}),
        ("draft MAEU245678912 attached", {(K.BILL_OF_LADING, "MAEU245678912")}),
        ("Booking No. 8812345", {(K.BOOKING, "8812345")}),
        ("BKG REF: HAM2412001", {(K.BOOKING, "HAM2412001")}),
        ("Invoice No. 2026/0371", {(K.INVOICE, "2026/0371")}),
        ("Commercial Invoice #CI-7781", {(K.INVOICE, "CI-7781")}),
        ("Factura 4512", {(K.INVOICE, "4512")}),
        ("Rechnung Nr. 8811", {(K.INVOICE, "8811")}),
        ("PO No. 4471", {(K.PURCHASE_ORDER, "4471")}),
        ("P.O. 77812", {(K.PURCHASE_ORDER, "77812")}),
        ("Purchase Order: RC-2026-11", {(K.PURCHASE_ORDER, "RC-2026-11")}),
        ("Pedido 5521", {(K.PURCHASE_ORDER, "5521")}),
        ("EXP-0418 docs", {(K.INTERNAL, "EXP-0418")}),
        ("RFQ-0231", {(K.INTERNAL, "RFQ-0231")}),
        ("QT-26-114", {(K.INTERNAL, "QT-26-114")}),
        ("PI/26-27/088", {(K.INTERNAL, "PI/26-27/088")}),
        ("INV/26-27/0371", {(K.INVOICE, "INV/26-27/0371")}),
        ("PO-4471", {(K.PURCHASE_ORDER, "PO-4471")}),
    ],
)
def test_reference_patterns(text: str, expected: set[tuple[ReferenceKind, str]]) -> None:
    assert refs(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "P.O. Box 1234, Dubai",
        "PO Box 55",
        "Please see the BL draft attached",
        "Booking confirmed",
        "Invoice attached",
        "Blue containers",
        "Policy 2026",
        "Order confirmation",
    ],
)
def test_non_references_are_ignored(text: str) -> None:
    assert refs(text) == set()


def test_carrier_prefixed_container_is_not_read_as_a_bl() -> None:
    assert refs("MSCU1234566") == {(K.CONTAINER, "MSCU1234566")}


def test_subject_then_body_order_and_dedupe() -> None:
    found = extract_references("Re: PO No. 4471", "PO No. 4471 and booking no. 8812345")
    assert [(r.kind, r.value, r.source) for r in found] == [
        (K.PURCHASE_ORDER, "4471", "subject"),
        (K.BOOKING, "8812345", "body"),
    ]


def test_none_inputs() -> None:
    assert extract_references(None, None) == []


def test_reference_count_is_capped() -> None:
    body = " ".join(f"Invoice No. {1000 + i}" for i in range(MAX_REFERENCES + 10))
    assert len(extract_references(None, body)) == MAX_REFERENCES
