"""European Union: the export declaration schema (AES) shared by every member state (ADR 0330).

An export from the EU is declared in the Automated Export System (AES) of the member state of
export (column B1 of the UCC data requirements; B4 for dispatch to special fiscal territories).
Customs accepts it under an 18-character MRN, releases the goods for export and, once the office
of exit confirms the goods left, sends the exit results to the declarant. Those exit results are
the evidence for the VAT exemption of exports (Directive 2006/112/EC art. 146; what each member
state accepts is its own rule, see the EU pack's EXPORT_EXEMPT evidence). We record what the
customs broker filed and what customs did; nothing here files anything.

Read on 2026-12-04 (every datum below stays `to_verify` until a customs broker signs it off):
- Implementing Regulation (EU) 2021/235, Annex I (= Annex B to Implementing Regulation (EU)
  2015/2447, formats and codes): the MRN layout (D.E. 12 01 001 000, previous document) and its
  procedure identifier table, declaration types (D.E. 11 01), procedure (D.E. 11 09: requested
  procedure 11 09 001 + previous procedure 11 09 002, 2 + 2 digits), additional procedure
  (D.E. 11 10), delivery terms (D.E. 14 01), location of goods (D.E. 16 15) and the customs offices
  of exit (D.E. 17 01) and of export (D.E. 17 02), whose reference numbers are an8. Its Annex II
  (= Annex C, the transitional formats) gives the dataset columns each procedure letter belongs
  to. EUR-Lex returned empty pages; the text was read from the EU Publications Office copy of the
  Official Journal (L 63, 23.2.2021).
- Irish Revenue, AES Trader Guide - UCC Final Mode v1.0 (06/08/2026), AES Code Lists v7.30 and AES
  Message Structures v7.32: a member state's B1 implementation of the same EUCDM data (formats,
  requested procedures per dataset, IE529 release for export, IE599 export notification).
- European Commission, AES page: the office of exit informs the office of export of the exit.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Final

from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    DeclarationSchema,
    EventKind,
    FieldSpec,
    FieldValue,
    error,
    warn,
)
from app.packs.eu.vat import validate_eori
from app.packs.facts import Provenance, to_verify

READ_ON: Final = "read 2026-12-04"
ANNEX_B: Final = (
    "https://publications.europa.eu/resource/cellar/2f5738b4-7579-11eb-9ac9-01aa75ed71a1.0006.03/"
    f"DOC_1 (Implementing Regulation (EU) 2021/235, Annex I = Annex B to IR 2015/2447; {READ_ON})"
)
ANNEX_B_ELI: Final = "https://eur-lex.europa.eu/eli/reg_impl/2021/235/oj"
AES_TRADER_GUIDE: Final = (
    "https://www.revenue.ie/en/online-services/support/software-developers/documents/aes/"
    f"aes-export-trader-guide1.pdf (AES Trader Guide - UCC Final Mode v1.0; {READ_ON})"
)
AES_CODE_LISTS: Final = (
    "https://www.revenue.ie/en/online-services/support/software-developers/documents/aes/"
    f"aes-codelists.pdf (AES Code Lists v7.30; {READ_ON})"
)
AES_MESSAGES: Final = (
    "https://www.revenue.ie/en/online-services/support/software-developers/documents/aes/"
    f"aes-message-structures.pdf (AES Message Structures v7.32: IE529, IE599; {READ_ON})"
)
EC_AES: Final = (
    "https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/"
    f"automated-export-system-aes_en ({READ_ON})"
)

# ---------------------------------------------------------------------------------------------
# The MRN (Annex B, D.E. 12 01 001 000): year n2 + country a2 + unique id an12 + procedure identifier a1 +
# check digit an1. National administrations may put their office reference in the first six
# characters of the unique id. The annex says the check digit covers the whole MRN but doesn't
# give the algorithm, so the 18th character is checked for its shape only.
# TODO(verify): the MRN check digit algorithm (DDNTA / AES functional specification).
MRN: Final = r"\d{2}[A-Z]{2}[A-Z0-9]{12}[A-Z][A-Z0-9]"
MRN_HINT: Final = (
    "18 characters: year (2 digits), country (2 letters), 12 letters or digits, the procedure "
    "letter and a check character, e.g. 26DE123456789012A3"
)

# Annex B, D.E. 12 01 001 000: "Codes to be used in field 4 Procedure identifier", every letter of
# the table as it stands (OJ L 63, 23.2.2021). Any other letter isn't a procedure identifier.
# TODO(verify): the MRN procedure identifier table against the consolidated Annex B.
PROCEDURE_IDENTIFIERS: Final[dict[str, str]] = {
    "A": "export only",
    "B": "export and exit summary declaration",
    "C": "exit summary declaration only",
    "D": "re-export notification",
    "E": "dispatch of goods in relation with special fiscal territories",
    "J": "transit declaration only",
    "K": "transit declaration and exit summary declaration",
    "L": "transit declaration and entry summary declaration",
    "M": "transit declaration and exit summary declaration and entry summary declaration",
    "P": "proof of the customs status of Union goods or customs goods manifest",
    "R": "import declaration only",
    "S": "import declaration and entry summary declaration",
    "T": "entry summary declaration only",
    "U": "temporary storage declaration",
    "V": "introduction of goods in relation with special fiscal territories",
    "W": "temporary storage declaration and entry summary declaration",
    "Z": "arrival notification",
}
# The export letters and their datasets (Annex B to DA 2015/2446): A export only (B1, B2, B3, C1),
# B the same combined with an exit summary (A1 or A2), E dispatch to special fiscal territories
# (B4). The dataset columns are those the transitional table gives for the same letters (Annex C,
# IR 2021/235 Annex II); its A, B and E read the same as Annex B's.
EXPORT_LETTERS: Final = frozenset("ABE")
# Declaration type (D.E. 11 01): EX for B1, B2 and C1; CO for B3 and B4. A and B cover both
# (B3 is CO); E is B4 only, so it goes with CO.
LETTERS_BY_TYPE: Final[dict[str, frozenset[str]]] = {
    "EX": frozenset("AB"),
    "CO": frozenset("ABE"),
}
# TODO(verify): declaration types EX and CO for an export; EU isn't in the Annex B code list.
DECLARATION_TYPES: Final = (
    ("EX", "EX: export or re-export outside the customs territory of the Union"),
    ("CO", "CO: Union goods to or from special fiscal territories, or warehoused for refunds"),
)

# Procedure (D.E. 11 09): requested procedure (11 09 001, 2 digits) followed by the previous
# procedure (11 09 002, 2 digits).
# Requested procedures per export dataset (AES Trader Guide §3): B1 and C1 10, 11, 23, 31; B2 21,
# 22; B3 76, 77; B4 10. Others are a warning, not an error: national lists may add codes.
# TODO(verify): the requested procedures an export declaration takes.
PROCEDURE_CODE: Final = r"\d{4}"
EXPORT_REQUESTED_PROCEDURES: Final[dict[str, str]] = {
    "10": "Permanent export",
    "11": "Export of compensating products from equivalent goods under inward processing",
    "21": "Temporary export under outward processing",
    "22": "Temporary export other than outward processing",
    "23": "Temporary export for return in the unaltered state",
    "31": "Re-export",
    "76": "Customs warehousing with advance payment of export refunds",
    "77": "Export warehouse or free zone with advance payment of export refunds",
}
# Additional procedure (D.E. 11 10): an3, Union codes (Axx inward processing ... Fxx other) or a
# member state's national codes. Supporting document type (D.E. 12 03 002): an4.
# TODO(verify): additional procedure and supporting document code shapes (an3, an4).
ADDITIONAL_PROCEDURE: Final = re.compile(r"[A-Z0-9]{3}")
SUPPORTING_DOCUMENT: Final = re.compile(r"[A-Z0-9]{4}")

# Customs office references: office of exit D.E. 17 01, office of export D.E. 17 02. Both reference
# numbers (17 01 001 000, 17 02 001 000) are an8 with the structure Title II gives under
# 17 01 001 000: the country (2 letters) then six characters for the office, e.g. DE004851.
# TODO(verify): customs office reference numbers are 2 letters + 6 letters or digits.
OFFICE: Final = r"[A-Z]{2}[A-Z0-9]{6}"
OFFICE_HINT: Final = "8 characters: country code + 6 letters or digits, e.g. DE004851"

# Delivery terms (D.E. 14 01 035): Incoterms 2020 codes, DAT (Incoterms 2010) and XXX.
# TODO(verify): the Incoterm codes Annex B accepts in the delivery terms.
DELIVERY_TERMS: Final = (
    ("EXW", "EXW Ex works"),
    ("FCA", "FCA Free carrier"),
    ("CPT", "CPT Carriage paid to"),
    ("CIP", "CIP Carriage and insurance paid to"),
    ("DPU", "DPU Delivered at place unloaded"),
    ("DAP", "DAP Delivered at place"),
    ("DDP", "DDP Delivered duty paid"),
    ("DAT", "DAT Delivered at terminal (Incoterms 2010)"),
    ("FAS", "FAS Free alongside ship"),
    ("FOB", "FOB Free on board"),
    ("CFR", "CFR Cost and freight"),
    ("CIF", "CIF Cost, insurance and freight"),
    ("XXX", "XXX Other delivery terms"),
)

# The Combined Nomenclature code: HS sub-heading (6) + 2 CN digits (D.E. 18 09 056 + 057). Net
# mass in kg (18 01), statistical value (99 06) and location of goods (16 15) are recorded as given.
# TODO(verify): goods item data (CN 8 digits, net mass kg, statistical value) and location of goods.
CN_CODE: Final = r"\d{8}"

# What each datum rests on (TICKET_STANDARD §10, ADR 0230). The register entries EU-EXPORT-* in
# docs/reference/verify_register.yaml carry the same items for the expert who signs them off.
PROVENANCE: Final[dict[str, Provenance]] = {
    "mrn_layout": to_verify(
        ANNEX_B,
        ANNEX_B_ELI,
        what=(
            "Customs broker (EU): the 18-character MRN layout (year, country, 12-character unique "
            "id, procedure letter, check character) against the consolidated Annex B."
        ),
    ),
    "procedure_identifier": to_verify(
        ANNEX_B,
        ANNEX_B_ELI,
        what=(
            "Customs broker (EU): procedure letters A, B and E mark export declarations, E goes "
            "with declaration type CO, and the full letter table of D.E. 12 01 001 000 is current."
        ),
    ),
    "check_character": to_verify(
        ANNEX_B,
        what=(
            "Customs broker (EU): the check digit algorithm of the MRN; Annex B only says it "
            "covers the whole MRN, so only its shape is checked."
        ),
    ),
    "declaration_type": to_verify(
        ANNEX_B,
        AES_CODE_LISTS,
        what=(
            "Customs broker (EU): an export declaration's type is EX (B1, B2, C1) or CO (B3, B4); "
            "EU is not in the current code list."
        ),
    ),
    "procedure_code": to_verify(
        ANNEX_B,
        AES_TRADER_GUIDE,
        AES_CODE_LISTS,
        what=(
            "Customs broker (EU): the procedure (D.E. 11 09) is requested + previous procedure "
            "(4 digits, e.g. 1000) and the requested procedures per export dataset."
        ),
    ),
    "additional_procedure": to_verify(
        ANNEX_B,
        AES_TRADER_GUIDE,
        what=(
            "Customs broker (EU): additional procedure codes are 3 letters or digits (Union or "
            "national codes)."
        ),
    ),
    "customs_offices": to_verify(
        ANNEX_B,
        AES_TRADER_GUIDE,
        what=(
            "Customs broker (EU): office of export (D.E. 17 02) and office of exit (D.E. 17 01) "
            "references are an8, the country code followed by 6 characters."
        ),
    ),
    "location_of_goods": to_verify(
        ANNEX_B,
        AES_TRADER_GUIDE,
        what=(
            "Customs broker (EU): location of goods (type A-D, qualifier T-Z, identifier) is "
            "recorded as the broker wrote it."
        ),
    ),
    "delivery_terms": to_verify(
        ANNEX_B,
        AES_TRADER_GUIDE,
        what="Customs broker (EU): the Incoterm codes the delivery terms take, including XXX.",
    ),
    "goods_items": to_verify(
        ANNEX_B,
        AES_TRADER_GUIDE,
        what=(
            "Customs broker (EU): CN code (8 digits), net mass in kg, statistical value and "
            "supporting document type codes (an4) per goods item."
        ),
    ),
    "events": to_verify(
        AES_MESSAGES,
        EC_AES,
        what=(
            "Customs broker (EU): release for export (IE529) clears the declaration and the exit "
            "results (IE599, by MRN) mark the exit used as VAT export evidence."
        ),
    ),
}


def _normaliser(
    run: Callable[[str], str | None], problem: str
) -> Callable[[str], tuple[str | None, str | None]]:
    def normalise(raw: str) -> tuple[str | None, str | None]:
        value = run(raw)
        return (value, None) if value is not None else (None, problem)

    return normalise


def _upper(raw: str) -> str | None:
    return raw.strip().upper()


def _no_spaces(raw: str) -> str | None:
    """'10 00' as printed on the declaration is the procedure 1000."""
    return raw.replace(" ", "")


def _codes(pattern: re.Pattern[str]) -> Callable[[str], str | None]:
    """A list of codes separated by spaces or commas, upper-cased, each listed once."""

    def run(raw: str) -> str | None:
        codes = list(dict.fromkeys(c for c in re.split(r"[\s,;]+", raw.upper()) if c))
        if not codes or not all(pattern.fullmatch(c) for c in codes):
            return None
        return " ".join(codes)

    return run


def _eori(raw: str) -> tuple[str | None, str | None]:
    result = validate_eori(raw)
    return (result.value, None) if result.ok else (None, result.message)


EXPORT_FIELDS: Final = (
    FieldSpec(
        "declaration_type",
        "Declaration type",
        FieldKind.CHOICE,
        choices=DECLARATION_TYPES,
        hint="EX for an export; CO for special fiscal territories",
    ),
    FieldSpec(
        "procedure_code",
        "Procedure",
        FieldKind.TEXT,
        pattern=PROCEDURE_CODE,
        hint="4 digits: requested + previous procedure, e.g. 1000",
        max_length=5,
        normalise=_normaliser(_no_spaces, "Give the procedure as 4 digits, e.g. 1000."),
    ),
    FieldSpec(
        "additional_procedure_codes",
        "Additional procedures",
        FieldKind.TEXT,
        hint="3-character codes separated by spaces",
        max_length=200,
        normalise=_normaliser(
            _codes(ADDITIONAL_PROCEDURE),
            "Additional procedure codes are 3 letters or digits each, separated by spaces.",
        ),
    ),
    FieldSpec(
        "office_of_export",
        "Customs office of export",
        FieldKind.TEXT,
        pattern=OFFICE,
        hint=OFFICE_HINT,
        max_length=8,
        normalise=_normaliser(_upper, "Give the customs office reference."),
    ),
    FieldSpec(
        "office_of_exit",
        "Customs office of exit",
        FieldKind.TEXT,
        pattern=OFFICE,
        hint=OFFICE_HINT,
        max_length=8,
        normalise=_normaliser(_upper, "Give the customs office reference."),
    ),
    FieldSpec(
        "location_of_goods",
        "Location of goods",
        FieldKind.TEXT,
        hint="where customs can examine the goods, as on the declaration",
        max_length=200,
    ),
    FieldSpec(
        "delivery_terms",
        "Delivery terms (Incoterm)",
        FieldKind.CHOICE,
        choices=DELIVERY_TERMS,
    ),
    FieldSpec(
        "exporter_eori",
        "Exporter EORI",
        FieldKind.TEXT,
        hint="country code + up to 15 letters or digits",
        max_length=17,
        normalise=_eori,
    ),
)

EXPORT_LINE_FIELDS: Final = (
    FieldSpec(
        "commodity_code",
        "Commodity code (CN)",
        FieldKind.TEXT,
        pattern=CN_CODE,
        hint="8 digits of the Combined Nomenclature",
        max_length=8,
    ),
    FieldSpec(
        "procedure_code",
        "Procedure",
        FieldKind.TEXT,
        pattern=PROCEDURE_CODE,
        hint="4 digits: requested + previous procedure, e.g. 1000",
        max_length=5,
        normalise=_normaliser(_no_spaces, "Give the procedure as 4 digits, e.g. 1000."),
    ),
    FieldSpec("net_mass_kg", "Net mass (kg)", FieldKind.DECIMAL),
    FieldSpec("statistical_value", "Statistical value", FieldKind.DECIMAL),
    FieldSpec(
        "supporting_documents",
        "Supporting documents",
        FieldKind.TEXT,
        hint="document type codes (4 characters) separated by spaces",
        max_length=200,
        normalise=_normaliser(
            _codes(SUPPORTING_DOCUMENT),
            "Supporting document codes are 4 letters or digits each, separated by spaces.",
        ),
    ),
)


def procedure_letter(number: str | None) -> str | None:
    """The MRN's procedure identifier (17th character), when the number has the MRN's length."""
    return number[16] if number is not None and len(number) == 18 else None


def mrn_procedure_letter_matches(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The MRN's procedure letter is an export one (A, B or E) and fits the declaration type: E
    (dispatch to special fiscal territories, column B4) goes with CO, not EX."""
    letter = procedure_letter(d.number)
    if letter is None:
        return
    if letter not in EXPORT_LETTERS:
        meaning = PROCEDURE_IDENTIFIERS.get(letter)
        found = f"marks {meaning}" if meaning else "isn't a procedure letter"
        yield error(
            "number",
            "mrn_procedure_letter",
            f"The MRN's procedure letter {letter} {found}. An export declaration's MRN has A "
            "(export only), B (export and exit summary) or E (special fiscal territories).",
        )
        return
    kind = d.data.get("declaration_type")
    if isinstance(kind, str) and letter not in LETTERS_BY_TYPE.get(kind, EXPORT_LETTERS):
        yield error(
            "data.declaration_type",
            "mrn_procedure_letter_mismatch",
            f"The MRN's procedure letter {letter} ({PROCEDURE_IDENTIFIERS[letter]}) doesn't fit "
            f"declaration type {kind}; letter E goes with CO.",
        )


def _procedure_codes(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    found = [("data.procedure_code", d.data.get("procedure_code"))]
    found += [
        (f"lines.{ln.line_no}.data.procedure_code", ln.data.get("procedure_code")) for ln in d.lines
    ]
    for path, code in found:
        if isinstance(code, str) and code[:2] not in EXPORT_REQUESTED_PROCEDURES:
            yield warn(
                path,
                "procedure_code_unusual",
                f"Procedure {code} doesn't request an export procedure we know "
                f"({', '.join(EXPORT_REQUESTED_PROCEDURES)}); check it with your customs broker.",
            )


def _offices(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    office = d.data.get("office_of_export")
    if isinstance(office, str) and d.customs_office and office != d.customs_office:
        yield warn(
            "data.office_of_export",
            "office_of_export_differs",
            f"The office of export {office} differs from the customs office "
            f"{d.customs_office} on the declaration.",
        )


def _commodity_codes(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    for ln in d.lines:
        code = ln.data.get("commodity_code")
        if isinstance(code, str) and ln.tariff_code and not ln.tariff_code.startswith(code):
            yield warn(
                f"lines.{ln.line_no}.data.commodity_code",
                "commodity_code_differs",
                f"The CN code {code} differs from the line's tariff code {ln.tariff_code}.",
            )


def _export_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    """What other modules read: the procedure letter, release and the exit results (the evidence
    for the art. 146 VAT exemption, ADR 0330)."""
    kind = d.data.get("declaration_type")
    return {
        "declaration_type": kind if isinstance(kind, str) else None,
        "procedure_identifier": procedure_letter(d.number),
        "released": CustomsEffect.CLEARED in effects,
        "exit_confirmed": CustomsEffect.EXITED in effects,
    }


EXPORT_SCHEMA: Final = DeclarationSchema(
    number_label="MRN",
    number_pattern=MRN,
    number_hint=MRN_HINT,
    office_label="Customs office of export",
    office_pattern=OFFICE,
    office_hint=OFFICE_HINT,
    value_basis="FOB",
    value_tolerance=Decimal("1"),
    fields=EXPORT_FIELDS,
    line_fields=EXPORT_LINE_FIELDS,
    # Release for export (IE529) clears; the exit results (IE599, by MRN) mark the exit.
    # TODO(verify): release and exit results as the declaration's events; exit needs a reference.
    events=(
        EventKind("release", "Released for export", CustomsEffect.CLEARED, "Release reference"),
        EventKind(
            "exit",
            "Exit confirmed (exit results)",
            CustomsEffect.EXITED,
            ref_label="Exit results / MRN",
            ref_required=True,
        ),
        EventKind("amendment", "Declaration amended", CustomsEffect.AMENDED, "Amendment reference"),
    ),
    rules=(mrn_procedure_letter_matches, _procedure_codes, _offices, _commodity_codes),
    facts=_export_facts,
    notes=(
        "Your customs broker lodges the export declaration in the member state's export system "
        "(AES); record its MRN, date and office of export here, then the release and the exit.",
        "The exit results are the evidence for the VAT exemption of the export: keep them with "
        "the invoice.",
    ),
)


# ---------------------------------------------------------------------------------------------
# --- #197 EU import: the customs declaration for release for free circulation (H1)
#
# An import into the EU is declared in the member state's import system with the data of column
# H1 of the UCC data requirements (release for free circulation and end-use). Customs accepts it
# under an MRN whose procedure letter is R (import declaration only) or S (import declaration
# combined with the entry summary), and releases the goods (ADR 0330, "Import declaration").
# Read on 2026-12-04, every datum `to_verify` until a customs broker signs it off:
# - Implementing Regulation (EU) 2021/235, Annex I (= Annex B to IR 2015/2447) on the EU
#   Publications Office copy of OJ L 63, 23.2.2021: the importer identification number
#   (D.E. 13 04 017 000, the EORI), the representative status (13 06 030 000: 2 direct, 3
#   indirect), the procedure (11 09: requested + previous procedure, and the list of two-digit
#   codes), additional procedures (11 10), preference (14 11, n3), supplementary units (18 02),
#   the commodity code (18 09: HS sub-heading 6 + CN 2 + TARIC 2 = 10 digits), the method of
#   payment code G "postponed payment - VAT system (Article 211 of Directive 2006/112/EC)"
#   (14 03 038 000), the customs office of presentation (17 09) and, in Annex II (Annex C), the
#   MRN letters of the import datasets (R: H1-H4, H6, H7 or I1; S: those with an ENS).
# - Directive 2006/112/EC art. 211: member states may let importers account for import VAT in the
#   VAT return instead of paying it at import (postponed accounting), a member-state option.

# TODO(verify): an H1 import MRN carries procedure letter R or S.
IMPORT_LETTERS: Final = frozenset("RS")
IMPORT_MRN_HINT: Final = (
    "18 characters: year (2 digits), country (2 letters), 12 letters or digits, the procedure "
    "letter (R or S) and a check character, e.g. 26DE123456789012R3"
)
# Requested procedures (first two digits of D.E. 11 09) that release goods for free circulation,
# the H1 dataset: 01, 07, 40, 42-46, 48 and the re-importations 61, 63, 68. Others are a warning.
# TODO(verify): the requested procedures an H1 import declaration takes.
IMPORT_REQUESTED_PROCEDURES: Final[dict[str, str]] = {
    "01": "Release for free circulation with redispatch between VAT and non-VAT parts of the Union",
    "07": "Release for free circulation into a non-customs warehouse, VAT and excise unpaid",
    "40": "Release for free circulation and home use",
    "42": "Release for free circulation with a VAT-exempt onward supply to another member state",
    "43": "Release for free circulation under transitional accession measures",
    "44": "End-use: release for free circulation at a reduced or zero duty",
    "45": "Release for free circulation, partial home use, into a non-customs warehouse",
    "46": "Import of processed products from equivalent goods under outward processing",
    "48": "Release for free circulation of replacement products under outward processing",
    "61": "Re-importation with release for free circulation and home use",
    "63": "Re-importation with a VAT-exempt onward supply to another member state",
    "68": "Re-importation with partial home use, into a non-customs warehouse",
}
# The TARIC code of a goods item: HS sub-heading (6) + CN (2) + TARIC (2) digits.
# TODO(verify): H1 goods item data (TARIC 10 digits, preference n3, supplementary units).
TARIC_CODE: Final = r"\d{10}"
# Preference (D.E. 14 11): a first digit 1-4 (erga omnes, GSP, other preferences, customs union)
# and two digits for suspensions, quotas and end-use.
PREFERENCE: Final = r"[1-4]\d{2}"
# Representative status (D.E. 13 06 030 000): 2 direct, 3 indirect representation (UCC art. 18).
# The declarant lodging in its own name names no representative.
# TODO(verify): representative status codes 2 and 3 on an import declaration.
REPRESENTATIVE_STATUS: Final = (
    ("2", "2: direct representation (UCC art. 18(1))"),
    ("3", "3: indirect representation (UCC art. 18(1))"),
)
# TODO(verify): postponed import VAT (art. 211) is a member-state option and its own scheme.
POSTPONED_VAT_HINT: Final = (
    "yes when the member state lets you account for import VAT in your VAT return "
    "(postponed accounting) and you use it"
)

IMPORT_PROVENANCE: Final[dict[str, Provenance]] = {
    "importer_eori": to_verify(
        ANNEX_B,
        ANNEX_B_ELI,
        what=(
            "Customs broker (EU): the importer identification number on an H1 declaration "
            "(D.E. 13 04 017 000) is the importer's EORI."
        ),
    ),
    "mrn_import_letters": to_verify(
        ANNEX_B,
        what=(
            "Customs broker (EU): an H1 import declaration's MRN carries procedure letter R "
            "(import only) or S (import and entry summary)."
        ),
    ),
    "procedure_code": to_verify(
        ANNEX_B,
        ANNEX_B_ELI,
        what=(
            "Customs broker (EU): the procedure (D.E. 11 09) is 4 digits, e.g. 4000, and the "
            "requested procedures an H1 declaration takes (01, 07, 40, 42-46, 48, 61, 63, 68)."
        ),
    ),
    "office_of_import": to_verify(
        ANNEX_B,
        what=(
            "Customs broker (EU): the office where the import declaration is lodged (customs "
            "office of presentation, D.E. 17 09) is an8, the country code followed by 6 "
            "characters."
        ),
    ),
    "representative_status": to_verify(
        ANNEX_B,
        what=(
            "Customs broker (EU): the representative status codes are 2 (direct) and 3 "
            "(indirect) representation."
        ),
    ),
    "postponed_vat": to_verify(
        ANNEX_B,
        "https://publications.europa.eu/resource/cellar/ded2ee9c-f30e-4ed1-ab74-b2b7d7a7a6b6."
        f"0005.03/DOC_1 (Directive 2006/112/EC, art. 211; {READ_ON})",
        what=(
            "Tax adviser (each member state): whether and for whom postponed accounting of "
            "import VAT (art. 211, payment code G) is available."
        ),
    ),
    "goods_items": to_verify(
        ANNEX_B,
        what=(
            "Customs broker (EU): per goods item the TARIC code is 10 digits (HS 6 + CN 2 + "
            "TARIC 2), the preference code n3 and supplementary units a number."
        ),
    ),
    "events": to_verify(
        ANNEX_B,
        what=(
            "Customs broker (EU): release for free circulation clears an import declaration; "
            "an amendment is recorded with its reference."
        ),
    ),
}

IMPORT_FIELDS: Final = (
    FieldSpec(
        "importer_eori",
        "Importer EORI",
        FieldKind.TEXT,
        required=True,
        hint="country code + up to 15 letters or digits",
        max_length=17,
        normalise=_eori,
    ),
    FieldSpec(
        "procedure_code",
        "Procedure",
        FieldKind.TEXT,
        required=True,
        pattern=PROCEDURE_CODE,
        hint="4 digits: requested + previous procedure, e.g. 4000",
        max_length=5,
        normalise=_normaliser(_no_spaces, "Give the procedure as 4 digits, e.g. 4000."),
    ),
    FieldSpec(
        "additional_procedure_codes",
        "Additional procedures",
        FieldKind.TEXT,
        hint="3-character codes separated by spaces",
        max_length=200,
        normalise=_normaliser(
            _codes(ADDITIONAL_PROCEDURE),
            "Additional procedure codes are 3 letters or digits each, separated by spaces.",
        ),
    ),
    # TODO(verify): the office of import is the customs office of presentation (D.E. 17 09), an8.
    FieldSpec(
        "office_of_import",
        "Customs office of import",
        FieldKind.TEXT,
        pattern=OFFICE,
        hint=OFFICE_HINT,
        max_length=8,
        normalise=_normaliser(_upper, "Give the customs office reference."),
    ),
    FieldSpec(
        "representative_status",
        "Representative status",
        FieldKind.CHOICE,
        choices=REPRESENTATIVE_STATUS,
        hint="leave empty when the importer declares in its own name",
    ),
    FieldSpec("postponed_vat", "Import VAT postponed", FieldKind.BOOL, hint=POSTPONED_VAT_HINT),
)

IMPORT_LINE_FIELDS: Final = (
    FieldSpec(
        "commodity_code",
        "Commodity code (TARIC)",
        FieldKind.TEXT,
        required=True,
        pattern=TARIC_CODE,
        hint="10 digits of the TARIC code",
        max_length=16,
        normalise=_normaliser(_no_spaces, "Give the TARIC code as 10 digits."),
    ),
    FieldSpec("customs_value", "Customs value", FieldKind.DECIMAL),
    FieldSpec(
        "preference_code",
        "Preference",
        FieldKind.TEXT,
        pattern=PREFERENCE,
        hint="3 digits, e.g. 100 (erga omnes) or 300 (a tariff preference)",
        max_length=3,
    ),
    FieldSpec("quantity", "Quantity", FieldKind.DECIMAL),
    FieldSpec("supplementary_units", "Supplementary units", FieldKind.DECIMAL),
)


def mrn_import_letter_matches(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """An H1 declaration's MRN has procedure letter R (import only) or S (with the ENS)."""
    letter = procedure_letter(d.number)
    if letter is None or letter in IMPORT_LETTERS:
        return
    meaning = PROCEDURE_IDENTIFIERS.get(letter)
    found = f"marks {meaning}" if meaning else "isn't a procedure letter"
    yield error(
        "number",
        "mrn_procedure_letter",
        f"The MRN's procedure letter {letter} {found}. An import declaration's MRN has R "
        "(import declaration only) or S (import and entry summary declaration).",
    )


def _import_procedure_codes(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    code = d.data.get("procedure_code")
    if isinstance(code, str) and code[:2] not in IMPORT_REQUESTED_PROCEDURES:
        yield warn(
            "data.procedure_code",
            "procedure_code_unusual",
            f"Procedure {code} doesn't request a release for free circulation we know "
            f"({', '.join(IMPORT_REQUESTED_PROCEDURES)}); check it with your customs broker.",
        )


def _import_office(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    office = d.data.get("office_of_import")
    if isinstance(office, str) and d.customs_office and office != d.customs_office:
        yield warn(
            "data.office_of_import",
            "office_of_import_differs",
            f"The office of import {office} differs from the customs office "
            f"{d.customs_office} on the declaration.",
        )


def _taric_codes(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    for ln in d.lines:
        code = ln.data.get("commodity_code")
        tariff = re.sub(r"\D", "", ln.tariff_code or "")
        if isinstance(code, str) and tariff and not code.startswith(tariff):
            yield warn(
                f"lines.{ln.line_no}.data.commodity_code",
                "commodity_code_differs",
                f"The TARIC code {code} differs from the line's tariff code {ln.tariff_code}.",
            )


def _import_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    """What other modules read: the procedure letter, release, and whether import VAT was
    postponed (import-core settles the VAT through the return instead of at import)."""
    postponed = d.data.get("postponed_vat")
    return {
        "procedure_identifier": procedure_letter(d.number),
        "released": CustomsEffect.CLEARED in effects,
        "postponed_vat": postponed if isinstance(postponed, bool) else None,
    }


IMPORT_SCHEMA: Final = DeclarationSchema(
    number_label="MRN",
    number_pattern=MRN,
    number_hint=IMPORT_MRN_HINT,
    office_label="Customs office of import",
    office_pattern=OFFICE,
    office_hint=OFFICE_HINT,
    value_basis="CIF",
    value_tolerance=Decimal("1"),
    fields=IMPORT_FIELDS,
    line_fields=IMPORT_LINE_FIELDS,
    # TODO(verify): release for free circulation as the H1 declaration's clearing event.
    events=(
        EventKind(
            "release", "Released for free circulation", CustomsEffect.CLEARED, "Release reference"
        ),
        EventKind("amendment", "Declaration amended", CustomsEffect.AMENDED, "Amendment reference"),
    ),
    rules=(mrn_import_letter_matches, _import_procedure_codes, _import_office, _taric_codes),
    facts=_import_facts,
    notes=(
        "Your customs broker lodges the import declaration (H1) in the member state's import "
        "system; record its MRN, date and customs office here, then the release.",
        "The importer's EORI, the procedure (e.g. 4000) and a 10-digit TARIC code on every line "
        "are required.",
    ),
)
# --- end #197
