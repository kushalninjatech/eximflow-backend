"""What each import kind holds: its columns in template order, a synthetic example row, which
values a row needs and what the mapping needs (ADR 0106).

The downloadable templates are rendered from this module and the row validation reads the same
required fields, so the two can't drift apart (tests/services/imports/test_kinds.py ties them to
`fields_for`, the mapper's synonyms and the value builders). Labels and notes are user-facing and
live in `app.core.copy`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.core import copy
from app.core.integration_constants import (
    REQUIRED_FIELDS,
    REQUIRED_ONE_OF,
    ImportField,
    ImportKind,
)
from app.core.permissions import Permission

F = ImportField


@dataclass(frozen=True, slots=True)
class FieldSpec:
    field: ImportField
    example: str
    required: bool = False  # a row without a value is invalid


@dataclass(frozen=True, slots=True)
class KindSpec:
    kind: ImportKind
    fields: tuple[FieldSpec, ...]
    # The field whose example value marks the template's example row (refused if left in).
    identity: ImportField
    # The `import_column_mapping` prompt covers this kind (ADR 0107 §6).
    ai_mapping: bool
    # At least one of these values per row (contacts: the party is named by name or tax ID).
    row_one_of: tuple[frozenset[ImportField], ...] = ()
    # Grouped kinds (ADR 0112 §2): rows with the same `group_by` value are one record; the
    # record's own fields (`group_fields`) are read from its first row. `group_label` names the
    # record in messages ("order").
    group_by: ImportField | None = None
    group_fields: frozenset[ImportField] = frozenset()
    group_label: str = ""
    # Who may import it: the permission creating such a record by hand needs (ADR 0112 §8).
    permission: Permission = Permission.MASTER_WRITE

    @property
    def required(self) -> frozenset[ImportField]:
        return frozenset(f.field for f in self.fields if f.required)

    @property
    def mapping_required(self) -> frozenset[ImportField]:
        return REQUIRED_FIELDS[self.kind]

    @property
    def mapping_one_of(self) -> tuple[frozenset[ImportField], ...]:
        return REQUIRED_ONE_OF[self.kind]

    def example(self, field: ImportField) -> str:
        return next((f.example for f in self.fields if f.field is field), "")

    def is_example_row(self, values: Mapping[ImportField, str]) -> bool:
        mark = self.example(self.identity)
        value = values.get(self.identity)
        return bool(mark) and value is not None and value.strip().casefold() == mark.casefold()


EXAMPLE_COMPANY = "Example Buyer Synthetic GmbH"

PARTIES = KindSpec(
    kind=ImportKind.PARTIES,
    identity=F.LEGAL_NAME,
    ai_mapping=True,
    fields=(
        FieldSpec(F.LEGAL_NAME, EXAMPLE_COMPANY, required=True),
        FieldSpec(F.DISPLAY_NAME, "Example Buyer"),
        FieldSpec(F.ROLES, "Customer"),
        FieldSpec(F.COUNTRY, "Germany", required=True),
        FieldSpec(F.TAX_ID, "DE000000000"),
        FieldSpec(F.CONTACT_NAME, "Anna Example"),
        FieldSpec(F.EMAIL, "anna@buyer.example.com"),
        FieldSpec(F.PHONE, "+49 30 12345678"),
        FieldSpec(F.WHATSAPP, ""),
        FieldSpec(F.WEBSITE, "https://buyer.example.com"),
        FieldSpec(F.ADDRESS_LINE1, "Musterstrasse 1"),
        FieldSpec(F.ADDRESS_LINE2, ""),
        FieldSpec(F.CITY, "Hamburg"),
        FieldSpec(F.REGION, "Hamburg"),
        FieldSpec(F.POSTAL_CODE, "20095"),
        FieldSpec(F.DEFAULT_CURRENCY, "EUR"),
        FieldSpec(F.PAYMENT_TERMS_DAYS, "60"),
        FieldSpec(F.NOTES, "Example row: replace it with your data"),
    ),
)

PRODUCTS = KindSpec(
    kind=ImportKind.PRODUCTS,
    identity=F.SKU,
    ai_mapping=True,
    fields=(
        FieldSpec(F.SKU, "EXAMPLE-SKU-1", required=True),
        FieldSpec(F.NAME, "Example cumin seeds", required=True),
        FieldSpec(F.DESCRIPTION, "Machine cleaned, 99% purity"),
        FieldSpec(F.CATEGORY, "Food"),
        FieldSpec(F.HS_CODE, "0909.31"),
        FieldSpec(F.UNIT, "kg"),
        FieldSpec(F.NET_WEIGHT_PER_UNIT, "1"),
        FieldSpec(F.WEIGHT_UNIT, "kg"),
        FieldSpec(F.ORIGIN_COUNTRY, "India"),
        FieldSpec(F.DEFAULT_PACKING, "25 kg bags"),
        FieldSpec(F.IS_DG, "No"),
    ),
)

CONTACTS = KindSpec(
    kind=ImportKind.CONTACTS,
    identity=F.EMAIL,
    ai_mapping=False,
    row_one_of=(frozenset({F.LEGAL_NAME, F.TAX_ID}),),
    fields=(
        FieldSpec(F.LEGAL_NAME, EXAMPLE_COMPANY),
        FieldSpec(F.TAX_ID, ""),
        FieldSpec(F.COUNTRY, "Germany"),
        FieldSpec(F.CONTACT_NAME, "Max Example", required=True),
        FieldSpec(F.TITLE, "Purchasing manager"),
        FieldSpec(F.EMAIL, "max@buyer.example.com"),
        FieldSpec(F.PHONE, "+49 30 12345679"),
        FieldSpec(F.WHATSAPP, ""),
        FieldSpec(F.IS_PRIMARY, "No"),
        FieldSpec(F.NOTES, ""),
    ),
)

EXAMPLE_SKU = "EXAMPLE-SKU-1"
EXAMPLE_ORDER = "EXAMPLE-SO-1"
EXAMPLE_SHIPMENT = "EXAMPLE-SHP-1"
EXAMPLE_INVOICE = "EXAMPLE-INV-1"
EXAMPLE_NOTE = "Example row: replace it with your data"

PRICE_LISTS = KindSpec(
    kind=ImportKind.PRICE_LISTS,
    identity=F.PRICE_LIST_NAME,
    ai_mapping=False,
    group_by=F.PRICE_LIST_NAME,
    group_label="price list",
    group_fields=frozenset(
        {
            F.CURRENCY,
            F.INCOTERM,
            F.INCOTERM_PLACE,
            F.VALID_FROM,
            F.VALID_TO,
            F.BUYER,
            F.BUYER_TAX_ID,
            F.COUNTRIES,
            F.ACTIVE,
        }
    ),
    fields=(
        FieldSpec(F.PRICE_LIST_NAME, "Example price list (synthetic)", required=True),
        FieldSpec(F.CURRENCY, "USD", required=True),
        FieldSpec(F.INCOTERM, "FOB"),
        FieldSpec(F.INCOTERM_PLACE, "Nhava Sheva"),
        FieldSpec(F.VALID_FROM, "01/04/2026"),
        FieldSpec(F.VALID_TO, "31/03/2027"),
        FieldSpec(F.BUYER, EXAMPLE_COMPANY),
        FieldSpec(F.BUYER_TAX_ID, ""),
        FieldSpec(F.COUNTRIES, ""),
        FieldSpec(F.SKU, EXAMPLE_SKU, required=True),
        FieldSpec(F.UNIT, "kg"),
        FieldSpec(F.MOQ, "500"),
        FieldSpec(F.UNIT_PRICE, "2.45", required=True),
        FieldSpec(F.PRICE_BREAKS, "1000=2.40; 5000=2.35"),
        FieldSpec(F.ACTIVE, "Yes"),
        FieldSpec(F.NOTES, EXAMPLE_NOTE),
    ),
)

OPEN_ORDERS = KindSpec(
    kind=ImportKind.OPEN_ORDERS,
    identity=F.ORDER_NUMBER,
    ai_mapping=False,
    row_one_of=(frozenset({F.BUYER, F.BUYER_TAX_ID}),),
    group_by=F.ORDER_NUMBER,
    group_label="order",
    group_fields=frozenset(
        {
            F.BUYER,
            F.BUYER_TAX_ID,
            F.CUSTOMER_PO_NUMBER,
            F.CUSTOMER_PO_DATE,
            F.PI_NUMBER,
            F.PI_DATE,
            F.CURRENCY,
            F.INCOTERM,
            F.INCOTERM_PLACE,
            F.PAYMENT_TERM,
            F.PAYMENT_METHOD,
            F.LATEST_SHIP_DATE,
            F.NOTES,
        }
    ),
    permission=Permission.TRADE_WRITE,
    fields=(
        FieldSpec(F.ORDER_NUMBER, EXAMPLE_ORDER, required=True),
        FieldSpec(F.BUYER, EXAMPLE_COMPANY),
        FieldSpec(F.BUYER_TAX_ID, ""),
        FieldSpec(F.CUSTOMER_PO_NUMBER, "PO-4471"),
        FieldSpec(F.CUSTOMER_PO_DATE, "15/10/2026"),
        FieldSpec(F.PI_NUMBER, ""),
        FieldSpec(F.PI_DATE, ""),
        FieldSpec(F.CURRENCY, "USD", required=True),
        FieldSpec(F.INCOTERM, "FOB", required=True),
        FieldSpec(F.INCOTERM_PLACE, "Nhava Sheva"),
        FieldSpec(F.PAYMENT_TERM, "30% advance, 70% against BL copy"),
        FieldSpec(F.PAYMENT_METHOD, "CAD"),
        FieldSpec(F.LATEST_SHIP_DATE, "31/12/2026"),
        FieldSpec(F.SKU, EXAMPLE_SKU, required=True),
        FieldSpec(F.DESCRIPTION, ""),
        FieldSpec(F.QUANTITY, "10000", required=True),
        FieldSpec(F.UNIT, "kg"),
        FieldSpec(F.UNIT_PRICE, "2.45", required=True),
        FieldSpec(F.SHIPPED_QUANTITY, "4000"),
        FieldSpec(F.NOTES, EXAMPLE_NOTE),
    ),
)

OPEN_SHIPMENTS = KindSpec(
    kind=ImportKind.OPEN_SHIPMENTS,
    identity=F.SHIPMENT_NUMBER,
    ai_mapping=False,
    row_one_of=(frozenset({F.BUYER, F.BUYER_TAX_ID}),),
    group_by=F.SHIPMENT_NUMBER,
    group_label="shipment",
    group_fields=frozenset(
        {
            F.TRADE_DIRECTION,
            F.BUYER,
            F.BUYER_TAX_ID,
            F.ORDER_NUMBER,
            F.MODE,
            F.POL,
            F.POD,
            F.ORIGIN_COUNTRY,
            F.DESTINATION_COUNTRY,
            F.INCOTERM,
            F.INCOTERM_PLACE,
            F.PAYMENT_METHOD,
            F.ETD,
            F.ETA,
            F.CONTAINER_NUMBERS,
            F.BL_NUMBER,
            F.OPS_STATE,
            F.DOCUMENTS_STATE,
            F.MONEY_STATE,
            F.REGULATORY_STATE,
            F.NOTES,
        }
    ),
    permission=Permission.TRADE_WRITE,
    fields=(
        FieldSpec(F.SHIPMENT_NUMBER, EXAMPLE_SHIPMENT, required=True),
        FieldSpec(F.TRADE_DIRECTION, "Export"),
        FieldSpec(F.BUYER, EXAMPLE_COMPANY),
        FieldSpec(F.BUYER_TAX_ID, ""),
        FieldSpec(F.ORDER_NUMBER, EXAMPLE_ORDER),
        FieldSpec(F.MODE, "Sea"),
        FieldSpec(F.POL, "INNSA"),
        FieldSpec(F.POD, "DEHAM"),
        FieldSpec(F.ORIGIN_COUNTRY, "India"),
        FieldSpec(F.DESTINATION_COUNTRY, "Germany", required=True),
        FieldSpec(F.INCOTERM, "FOB", required=True),
        FieldSpec(F.INCOTERM_PLACE, "Nhava Sheva"),
        FieldSpec(F.PAYMENT_METHOD, "CAD", required=True),
        FieldSpec(F.ETD, "20/11/2026"),
        FieldSpec(F.ETA, "18/12/2026"),
        FieldSpec(F.CONTAINER_NUMBERS, "MSCU1234566"),
        FieldSpec(F.BL_NUMBER, "EXAMPLEBL0001"),
        FieldSpec(F.OPS_STATE, "Sailed", required=True),
        FieldSpec(F.DOCUMENTS_STATE, "In progress"),
        FieldSpec(F.MONEY_STATE, "Invoiced"),
        FieldSpec(F.REGULATORY_STATE, "Post shipment"),
        FieldSpec(F.SKU, EXAMPLE_SKU),
        FieldSpec(F.QUANTITY, "3000"),
        FieldSpec(F.UNIT, "kg"),
        FieldSpec(F.NOTES, EXAMPLE_NOTE),
    ),
)

OPEN_INVOICES = KindSpec(
    kind=ImportKind.OPEN_INVOICES,
    identity=F.INVOICE_NUMBER,
    ai_mapping=False,
    row_one_of=(frozenset({F.BUYER, F.BUYER_TAX_ID}),),
    permission=Permission.FINANCE_WRITE,
    fields=(
        FieldSpec(F.INVOICE_NUMBER, EXAMPLE_INVOICE, required=True),
        FieldSpec(F.BUYER, EXAMPLE_COMPANY),
        FieldSpec(F.BUYER_TAX_ID, ""),
        FieldSpec(F.ORDER_NUMBER, EXAMPLE_ORDER),
        FieldSpec(F.SHIPMENT_NUMBER, EXAMPLE_SHIPMENT),
        FieldSpec(F.CURRENCY, "USD", required=True),
        FieldSpec(F.INVOICE_DATE, "22/11/2026", required=True),
        FieldSpec(F.DUE_DATE, "21/01/2027"),
        FieldSpec(F.PAYMENT_TERMS_DAYS, ""),
        FieldSpec(F.INVOICE_AMOUNT, "7350.00", required=True),
        FieldSpec(F.OUTSTANDING_AMOUNT, "5145.00", required=True),
        FieldSpec(F.CUSTOMER_PO_NUMBER, "PO-4471"),
        FieldSpec(F.FX_RATE, "84.25"),
        FieldSpec(F.FX_RATE_DATE, ""),
        FieldSpec(F.NOTES, EXAMPLE_NOTE),
    ),
)

OPEN_REALISATIONS = KindSpec(
    kind=ImportKind.OPEN_REALISATIONS,
    # Real rows name real invoices; the example's own payment reference marks it.
    identity=F.PAYMENT_REFERENCE,
    ai_mapping=False,
    permission=Permission.FINANCE_WRITE,
    fields=(
        FieldSpec(F.INVOICE_NUMBER, EXAMPLE_INVOICE, required=True),
        FieldSpec(F.REALISED_AMOUNT, "2205.00", required=True),
        FieldSpec(F.REALISED_ON, "25/11/2026", required=True),
        FieldSpec(F.PAYMENT_REFERENCE, "SWIFT-REF-0001"),
        FieldSpec(F.REALISATION_STAGE, "Bank advice", required=True),
        FieldSpec(F.STAGE_REFERENCE, "FIRA-0001"),
        FieldSpec(F.STAGE_DATE, "26/11/2026"),
        FieldSpec(F.DECLARATION_NUMBER, "1234567"),
        FieldSpec(F.DECLARATION_DATE, "20/11/2026"),
    ),
)

OPEN_LCS = KindSpec(
    kind=ImportKind.OPEN_LCS,
    identity=F.LC_NUMBER,
    ai_mapping=False,
    permission=Permission.TRADE_WRITE,
    fields=(
        FieldSpec(F.LC_NUMBER, "EXAMPLE-LC-1", required=True),
        FieldSpec(F.APPLICANT, EXAMPLE_COMPANY),
        FieldSpec(F.ISSUING_BANK, "Example Bank AG (synthetic)"),
        FieldSpec(F.CURRENCY, "USD", required=True),
        FieldSpec(F.LC_AMOUNT, "24500.00", required=True),
        FieldSpec(F.TOLERANCE_PLUS, "5"),
        FieldSpec(F.TOLERANCE_MINUS, "5"),
        FieldSpec(F.ISSUE_DATE, "01/10/2026"),
        FieldSpec(F.EXPIRY_DATE, "31/01/2027", required=True),
        FieldSpec(F.EXPIRY_PLACE, "Hamburg"),
        FieldSpec(F.LATEST_SHIP_DATE, "31/12/2026"),
        FieldSpec(F.PRESENTATION_DAYS, "21"),
        FieldSpec(F.PARTIAL_SHIPMENTS, "Allowed"),
        FieldSpec(F.DRAWN_AMOUNT, "7350.00"),
        FieldSpec(F.SETTLED_AMOUNT, "0"),
        FieldSpec(F.LC_STATUS, "Accepted"),
        FieldSpec(F.ORDER_NUMBER, EXAMPLE_ORDER),
        FieldSpec(F.SHIPMENT_NUMBER, ""),
    ),
)

SPECS: dict[ImportKind, KindSpec] = {
    s.kind: s
    for s in (
        PARTIES,
        PRODUCTS,
        CONTACTS,
        PRICE_LISTS,
        OPEN_ORDERS,
        OPEN_SHIPMENTS,
        OPEN_INVOICES,
        OPEN_REALISATIONS,
        OPEN_LCS,
    )
}


def spec_for(kind: ImportKind) -> KindSpec:
    return SPECS[kind]


def label(field: ImportField | None) -> str:
    if field is None:
        return ""
    return copy.IMPORT_FIELD_LABELS[field.value]


def kinds_for(permissions: frozenset[Permission] | set[Permission]) -> frozenset[ImportKind]:
    """The kinds a member with these permissions may import (ADR 0112 §8)."""
    return frozenset(k for k, spec in SPECS.items() if spec.permission in permissions)


def note(kind: ImportKind, field: ImportField) -> str:
    return copy.IMPORT_FIELD_NOTES[kind.value].get(field.value, "")


# --- #316 leads: rows are leads exported from a marketplace; each becomes an enquiry.
LEADS = KindSpec(
    kind=ImportKind.LEADS,
    identity=F.LEAD_REFERENCE,
    ai_mapping=False,
    row_one_of=(frozenset({F.EMAIL, F.PHONE}),),
    permission=Permission.TRADE_WRITE,
    fields=(
        FieldSpec(F.LEAD_SOURCE, ""),
        FieldSpec(F.LEAD_REFERENCE, "EXAMPLE-LEAD-1"),
        FieldSpec(F.CONTACT_NAME, "Omar Synthetic"),
        FieldSpec(F.LEGAL_NAME, "Synthetic Foods LLC"),
        FieldSpec(F.EMAIL, "omar@synthfoods.example.com"),
        FieldSpec(F.PHONE, "+971 4 000 0000"),
        FieldSpec(F.COUNTRY, "AE"),
        FieldSpec(F.NAME, "Cumin seeds"),
        FieldSpec(F.QUANTITY, "2 FCL monthly"),
        FieldSpec(F.MESSAGE, "Need 2 FCL cumin seeds monthly"),
    ),
)
SPECS[ImportKind.LEADS] = LEADS
