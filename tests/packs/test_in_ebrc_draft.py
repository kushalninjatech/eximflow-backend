"""IN e-BRC draft: IRM fields and shape checks (#641, DGFT eBRC spec v1.3 §4.3)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from app.packs.base import RealisationFacts
from app.packs.registry import get_pack

OLD_KEYS = {
    "shipping_bill_number",
    "shipping_bill_date",
    "invoice_number",
    "invoice_date",
    "invoice_currency",
    "invoice_value",
    "realised_currency",
    "realised_value",
    "realisation_date",
    "bank_reference",
    "fira_number",
    "buyer_name",
    "buyer_country",
}

BASE = RealisationFacts(
    invoice_ref="INV/26-27/0418",
    invoice_date=date(2026, 11, 1),
    invoice_currency="USD",
    invoice_amount=Decimal("12450.00"),
    realised_amount=Decimal("12405.00"),
    realised_on=date(2026, 11, 30),
    payment_reference="FT26332ABC01",
    bank_advice_ref="FIRA-0001",
    declaration_ref="7800001",
    declaration_date=date(2026, 11, 20),
    buyer_name="Rhein Chemie Synthetic GmbH",
    buyer_country="DE",
)
FULL = replace(
    BASE,
    port_code="INMUN1",
    remittance_reference="IRM-SYN-0001",
    remittance_issue_date=None,
    remittance_date=date(2026, 11, 28),
    remittance_currency="USD",
    remittance_mapped_amount=Decimal("12405.0000"),
    remittance_bank_code="HDFC0000123",
    remittance_branch_code="06037",
    remittance_purpose_code="P0102",
)


def draft(f: RealisationFacts) -> dict[str, str | None]:
    scheme = get_pack("IN").realisation
    assert scheme is not None
    assert scheme.filing_draft is not None
    out = scheme.filing_draft(f)
    assert all(v is None or isinstance(v, str) for v in out.values())
    return out


def test_ac2_new_keys() -> None:
    out = draft(FULL)
    assert set(out) >= OLD_KEYS
    assert out["buyer_name"] == "Rhein Chemie Synthetic GmbH"
    assert out["realised_value"] == "12405.00"
    assert out["port_code"] == "INMUN1"
    assert out["irm_number"] == "IRM-SYN-0001"
    assert out["irm_date"] == "2026-11-28"
    assert out["irm_ifsc_code"] == "HDFC0000123"
    assert out["irm_ad_code"] == "06037"
    assert out["irm_currency"] == "USD"
    assert out["irm_mapped_amount"] == "12405.0000"
    assert out["irm_purpose_code"] == "P0102"
    assert out["fields_to_check"] is None
    # The issue date wins over the remittance date.
    assert (
        draft(replace(FULL, remittance_issue_date=date(2026, 11, 29)))["irm_date"] == "2026-11-29"
    )


def test_ac3_shapes_flagged() -> None:
    out = draft(replace(FULL, remittance_branch_code="12345678901234", port_code="INMUN123"))
    assert out["irm_ad_code"] is None
    assert out["port_code"] is None
    assert out["irm_ifsc_code"] == "HDFC0000123"
    assert out["fields_to_check"] == "irm_ad_code,port_code"

    bad_ifsc = draft(replace(FULL, remittance_bank_code="HDFC123"))
    assert bad_ifsc["irm_ifsc_code"] is None
    assert bad_ifsc["fields_to_check"] == "irm_ifsc_code"

    # A purpose code the certificate doesn't cover is kept and listed.
    p0101 = draft(replace(FULL, remittance_purpose_code="P0101"))
    assert p0101["irm_purpose_code"] == "P0101"
    assert p0101["fields_to_check"] == "irm_purpose_code"

    # Missing values are not flagged.
    none = draft(BASE)
    assert none["irm_number"] is None
    assert none["port_code"] is None
    assert none["irm_mapped_amount"] is None
    assert none["fields_to_check"] is None


def test_port_conflict_is_left_out_and_listed() -> None:
    out = draft(replace(FULL, port_code=None, port_code_conflict=True))
    assert out["port_code"] is None
    assert out["fields_to_check"] == "port_code"
    both = draft(
        replace(FULL, port_code=None, port_code_conflict=True, remittance_purpose_code="P0101")
    )
    assert both["fields_to_check"] == "port_code,irm_purpose_code"


def test_ac4_old_facts_still_build() -> None:
    positional = RealisationFacts(
        "INV/1",
        date(2026, 11, 1),
        "USD",
        Decimal("10"),
        Decimal("10"),
        date(2026, 11, 30),
        None,
        None,
        None,
        None,
        "Buyer",
        None,
    )
    out = draft(positional)
    assert set(out) >= OLD_KEYS
    assert out["irm_number"] is None
    assert out["fields_to_check"] is None
