"""South Africa: export and import declaration schemas (ADR 0098).

The declarant (the company or its clearing agent) lodges a goods declaration with SARS customs by
EDI or on eFiling (the SAD 500 form on paper); SARS answers with customs status messages (CUSRES)
and, on release, a release notification. We record what was lodged and what customs did. Nothing
here files anything.

Read on 2026-12-05 (every datum stays `to_verify` until a South African customs broker signs it
off):
- SARS SC-CF-55-A01 Completion of Goods Declarations, external annexure, revision 6 (effective 14
  August 2026): §1.2 District Office Code (AN 3, where the goods are released), §1.5 MRN (office of
  entry AN 3 + date CCYYMMDD + number N 7; its example has 8), §1.6 Procedure Category Code (A to
  L), §1.13 Port of Destination/Exit (AN 3, SAD box 29), §1.15.1 / §1.16.1 importer and exporter
  code (N 8, the customs client number), §4.5 Tariff Code (N 9, SAD box 33A: "Until implementation
  of the new Customs Tariff check digits must be inserted"), §4.7-4.8 statistical quantity and its
  unit code (AN 2), §4.15 Customs Value (whole rand, at least R1), §4.21-4.22 requested and
  previous procedure codes (N 2 each).
- SARS SC-CF-55-A03 CPC Combination Matrix, external annexure, revision 4 (effective 30 March
  2026): CPCs written as the procedure category, the requested and the previous procedure, e.g.
  H 60-00 (outright export of free circulation goods), A 11-00 (home use).
- SARS SC-CF-55 Goods Declaration, external policy, revision 14 (effective 14 August 2026),
  EDI submissions: "DPS sends a Customs Notification (CN 1) and CUSRES 1 (release) message".
- SARS SC-CF-55-A09 Customs Status Response Messages, external annexure, revision 4 (effective
  30 March 2026): status 1 Release, 27 Accept amendment, 41 Entry Exit (a truck has exited a land
  port).
- Customs and Excise Act Schedule 1 Part 1 (SARS consolidation dated 2026-11-13): each 8-digit
  tariff subheading has a one-digit "CD" column. SARS publishes no algorithm for it, so the
  check digit is checked on shape only (register item ZA-TARIFF-CHECK-DIGIT stays open).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from decimal import Decimal, InvalidOperation
from typing import Final

from app.core import copy
from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    DeclarationSchema,
    EventKind,
    FieldSpec,
    error,
)
from app.packs.facts import Provenance, to_verify
from app.packs.za.facts import SCHEDULE_1, SCHEDULE_1_READ
from app.packs.za.registrations import GOODS_DECLARATIONS, validate_customs_client
from app.validators.hs import normalize_hs_code, validate_hs_code

ACCESSED: Final = "2026-12-05"
GOODS_DECLARATIONS_READ: Final = (
    "SARS SC-CF-55-A01 Completion of Goods Declarations external annexure rev 6 (effective "
    f"14 August 2026) §§1.2, 1.5, 1.6, 1.13, 1.15-1.16, 4.5, 4.7-4.8, 4.15, 4.21-4.22, accessed "
    f"{ACCESSED}"
)
CPC_MATRIX: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Ops/Policies/"
    "SC-CF-55-A03-CPC-Combination-Matrix-External-Annexure.pdf"
)
CPC_MATRIX_READ: Final = (
    f"SARS SC-CF-55-A03 CPC Combination Matrix external annexure rev 4 (effective 30 March 2026), "
    f"accessed {ACCESSED}"
)
GOODS_DECLARATION_POLICY: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Ops/Policies/"
    "SC-CF-55-Goods-Declaration-External-Policy.pdf"
)
GOODS_DECLARATION_POLICY_READ: Final = (
    "SARS SC-CF-55 Goods Declaration external policy rev 14 (effective 14 August 2026), EDI "
    f"submissions (CN 1 and CUSRES 1 release), accessed {ACCESSED}"
)
# The FAQ answers for the customs client code: SARS does not share the algorithm or its "check
# digit modulus rules", and tariff questions are sent to the Schedule 1 headings. No SARS page
# gives a rule for the Schedule 1 CD column either, hence the shape-only tariff heading.
CHECK_DIGIT_FAQ: Final = "https://www.sars.gov.za/faq/how-can-i-calculate-customs-code-check-digit/"
CHECK_DIGIT_FAQ_READ: Final = (
    "SARS FAQ How can I calculate customs code check digit (the algorithm and its check digit "
    f"modulus rules are not shared), accessed {ACCESSED}"
)
STATUS_MESSAGES: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Ops/Policies/"
    "SC-CF-55-A09-Customs-Status-Response-Messages-External-Annexure.pdf"
)
STATUS_MESSAGES_READ: Final = (
    "SARS SC-CF-55-A09 Customs Status Response Messages external annexure rev 4 (effective "
    f"30 March 2026), statuses 1, 27 and 41, accessed {ACCESSED}"
)

# What each datum rests on (TICKET_STANDARD §10, ADR 0230). The register entries ZA-DECLARATION-*
# and ZA-TARIFF-* in docs/reference/verify_register.yaml carry the same items.
PROVENANCE: Final[dict[str, Provenance]] = {
    "declarations": to_verify(
        GOODS_DECLARATIONS,
        GOODS_DECLARATIONS_READ,
        what=(
            "Customs broker, South Africa: a goods declaration is identified by its MRN (office "
            "of entry, date CCYYMMDD, number) and lodged at a 3-character district office, "
            "where the goods are released; the importer or exporter code is the 8-digit customs "
            "client number."
        ),
    ),
    "customs_procedure_code": to_verify(
        CPC_MATRIX,
        CPC_MATRIX_READ,
        GOODS_DECLARATIONS,
        GOODS_DECLARATIONS_READ,
        what=(
            "Customs broker, South Africa: the CPC is the procedure category letter (A to L) with "
            "the requested and the previous procedure (2 digits each), written H 60-00."
        ),
    ),
    "ports": to_verify(
        GOODS_DECLARATIONS,
        GOODS_DECLARATIONS_READ,
        what=(
            "Customs broker, South Africa: the port of exit of an export, and the port of entry "
            "of an import (SAD box 29, office of entry/exit), are 3-character SARS office codes."
        ),
    ),
    "tariff_heading": to_verify(
        SCHEDULE_1,
        SCHEDULE_1_READ,
        GOODS_DECLARATIONS,
        GOODS_DECLARATIONS_READ,
        CHECK_DIGIT_FAQ,
        CHECK_DIGIT_FAQ_READ,
        what=(
            "Customs broker, South Africa: a declaration line's tariff code is the 8-digit "
            "subheading of Schedule 1 followed by its check digit (CD column), 9 digits; SARS "
            "publishes no rule to compute the check digit."
        ),
    ),
    "line_values": to_verify(
        GOODS_DECLARATIONS,
        GOODS_DECLARATIONS_READ,
        what=(
            "Customs broker, South Africa: the statistical unit is the 2-character code of "
            "SC-CF-55-A06 for the tariff's unit, and the line's customs value is whole rand, at "
            "least R1."
        ),
    ),
    "release": to_verify(
        GOODS_DECLARATION_POLICY,
        GOODS_DECLARATION_POLICY_READ,
        STATUS_MESSAGES,
        STATUS_MESSAGES_READ,
        what=(
            "Customs broker, South Africa: customs releases the goods with a CUSRES 1 (release) "
            "message and a customs notification (CN1), and that release clears the declaration."
        ),
    ),
    "exit": to_verify(
        STATUS_MESSAGES,
        STATUS_MESSAGES_READ,
        GOODS_DECLARATION_POLICY,
        GOODS_DECLARATION_POLICY_READ,
        what=(
            "Customs broker, South Africa: an export has left South Africa when the outbound "
            "manifest acquits it (sea, air) or the truck exits a land port (CUSRES 41)."
        ),
    ),
}

# --------------------------------------------------------------------------------------------
# Field shapes

_CODE_SEPARATORS = re.compile(r"[\s.\-/]+")
OFFICE_RE: Final = re.compile(r"[A-Z0-9]{3}")
CPC_RE: Final = re.compile(r"([A-L])\s*(\d{2})\s*-?\s*(\d{2})")
UNIT_RE: Final = re.compile(r"[A-Z0-9]{2}")
SUBHEADING_DIGITS: Final = 8
# TODO(verify): the tariff heading's check digit is checked on shape only: SARS publishes no
# algorithm for the CD column of Schedule 1, so any digit is accepted after the 8-digit subheading.
HEADING_DIGITS: Final = SUBHEADING_DIGITS + 1


def _invalid(label: str, hint: str) -> str:
    return copy.CUSTOMS_ISSUES["field_invalid"].format(label=label, hint=hint)


def _office(label: str, hint: str) -> Callable[[str], tuple[str | None, str | None]]:
    def run(raw: str) -> tuple[str | None, str | None]:
        code = raw.strip().upper()
        return (code, None) if OFFICE_RE.fullmatch(code) else (None, _invalid(label, hint))

    return run


def _client_number(raw: str) -> tuple[str | None, str | None]:
    result = validate_customs_client(raw)
    return (result.value, None) if result.ok else (None, result.message)


CPC_LABEL: Final = "Customs procedure code (CPC)"
CPC_HINT: Final = (
    "the procedure category (A to L), the requested and the previous procedure, e.g. H 60-00 "
    "(outright export) or A 11-00 (home use)"
)


def normalise_cpc(raw: str) -> tuple[str | None, str | None]:
    """'h6000', 'H 60 00', 'H60-00' -> 'H 60-00'."""
    match = CPC_RE.fullmatch(raw.strip().upper())
    if match is None:
        return None, _invalid(CPC_LABEL, CPC_HINT)
    category, requested, previous = match.groups()
    return f"{category} {requested}-{previous}", None


HEADING_LABEL: Final = "Tariff heading and check digit"
HEADING_HINT: Final = (
    "the 8-digit subheading and its check digit from Schedule 1, e.g. 2914.11.00 1 (9 digits)"
)


def normalise_tariff_heading(raw: str) -> tuple[str | None, str | None]:
    """'2914.11.00 1' / '2914.11.00-1' / '291411001' -> '291411001'. Shape only: 8 digits of a
    valid chapter plus one check digit."""
    digits = _CODE_SEPARATORS.sub("", raw)
    if len(digits) != HEADING_DIGITS or not (digits.isascii() and digits.isdigit()):
        return None, _invalid(HEADING_LABEL, HEADING_HINT)
    subheading = validate_hs_code(
        digits[:SUBHEADING_DIGITS],
        lengths=(SUBHEADING_DIGITS,),
        schedule="Schedule 1",
        allow_national_chapters=True,
    )
    if not subheading.ok:
        return None, subheading.message
    return digits, None


UNIT_LABEL: Final = "Statistical unit"
UNIT_HINT: Final = "the 2-character unit code for the tariff's statistical unit, e.g. KG or NO"


def _unit(raw: str) -> tuple[str | None, str | None]:
    code = raw.strip().upper()
    return (code, None) if UNIT_RE.fullmatch(code) else (None, _invalid(UNIT_LABEL, UNIT_HINT))


# --------------------------------------------------------------------------------------------
# Fields

CLIENT_HINT: Final = "8 digits, as allocated by SARS customs (not the general code 70707070)"
OFFICE_HINT: Final = "the 3-character SARS office code, e.g. DBN"

# The customs client number is the importer code (SAD box 8B) and the exporter code (box 2B). Not
# required: an unregistered trader is identified by other details (§1.14).
IMPORTER_CODE: Final = FieldSpec(
    "customs_client_number",
    "Importer code (customs client number)",
    FieldKind.TEXT,
    hint=CLIENT_HINT,
    max_length=20,
    normalise=_client_number,
)
EXPORTER_CODE: Final = FieldSpec(
    "customs_client_number",
    "Exporter code (customs client number)",
    FieldKind.TEXT,
    hint=CLIENT_HINT,
    max_length=20,
    normalise=_client_number,
)
CPC: Final = FieldSpec(
    "customs_procedure_code",
    CPC_LABEL,
    FieldKind.TEXT,
    hint=CPC_HINT,
    max_length=12,
    normalise=normalise_cpc,
)
# TODO(verify): the port of entry of an import is the office of entry in SAD box 29, a
# 3-character SARS office code like the port of exit.
PORT_OF_ENTRY: Final = FieldSpec(
    "port_of_entry",
    "Port of entry",
    FieldKind.TEXT,
    hint=OFFICE_HINT,
    max_length=8,
    normalise=_office("Port of entry", OFFICE_HINT),
)
PORT_OF_EXIT: Final = FieldSpec(
    "port_of_exit",
    "Port of exit",
    FieldKind.TEXT,
    hint=f"{OFFICE_HINT}; a land border post's own code, e.g. KFN",
    max_length=8,
    normalise=_office("Port of exit", OFFICE_HINT),
)

TARIFF_HEADING: Final = FieldSpec(
    "tariff_heading",
    HEADING_LABEL,
    FieldKind.TEXT,
    hint=HEADING_HINT,
    max_length=20,
    normalise=normalise_tariff_heading,
)
STATISTICAL_UNIT: Final = FieldSpec(
    "statistical_unit",
    UNIT_LABEL,
    FieldKind.TEXT,
    hint=UNIT_HINT,
    max_length=4,
    normalise=_unit,
)
LINE_CUSTOMS_VALUE: Final = FieldSpec(
    "customs_value",
    "Customs value (ZAR, whole rand)",
    FieldKind.DECIMAL,
    hint="whole rand, at least R1",
)
LINE_FIELDS: Final = (TARIFF_HEADING, STATISTICAL_UNIT, LINE_CUSTOMS_VALUE)


# --------------------------------------------------------------------------------------------
# Cross-field rules


def tariff_heading_agrees(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """A line's tariff code (8 digits, or 9 with the check digit) and its tariff heading name the
    same subheading."""
    for line in d.lines:
        heading = line.data.get("tariff_heading")
        if not line.tariff_code or not isinstance(heading, str):
            continue
        code = normalize_hs_code(line.tariff_code)
        if heading.startswith(code):
            continue
        if len(code) == HEADING_DIGITS and code[:SUBHEADING_DIGITS] == heading[:SUBHEADING_DIGITS]:
            message = (
                f"The tariff heading {heading} and the line's tariff code {code} have different "
                "check digits: enter the same check digit in both."
            )
        else:
            message = (
                f"The tariff heading {heading} doesn't match the line's tariff code {code}: "
                "enter the same subheading in both."
            )
        yield error(f"lines.{line.line_no}.data.tariff_heading", "tariff_heading_mismatch", message)


def customs_value_whole_rand(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """SAD box 42: the customs value is whole rand, no cents, at least R1."""
    for line in d.lines:
        raw = line.data.get("customs_value")
        if not isinstance(raw, str):
            continue
        try:
            value = Decimal(raw)
        except InvalidOperation:  # already refused by the field check
            continue
        if value < 1 or value != value.to_integral_value():
            yield error(
                f"lines.{line.line_no}.data.customs_value",
                "customs_value_whole_rand",
                "The customs value is entered in whole rand, no cents, and is at least R1.",
            )


RULES: Final = (tariff_heading_agrees, customs_value_whole_rand)

# --------------------------------------------------------------------------------------------
# Events

# SC-CF-55: "DPS sends a Customs Notification (CN 1) and CUSRES 1 (release) message".
RELEASED: Final = EventKind(
    "released",
    "Release notification (CN1)",
    CustomsEffect.CLEARED,
    ref_label="Release notification reference",
    ref_required=True,
)
# TODO(verify): an export has exited when the outbound manifest acquits it (sea, air) or the
# truck exits a land port (CUSRES 41 Entry Exit).
EXITED: Final = EventKind(
    "exited",
    "Goods exited South Africa",
    CustomsEffect.EXITED,
    ref_label="Manifest or exit reference",
)
AMENDMENT: Final = EventKind(
    "amendment",
    "Amendment accepted (CUSRES 27)",
    CustomsEffect.AMENDED,
    ref_label="Amendment reference",
)

# --------------------------------------------------------------------------------------------
# Schemas

# A01 §§1.5, 1.11: "Office Of Entry (AN3) Date (CCYYMMDD) (N8) Number (N7)", yet §1.5's own
# example (DBN2026052312345678) has 8 digits after the date, so 7 or 8 are usual (a warning only).
MRN_USUAL: Final = r"[A-Za-z0-9]{3}\d{8}\d{7,8}"
MRN_HINT: Final = (
    "the MRN: office of entry (3 characters), date (CCYYMMDD) and number, e.g. DBN202611270123456"
)
EXPORT_DECLARATION: Final = DeclarationSchema(
    number_label="MRN",
    number_usual=MRN_USUAL,
    number_hint=MRN_HINT,
    office_label="District office code",
    office_pattern=OFFICE_RE.pattern,
    office_hint=OFFICE_HINT,
    office_required_to_file=True,
    value_basis="FOB",
    value_basis_label="Customs value (FOB)",
    fields=(EXPORTER_CODE, CPC, PORT_OF_EXIT),
    line_fields=LINE_FIELDS,
    events=(RELEASED, EXITED, AMENDMENT),
    rules=RULES,
    notes=(
        "Your clearing agent lodges the export declaration with SARS customs (EDI or eFiling) "
        "under your exporter code; record its MRN and date here, then the release and the exit.",
        "The export declaration and the proof that the goods left are the official proof of "
        "export that zero-rates the sale for VAT: keep them with the invoice.",
    ),
)

IMPORT_DECLARATION: Final = DeclarationSchema(
    number_label="MRN",
    number_usual=MRN_USUAL,
    number_hint=MRN_HINT,
    office_label="District office code",
    office_pattern=OFFICE_RE.pattern,
    office_hint=OFFICE_HINT,
    office_required_to_file=True,
    value_basis="FOB",
    value_basis_label="Customs value (FOB)",
    fields=(IMPORTER_CODE, CPC, PORT_OF_ENTRY),
    line_fields=LINE_FIELDS,
    events=(RELEASED, AMENDMENT),
    rules=RULES,
    notes=(
        "South Africa values imports FOB: transport and insurance to South Africa stay out of "
        "the customs value.",
        "Import VAT is 15% of the added tax value: the customs value plus 10% of it plus the "
        "duties (no 10% for goods originating in and imported from Botswana, Lesotho, Namibia "
        "or Eswatini).",
    ),
)
