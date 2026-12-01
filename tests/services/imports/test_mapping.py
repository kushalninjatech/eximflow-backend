"""Deterministic column matching (multilingual synonyms), value sniffing, AI merge rules."""

from __future__ import annotations

import pytest

from app.core.integration_constants import ImportField, ImportKind
from app.services.imports.mapping import (
    AISuggestion,
    Proposal,
    deterministic_proposal,
    match_header,
    merge_ai,
    normalize_header,
    resolve_conflicts,
    sniff_values,
)

F = ImportField
P = ImportKind.PARTIES
PR = ImportKind.PRODUCTS


def test_normalize_header() -> None:
    assert normalize_header("  E-Mail_ID ") == "e mail id"
    assert normalize_header("Währung") == "wahrung"
    assert normalize_header("Razón Social") == "razon social"
    assert normalize_header("اسم الشركة") == "اسم الشركة"


@pytest.mark.parametrize(
    ("header", "field"),
    [
        ("Company Name", F.LEGAL_NAME),
        ("COMPANY", F.LEGAL_NAME),
        ("Razón social", F.LEGAL_NAME),
        ("Firmenname", F.LEGAL_NAME),
        ("Nome da Empresa", F.LEGAL_NAME),
        ("कंपनी का नाम", F.LEGAL_NAME),
        ("اسم الشركة", F.LEGAL_NAME),
        ("公司名称", F.LEGAL_NAME),
        ("Short name", F.DISPLAY_NAME),
        ("Type", F.ROLES),
        ("País", F.COUNTRY),
        ("Land", F.COUNTRY),
        ("GSTIN / VAT No.", F.TAX_ID),
        ("VAT number", F.TAX_ID),
        ("USt-IdNr", F.TAX_ID),
        ("E-mail", F.EMAIL),
        ("Correo electrónico", F.EMAIL),
        ("ईमेल", F.EMAIL),
        ("Mobile No.", F.PHONE),
        ("Teléfono", F.PHONE),
        ("WhatsApp Number", F.WHATSAPP),
        ("Contact Person", F.CONTACT_NAME),
        ("Ansprechpartner", F.CONTACT_NAME),
        ("Address", F.ADDRESS_LINE1),
        ("Address Line 2", F.ADDRESS_LINE2),
        ("Ciudad", F.CITY),
        ("State", F.REGION),
        ("PIN Code", F.POSTAL_CODE),
        ("PLZ", F.POSTAL_CODE),
        ("Währung", F.DEFAULT_CURRENCY),
        ("Payment Terms (days)", F.PAYMENT_TERMS_DAYS),
        ("Zahlungsziel", F.PAYMENT_TERMS_DAYS),
        ("Remarks", F.NOTES),
        ("备注", F.NOTES),
    ],
)
def test_party_headers(header: str, field: ImportField) -> None:
    p = match_header(header, P)
    assert p.field is field
    assert not p.ambiguous


@pytest.mark.parametrize(
    ("header", "field"),
    [
        ("Item Code", F.SKU),
        ("SKU", F.SKU),
        ("Product Name", F.NAME),
        ("Bezeichnung", F.NAME),
        ("HSN Code", F.HS_CODE),
        ("HS编码", F.HS_CODE),
        ("UOM", F.UNIT),
        ("Net Wt (kg)", F.NET_WEIGHT_PER_UNIT),
        ("Country of Origin", F.ORIGIN_COUNTRY),
        ("Packing", F.DEFAULT_PACKING),
        ("Hazardous", F.IS_DG),
        ("Category", F.CATEGORY),
    ],
)
def test_product_headers(header: str, field: ImportField) -> None:
    assert match_header(header, PR).field is field


@pytest.mark.parametrize("header", ["Notify", "Notify Party", "Contact", "Ref", "No."])
def test_ambiguous_headers_are_flagged(header: str) -> None:
    p = match_header(header, P)
    assert p.ambiguous
    assert len(p.alternatives) >= 2 or header == "Ref"


def test_unknown_header_is_unmapped() -> None:
    p = match_header("Credit Allowed (Days)", P)
    assert p.field is None
    assert p.needs_ai


def test_fields_of_the_other_kind_are_not_offered() -> None:
    assert match_header("HS Code", P).field is None
    assert match_header("Razón social", PR).field is None


@pytest.mark.parametrize(
    ("values", "field"),
    [
        (["a@x.example", "b@y.example", "c@z.example"], F.EMAIL),
        (["www.a.example", "https://b.example"], F.WEBSITE),
        (["USD", "eur", "INR"], F.DEFAULT_CURRENCY),
        (["+49 30 1234567", "+91 98200 12345"], F.PHONE),
        (["Acme", "Beta"], None),
        (["one"], None),
    ],
)
def test_sniff_values(values: list[str], field: ImportField | None) -> None:
    assert sniff_values(values, P) is field


def test_sniff_hs_codes_for_products() -> None:
    assert sniff_values(["0910.30", "29420090", "7307.91"], PR) is F.HS_CODE


def test_values_resolve_an_ambiguous_contact_column() -> None:
    (p,) = deterministic_proposal(["Contact"], {0: ["a@x.example", "b@y.example"]}, P)
    assert p.field is F.EMAIL
    assert not p.ambiguous
    assert p.source == "values"


def test_values_map_an_unknown_header() -> None:
    (p,) = deterministic_proposal(["Ansprech-Info"], {0: ["a@x.example", "b@y.example"]}, P)
    assert (p.field, p.source) == (F.EMAIL, "values")
    assert p.examples == ("a@x.example", "b@y.example")


def proposal(
    column: int, header: str, field: ImportField | None, conf: float, **kw: object
) -> Proposal:
    return Proposal(column, header, field, conf, kw.pop("source", "synonym"), **kw)  # type: ignore[arg-type]


def test_ai_fills_unmapped_columns_and_records_its_model() -> None:
    merged = merge_ai(
        [proposal(0, "Credit Allowed (Days)", None, 0.0, source="none")],
        [AISuggestion(0, F.PAYMENT_TERMS_DAYS, 0.88, False, (), "days of credit")],
        P,
        model="m",
        prompt_version="v1",
    )
    (p,) = merged
    assert (p.field, p.source, p.ambiguous, p.model, p.prompt_version) == (
        F.PAYMENT_TERMS_DAYS,
        "ai",
        False,
        "m",
        "v1",
    )
    assert p.note == "days of credit"


def test_low_confidence_ai_answer_is_ambiguous() -> None:
    (p,) = merge_ai(
        [proposal(0, "X", None, 0.0, source="none")],
        [AISuggestion(0, F.NOTES, 0.4, False)],
        P,
        model=None,
        prompt_version=None,
    )
    assert p.ambiguous


def test_ai_cannot_clear_a_deterministic_ambiguity_without_strong_agreement() -> None:
    notify = proposal(
        0,
        "Notify",
        F.LEGAL_NAME,
        0.4,
        ambiguous=True,
        alternatives=(F.LEGAL_NAME, F.CONTACT_NAME, F.EMAIL),
    )
    weak = merge_ai(
        [notify], [AISuggestion(0, F.LEGAL_NAME, 0.8, False)], P, model="m", prompt_version="v1"
    )
    assert weak[0].ambiguous
    outside = merge_ai(
        [notify], [AISuggestion(0, F.NOTES, 0.99, False)], P, model="m", prompt_version="v1"
    )
    assert outside[0].ambiguous
    strong = merge_ai(
        [notify], [AISuggestion(0, F.EMAIL, 0.95, False)], P, model="m", prompt_version="v1"
    )
    assert (strong[0].field, strong[0].ambiguous, strong[0].source) == (F.EMAIL, False, "ai")


def test_ai_answers_for_other_kinds_or_confident_columns_are_ignored() -> None:
    confident = proposal(0, "Company Name", F.LEGAL_NAME, 0.97)
    unmapped = proposal(1, "x", None, 0.0, source="none")
    merged = merge_ai(
        [confident, unmapped],
        [AISuggestion(0, F.NOTES, 0.99, False), AISuggestion(1, F.HS_CODE, 0.99, False)],
        P,
        model="m",
        prompt_version="v1",
    )
    assert merged[0] == confident
    assert merged[1] == unmapped


def test_two_columns_for_one_field_keep_the_stronger() -> None:
    out = resolve_conflicts(
        [proposal(0, "Email", F.EMAIL, 0.97), proposal(1, "Mail ID", F.EMAIL, 0.85)]
    )
    assert not out[0].ambiguous
    assert out[1].ambiguous
    assert out[1].note == "Another column also looks like email."
