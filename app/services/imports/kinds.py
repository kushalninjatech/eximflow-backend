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

SPECS: dict[ImportKind, KindSpec] = {s.kind: s for s in (PARTIES, PRODUCTS, CONTACTS)}


def spec_for(kind: ImportKind) -> KindSpec:
    return SPECS[kind]


def label(field: ImportField | None) -> str:
    if field is None:
        return ""
    return copy.IMPORT_FIELD_LABELS[field.value]


def note(kind: ImportKind, field: ImportField) -> str:
    return copy.IMPORT_FIELD_NOTES[kind.value].get(field.value, "")
