"""LC terms sheets (ADR 0137): what the builder asks for from an order, and every deviation of a
received LC from the sheet."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.rules_constants import ShipmentTerm
from app.core.sell_constants import DeviationSeverity, TermSource
from app.rules.lc.terms_sheet import (
    LcTermsSheetTerms,
    OrderFacts,
    OrderLine,
    ReceivedDocument,
    ReceivedLC,
    RequiredDoc,
    Wording,
    build_terms,
    deviations,
)

WORDING = Wording(
    rules="UCP latest version",
    available="Any bank, by negotiation",
    confirmation="May add",
    charges="Charges outside the issuing bank's country for the applicant",
    expiry_place="In {country}, at the counters of the nominated bank",
    any_port="Any port in {country}",
    conditions=("Third-party documents acceptable.",),
)
FACTS = OrderFacts(
    ref="SO/26-27/0001",
    pi_number="PI/26-27/001",
    pi_date=date(2026, 12, 2),
    currency="USD",
    total=Decimal("27200.00"),
    incoterm="CIF",
    incoterm_place="Hamburg",
    payment_method="lc_sight",
    payment_terms="100% by irrevocable LC at sight",
    latest_ship_date=date(2027, 1, 31),
    partial_shipment_allowed=None,
    transhipment_allowed=False,
    lines=(OrderLine("Acetone 99.5%", Decimal("16000"), "KGM"),),
    seller_name="Synthetic Exports Pvt Ltd",
    seller_country="IN",
    seller_country_name="India",
    buyer_name="Rhein Chemie Synthetic GmbH",
    buyer_country_name="Germany",
    documents=(
        RequiredDoc("CI", "Commercial invoice"),
        RequiredDoc("COO", "Certificate of origin"),
        RequiredDoc("SI", "Shipping instructions"),
        RequiredDoc("COA", "Certificate of analysis"),
    ),
)


def test_terms_come_from_the_order_ucp_defaults_and_rule_packs() -> None:
    terms, sources = build_terms(FACTS, WORDING)
    assert (terms.currency, terms.amount) == ("USD", Decimal("27200.00"))
    # Bulk goods (kg): 5% more or less (UCP 600 art. 30(b)).
    assert terms.tolerance_plus_pct == terms.tolerance_minus_pct == Decimal(5)
    assert sources["39A"] is TermSource.UCP_600
    assert terms.presentation_days == 21
    assert terms.expiry_date == date(2027, 2, 21)
    assert terms.expiry_place == "In India, at the counters of the nominated bank"
    assert terms.expiry_country == "IN"
    assert terms.partial_shipments is ShipmentTerm.ALLOWED
    assert sources["43P"] is TermSource.DEFAULT
    assert terms.transhipment is ShipmentTerm.NOT_ALLOWED
    assert sources["43T"] is TermSource.ORDER
    assert terms.port_of_loading == "Any port in India"
    assert terms.port_of_discharge == "Any port in Germany"
    assert terms.draft_terms == "At sight"
    assert "16000 KGM Acetone 99.5%" in terms.goods_description
    assert "PI/26-27/001 dated 2026-12-02" in terms.goods_description
    assert "CIF Hamburg (Incoterms 2020)" in terms.goods_description
    # The standard set, insurance for CIF, the rule-pack documents; never booking papers.
    assert [d.code for d in terms.documents] == ["CI", "PL", "BL", "INS", "COO", "COA"]
    assert "freight prepaid" in terms.documents[2].wording
    assert "Institute Cargo Clauses (C)" in terms.documents[3].wording
    assert sources["46A"] is TermSource.RULE_PACK
    assert terms.applicant == FACTS.buyer_name
    assert terms.beneficiary == FACTS.seller_name


@pytest.mark.parametrize(
    ("change", "check"),
    [
        (
            {"lines": (OrderLine("Pumps", Decimal("10"), "C62"),)},
            lambda t: t.tolerance_plus_pct == 0,
        ),
        ({"incoterm": "FOB"}, lambda t: "INS" not in [d.code for d in t.documents]),
        ({"incoterm": "FOB"}, lambda t: "freight collect" in t.documents[2].wording),
        ({"incoterm": "CIP"}, lambda t: "(A)" in t.documents[3].wording),
        ({"latest_ship_date": None}, lambda t: t.expiry_date is None),
        ({"port_of_loading": "INNSA"}, lambda t: t.port_of_loading == "INNSA"),
        (
            {"payment_method": "lc_usance", "payment_terms": "LC at 60 days from BL date"},
            lambda t: t.draft_terms.startswith("Usance") and "60 days" in t.draft_terms,
        ),
        (
            {"pi_number": None, "incoterm": None},
            lambda t: t.goods_description == "16000 KGM Acetone 99.5%",
        ),
        ({"documents": ()}, lambda t: [d.code for d in t.documents] == ["CI", "PL", "BL", "INS"]),
        (
            {"partial_shipment_allowed": False},
            lambda t: t.partial_shipments is ShipmentTerm.NOT_ALLOWED,
        ),
    ],
)
def test_builder_follows_the_order(change: dict[str, object], check: object) -> None:
    terms, _ = build_terms(replace(FACTS, **change), WORDING)  # type: ignore[arg-type]
    assert check(terms)  # type: ignore[operator]


def test_terms_are_validated() -> None:
    terms, _ = build_terms(FACTS, WORDING)
    data = terms.model_dump()
    with pytest.raises(ValidationError):
        LcTermsSheetTerms.model_validate({**data, "amount": "-1"})
    with pytest.raises(ValidationError):
        LcTermsSheetTerms.model_validate({**data, "send_to": "x"})
    with pytest.raises(ValidationError):
        LcTermsSheetTerms.model_validate({**data, "tolerance_plus_pct": "25"})


# ---------------------------------------------------------------- deviations


SHEET, _ = build_terms(replace(FACTS, port_of_discharge="Hamburg"), WORDING)
LC = ReceivedLC(
    currency="USD",
    amount=Decimal("27200"),
    tolerance_plus_pct=Decimal(5),
    tolerance_minus_pct=Decimal(5),
    expiry_date=date(2027, 2, 21),
    expiry_place="INDIA",
    latest_shipment_date=date(2027, 1, 31),
    presentation_days=21,
    partial_shipments=ShipmentTerm.ALLOWED,
    transhipment=ShipmentTerm.NOT_ALLOWED,
    port_of_loading="ANY PORT IN INDIA",
    port_of_discharge="HAMBURG, GERMANY",
    draft_terms="AT SIGHT",
    goods_description=SHEET.goods_description,
    documents=(ReceivedDocument(1, "CI"), ReceivedDocument(2, "BL"), ReceivedDocument(3, "SWB")),
)


def test_an_lc_as_asked_has_no_deviations() -> None:
    assert deviations(SHEET, LC, country_names=("India",)) == []


@pytest.mark.parametrize(
    ("change", "key", "field", "severity"),
    [
        ({"currency": "EUR"}, "32B", "currency", DeviationSeverity.BLOCKING),
        ({"amount": Decimal("27000")}, "32B", "amount", DeviationSeverity.BLOCKING),
        ({"tolerance_plus_pct": Decimal(0)}, "39A", "tolerance", DeviationSeverity.WARNING),
        ({"expiry_date": date(2027, 2, 15)}, "31D", "expiry_date", DeviationSeverity.BLOCKING),
        ({"expiry_place": "GERMANY"}, "31D", "expiry_place", DeviationSeverity.WARNING),
        (
            {"latest_shipment_date": date(2027, 1, 15)},
            "44C",
            "latest_shipment_date",
            DeviationSeverity.BLOCKING,
        ),
        ({"presentation_days": 14}, "48", "presentation_days", DeviationSeverity.WARNING),
        (
            {"partial_shipments": ShipmentTerm.NOT_ALLOWED},
            "43P",
            "partial_shipments",
            DeviationSeverity.WARNING,
        ),
        ({"port_of_discharge": "ROTTERDAM"}, "44F", "port_of_discharge", DeviationSeverity.WARNING),
        ({"draft_terms": "90 DAYS AFTER SIGHT"}, "42C", "draft_terms", DeviationSeverity.WARNING),
        ({"goods_description": "ACETONE"}, "45A", "goods_description", DeviationSeverity.INFO),
        (
            {"documents": (ReceivedDocument(1, "CI"), ReceivedDocument(2, "PHYTO"))},
            "46A.2",
            "document_not_in_sheet",
            DeviationSeverity.WARNING,
        ),
    ],
)
def test_each_deviation(
    change: dict[str, object], key: str, field: str, severity: DeviationSeverity
) -> None:
    found = deviations(SHEET, replace(LC, **change), country_names=("India",))  # type: ignore[arg-type]
    assert [(d.clause_key, d.field, d.severity) for d in found] == [(key, field, severity)]


@pytest.mark.parametrize(
    "change",
    [
        {"amount": Decimal("30000")},
        {"tolerance_plus_pct": Decimal(10)},
        {"expiry_date": date(2027, 3, 1)},
        {"presentation_days": 30},
        {"transhipment": ShipmentTerm.ALLOWED},
        {"port_of_loading": "NHAVA SHEVA"},  # the sheet asked for any port in India
        {"draft_terms": "SIGHT"},
        {"expiry_place": "AT THE COUNTERS OF ANY BANK IN INDIA"},
        {"draft_terms": None, "goods_description": None, "latest_shipment_date": None},
    ],
)
def test_more_favourable_or_unstated_terms_are_not_deviations(change: dict[str, object]) -> None:
    assert deviations(SHEET, replace(LC, **change), country_names=("India",)) == []  # type: ignore[arg-type]


def test_expiry_place_is_not_checked_without_country_names() -> None:
    assert deviations(SHEET, replace(LC, expiry_place="GERMANY")) == []
