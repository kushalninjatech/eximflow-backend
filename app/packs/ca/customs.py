"""Canada: the export declaration (CERS) and the Commercial Accounting Declaration (CARM) schemas
(ADR 0098).

Exports are reported to the CBSA in the Canadian Export Reporting System (CERS); the system issues
a proof-of-report number the exporter gives the carrier before the goods leave Canada. Some
exports need no declaration at all: the exporter then gives the carrier a No Declaration Required
code (NDR1 to NDR16) instead, e.g. NDR1 for non-restricted goods exported for consumption in the
United States (Puerto Rico and the US Virgin Islands included). Imports are accounted for on a
Commercial Accounting Declaration (CAD) in CARM, within five business days after release when the
goods were released before accounting. We record what was filed and what the CBSA did; nothing
here files anything.

Read on 2026-12-04 (every datum below stays `to_verify` until a customs broker signs it off):
- CBSA Memorandum D20-1-1, Exporter reporting (24 October 2024): the definitions (restricted
  goods; the United States includes Puerto Rico and the US Virgin Islands), paras. 12-14
  (restricted goods), 23 and 25 (exemptions), Appendix B (NDR codes) and Appendix D (proof of
  report formats).
- CBSA, Technical guide for the CERS portal, Appendix A: export declaration data elements
  (proof of report, business number, value FOB place of exit, restricted goods, export permit,
  country of final destination).
- CBSA, Exporters' guide to reporting: CERS takes the 8-digit Canadian Export Classification.
- CBSA Memorandum D17-1-10, Coding of Customs Accounting Documents (21 October 2024): the CAD's
  importer BN15 (123456789RM1234), 14-digit transaction number, release date, 10-digit
  classification number, value for duty and value for tax.
- Accounting for Imported Goods and Payment of Duties Regulations (SOR/86-1062) s.10: account
  within five business days after release; CBSA AMPS contravention C288 on how they are counted.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final

from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.ca.registrations import RM_HINT, validate_rm_account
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
from app.packs.facts import DayCount, Deadline, Provenance, StartEvent, to_verify
from app.validators.iso import validate_country
from app.validators.result import Result

READ_ON: Final = "read 2026-12-04"
D20_1_1: Final = (
    "https://www.cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html "
    f"(Memorandum D20-1-1, Exporter reporting, 24 October 2024; {READ_ON})"
)
CERS_ELEMENTS: Final = (
    "https://www.cbsa-asfc.gc.ca/prog/cers-scde/ch25/eccrdcers-deccescde-11-eng.html "
    f"(CERS technical guide, Appendix A: export declaration data elements; {READ_ON})"
)
EXPORT_GUIDE: Final = (
    f"https://www.cbsa-asfc.gc.ca/services/export/guide-eng.html (Exporters' guide to reporting; "
    f"{READ_ON})"
)
D17_1_10: Final = (
    "https://www.cbsa-asfc.gc.ca/publications/dm-md/d17/d17-1-10-eng.html "
    f"(Memorandum D17-1-10, Coding of Customs Accounting Documents, 21 October 2024; {READ_ON})"
)
SOR_86_1062: Final = (
    "https://laws-lois.justice.gc.ca/eng/regulations/SOR-86-1062/page-2.html "
    f"(Accounting for Imported Goods and Payment of Duties Regulations s.10; {READ_ON})"
)
AMPS_C288: Final = (
    "https://www.cbsa-asfc.gc.ca/trade-commerce/amps/contraventions-infractions/c288-eng.html "
    f"(AMPS contravention C288; {READ_ON})"
)

# ---------------------------------------------------------------------------------------------
# Export declaration (CERS)

# Proof of report (CERS Appendix A element 0; D20-1-1 Appendix D lists three formats):
# - CERS: the exporter's authorization ID (AA9999), the submission date (YYYYMMDD) and a sequence
#   number of 1 to 11 digits the CBSA assigns, 15 to 25 characters, e.g. AB123420200320101;
# - G7 EDI: 17 characters, the authorization ID, year and month and a 5-digit sequence
#   (RC123420121012345), which the CERS outline already takes;
# - Summary Reporting Program: the SRP ID SUM9999 (paper or general use, the same for every
#   shipment), or for monthly CERS reports the SRP ID, the submitter's authorization ID and the
#   year and month, 19 characters (SUM9999AA9999YYYYMM).
# TODO(verify): the proof-of-report number is AA9999 + YYYYMMDD + 1 to 11 digits (CERS, G7 EDI
# within it), SUM9999 or SUM9999 + AA9999 + YYYYMM (Summary Reporting Program).
PROOF_OF_REPORT: Final = r"[A-Z]{2}\d{4}\d{8}\d{1,11}|SUM\d{4}(?:[A-Z]{2}\d{4}\d{6})?"
PROOF_OF_REPORT_HINT: Final = (
    "authorization ID (2 letters + 4 digits), the submission date (YYYYMMDD) and the CBSA's "
    "sequence number (1 to 11 digits), e.g. AB123420200320101; or a Summary Reporting Program "
    "ID (SUM + 4 digits), followed for a monthly report by the authorization ID and YYYYMM"
)

# D20-1-1 Appendix B: the No Declaration Required codes an exporter gives the carrier instead of
# a proof of report. Each code is read with the memorandum's paragraph it refers to.
# TODO(verify): the NDR codes NDR1 to NDR16 and what each covers.
NDR_CODES: Final[dict[str, str]] = {
    "NDR1": "NDR1: non-restricted goods for consumption in the United States (not trains)",
    "NDR2": "NDR2: non-restricted commercial goods valued under CAD 2,000",
    "NDR3": "NDR3: non-restricted personal and household effects (not an emigrant's)",
    "NDR4": "NDR4: non-restricted goods exported temporarily under an A.T.A. Carnet",
    "NDR5": "NDR5: non-restricted goods temporarily imported (E29B or A.T.A. Carnet), now exported",
    "NDR6": "NDR6: non-restricted reusable containers, skids, drums, pallets and straps of a "
    "carrier",
    "NDR7": "NDR7: non-restricted goods of diplomatic or mission personnel",
    "NDR8": "NDR8: non-restricted personal gifts and donations",
    "NDR9": "NDR9: property of a visiting force of a designated foreign country",
    "NDR10": "NDR10: non-restricted goods exported for repair, returning to Canada",
    "NDR11": "NDR11: non-restricted goods temporarily imported for warranty repair, or for "
    "other work under CAD 2,000",
    "NDR12": "NDR12: non-restricted ship's stores for a Canadian carrier",
    "NDR13": "NDR13: non-restricted foreign goods removed for export from a bonded warehouse",
    "NDR14": "NDR14: non-restricted goods returning to Canada within 12 months",
    "NDR15": "NDR15: non-restricted emergency exports, or National Defence goods reported orally",
    "NDR16": "NDR16: other situations (non-restricted goods) the CBSA authorised in advance",
}
# The codes Appendix B words for non-restricted goods only: restricted goods can't use them.
# NDR16 reads "Other (this includes non-restricted goods used for unique situations)" and is
# taken as non-restricted only (the stricter reading). Left open to restricted goods: NDR9 (a
# visiting force's arms and military stores) and NDR15, whose emergency part is non-restricted
# but whose National Defence part may be restricted, which the declaration can't tell apart.
# TODO(verify): which NDR codes restricted goods can never use.
NON_RESTRICTED_NDR: Final = frozenset(
    {
        "NDR1", "NDR2", "NDR3", "NDR4", "NDR5", "NDR6", "NDR7", "NDR8", "NDR10", "NDR11",
        "NDR12", "NDR13", "NDR14", "NDR16",
    }
)  # fmt: skip
# D20-1-1 definitions: "United States" includes Puerto Rico and the US Virgin Islands.
# TODO(verify): NDR1 and the restricted-goods rule cover US, PR and VI destinations.
UNITED_STATES: Final = frozenset({"US", "PR", "VI"})
# D20-1-1 para. 25 and NDR2: non-restricted commercial goods valued at less than CAD 2,000, read
# here as the declaration's value in Canadian dollars (para. 23 counts the shipment's total).
# TODO(verify): the CAD 2,000 low-value exemption (NDR2) is measured on the shipment's value.
LOW_VALUE_LIMIT: Final = Decimal("2000")
LOW_VALUE_CURRENCY: Final = "CAD"
# CERS takes the 8-digit Canadian Export Classification (Exporters' guide); element 5.6.2.3 is the
# value FOB place of exit.
# TODO(verify): CERS lines take the 8-digit Canadian Export Classification and the FOB value.
EXPORT_CLASSIFICATION: Final = r"\d{8}"


# ---------------------------------------------------------------------------------------------
# Commercial Accounting Declaration (CARM)

# D17-1-10 field 15: a unique transaction number 14 digits long; the first five digits may be a
# CBSA-issued client identification number. The number used to obtain release is the one used to
# account for the goods.
# TODO(verify): the CAD transaction number is 14 digits.
TRANSACTION_NUMBER: Final = r"\d{14}"
TRANSACTION_HINT: Final = "14 digits"
# D17-1-10 field 34: the Customs Tariff classification number, 10 digits (heading, subheading,
# tariff item, statistical suffix), printed 1234.56.78.90.
# TODO(verify): CAD lines take the 10-digit classification number.
CLASSIFICATION_NUMBER: Final = r"\d{10}"

# SOR/86-1062 s.10: goods released before accounting are accounted for within five business days
# after their release. AMPS C288: the day of release is day 0 and the count starts the next
# business day; for goods released on a Saturday, Sunday or holiday it starts on the first
# business day after release. Counted on the pack calendar (app/services/calendars `due_date`);
# for a weekend or holiday release the first business day is counted as day 1 (C288 doesn't say
# whether it is day 0 or day 1), which may be a business day earlier than the CBSA's count.
# Nothing in the core reads this deadline yet: ADVANCE_FILINGS takes only `FilingDeadline`s
# (hours before, or the end of a day up to, a transport event) and no customs consumer counts a
# pack `Deadline` forward from release, so a CA workspace isn't shown the due date until epic #7
# adds one (reported on #134).
# TODO(verify): the CAD is due five business days after release on the CA calendar, release on a
# weekend or holiday included.
CAD_ACCOUNTING_DEADLINE: Final = Deadline(
    start=StartEvent.CUSTOMS_CLEARANCE,
    days=5,
    day_count=DayCount.WORKING,
    rule="Within five business days after release (Accounting for Imported Goods and Payment of "
    "Duties Regulations s.10)",
)


# What each datum rests on (TICKET_STANDARD §10, ADR 0230). The register entries CA-CERS-* and
# CA-CAD-* in docs/reference/verify_register.yaml carry the same items for the expert.
PROVENANCE: Final[dict[str, Provenance]] = {
    "proof_of_report": to_verify(
        D20_1_1,
        CERS_ELEMENTS,
        what=(
            "Customs broker (Canada): the CERS proof-of-report number is the authorization ID "
            "(AA9999), the submission date (YYYYMMDD) and a 1 to 11 digit sequence, 15 to 25 "
            "characters."
        ),
    ),
    "ndr_codes": to_verify(
        D20_1_1,
        EXPORT_GUIDE,
        what=(
            "Customs broker (Canada): the NDR codes NDR1 to NDR16 and their conditions, NDR1 for "
            "non-restricted goods for consumption in the US (Puerto Rico and the US Virgin "
            "Islands included) and NDR2 for non-restricted commercial goods under CAD 2,000."
        ),
    ),
    "restricted_goods": to_verify(
        D20_1_1,
        CERS_ELEMENTS,
        what=(
            "Customs broker (Canada): restricted goods to the US need no export declaration but "
            "their permit; to other countries the declaration quotes the permit number."
        ),
    ),
    "export_lines": to_verify(
        EXPORT_GUIDE,
        CERS_ELEMENTS,
        what=(
            "Customs broker (Canada): CERS lines take the 8-digit Canadian Export Classification "
            "and the value FOB place of exit."
        ),
    ),
    "export_events": to_verify(
        D20_1_1,
        what=(
            "Customs broker (Canada): the proof of report is what the carrier needs before the "
            "goods leave Canada, so recording it clears the declaration."
        ),
    ),
    "transaction_number": to_verify(
        D17_1_10,
        what="Customs broker (Canada): the CAD transaction number is 14 digits.",
    ),
    "cad_fields": to_verify(
        D17_1_10,
        what=(
            "Customs broker (Canada): the CAD takes the importer's BN15 with the RM account "
            "(123456789RM1234), the release date and 10-digit classification numbers."
        ),
    ),
    "cad_deadline": to_verify(
        SOR_86_1062,
        AMPS_C288,
        what=(
            "Customs broker (Canada): the CAD is due five business days after release, counted "
            "on the CA business calendar from the day after release (also when the goods are "
            "released on a weekend or holiday)."
        ),
    ),
}


def _from_result(
    validator: Callable[[str], Result[str]],
) -> Callable[[str], tuple[str | None, str | None]]:
    def run(raw: str) -> tuple[str | None, str | None]:
        result = validator(raw)
        return (result.value, None) if result.ok else (None, result.message)

    return run


def _digits(raw: str) -> tuple[str | None, str | None]:
    """'8471.30.00' as printed is 84713000: dots and spaces dropped."""
    return re.sub(r"[.\s]", "", raw), None


# ---------------------------------------------------------------------------------------------
# Export declaration schema

EXPORT_FIELDS: Final = (
    FieldSpec(
        "exporter_bn",
        "Exporter business number (RM account)",
        FieldKind.TEXT,
        hint=RM_HINT,
        max_length=20,
        normalise=_from_result(validate_rm_account),
    ),
    FieldSpec(
        "destination_country",
        "Country of final destination",
        FieldKind.TEXT,
        hint="2-letter country code, e.g. US",
        max_length=3,
        normalise=_from_result(validate_country),
    ),
    FieldSpec("restricted", "Restricted (controlled) goods", FieldKind.BOOL),
    FieldSpec(
        "export_permit",
        "Export permit, licence or certificate number",
        FieldKind.TEXT,
        hint="as on the permit (up to 35 characters)",
        max_length=35,
    ),
    FieldSpec(
        "ndr_code",
        "No declaration required (NDR) code",
        FieldKind.CHOICE,
        choices=tuple(NDR_CODES.items()),
        hint="the exemption the carrier is given instead of a proof of report",
    ),
)

EXPORT_LINE_FIELDS: Final = (
    FieldSpec(
        "hs_code",
        "Export classification (HS)",
        FieldKind.TEXT,
        pattern=EXPORT_CLASSIFICATION,
        hint="8 digits of the Canadian Export Classification",
        max_length=12,
        normalise=_digits,
    ),
    FieldSpec("value", "Value FOB place of exit", FieldKind.DECIMAL),
)


def _value_in_cad(d: DeclarationInput) -> Decimal | None:
    """The declaration's value in Canadian dollars, when it is known."""
    if d.base_value is not None and d.base_currency == LOW_VALUE_CURRENCY:
        return d.base_value
    if d.value is not None and d.currency == LOW_VALUE_CURRENCY:
        return d.value
    return None


def _ndr_problems(d: DeclarationInput, code: str) -> list[DeclarationIssue]:
    """Why `code` doesn't exempt this export; empty when its conditions hold (as far as the
    declaration shows them)."""
    found: list[DeclarationIssue] = []
    destination = d.data.get("destination_country")
    if code in NON_RESTRICTED_NDR and d.data.get("restricted") is True:
        found.append(
            error(
                "data.ndr_code",
                "ndr_restricted_goods",
                f"{code} covers only non-restricted goods: restricted goods to the United States "
                "need no export declaration, only their export permit, so remove the code and "
                "record the permit."
                if _restricted_to_us(d)
                else f"{code} covers only non-restricted goods: report restricted goods in CERS "
                "with their export permit and record the proof-of-report number.",
            )
        )
    if code == "NDR1":
        if not isinstance(destination, str):
            found.append(
                error(
                    "data.destination_country",
                    "ndr_destination_required",
                    "Give the country of final destination: NDR1 covers only goods for "
                    "consumption in the United States.",
                )
            )
        elif destination not in UNITED_STATES:
            found.append(
                error(
                    "data.ndr_code",
                    "proof_of_report_required",
                    f"NDR1 covers only goods for consumption in the United States; goods to "
                    f"{destination} need an export declaration and its proof-of-report number "
                    "before they leave Canada.",
                )
            )
    if code == "NDR2":
        value = _value_in_cad(d)
        if value is not None and value >= LOW_VALUE_LIMIT:
            found.append(
                error(
                    "data.ndr_code",
                    "proof_of_report_required",
                    f"NDR2 covers only commercial goods valued under CAD {LOW_VALUE_LIMIT:,}; "
                    f"goods worth CAD {value:,.2f} need an export declaration and its "
                    "proof-of-report number before they leave Canada.",
                )
            )
    return found


def _ndr_unproven(d: DeclarationInput, code: str) -> bool:
    """NDR2 without a value in Canadian dollars: its CAD 2,000 condition can't be checked."""
    return code == "NDR2" and _value_in_cad(d) is None


def _restricted_to_us(d: DeclarationInput) -> bool:
    """D20-1-1 para. 12: restricted goods to the United States need their permit, no export
    declaration."""
    return d.data.get("restricted") is True and d.data.get("destination_country") in UNITED_STATES


def declaration_required(d: DeclarationInput) -> bool:
    """False when the export needs no declaration: restricted goods go to the United States
    (D20-1-1 para. 12, whatever NDR code was given), or its NDR code's conditions hold and can
    be checked (NDR2 without a value in Canadian dollars still needs the declaration)."""
    if _restricted_to_us(d):
        return False
    code = d.data.get("ndr_code")
    if isinstance(code, str):
        return bool(_ndr_problems(d, code)) or _ndr_unproven(d, code)
    return True


def ndr_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """No Declaration Required (D20-1-1 Appendix B): with an NDR code whose conditions hold the
    declaration is not required and no proof of report is needed; an NDR code that doesn't fit
    the goods is refused; otherwise the proof of report is needed before the goods leave Canada."""
    code = d.data.get("ndr_code")
    if isinstance(code, str):
        found = _ndr_problems(d, code)
        if found:
            yield from found
            return
        unproven = _ndr_unproven(d, code)
        if unproven:
            yield warn(
                "value",
                "ndr_value_unknown",
                f"NDR2 needs a value under CAD {LOW_VALUE_LIMIT:,}: give the value in Canadian "
                "dollars so it can be checked. Until then the export counts as needing a "
                "declaration and its proof-of-report number.",
            )
        if d.number is not None:
            yield warn(
                "number",
                "ndr_with_proof_of_report",
                f"This export has a proof-of-report number and the exemption {code}; keep only "
                "the one the carrier was given.",
            )
        elif not unproven:
            yield warn(
                "data.ndr_code",
                "declaration_not_required",
                f"No export declaration is required ({code}): give the carrier the code "
                f"{code} instead of a proof-of-report number.",
            )
        return
    if _restricted_to_us(d):
        if d.number is None:
            yield warn(
                "data.restricted",
                "declaration_not_required",
                "Restricted goods to the United States need no export declaration, but their "
                "export permit is still required.",
            )
        return
    if d.number is None:
        yield warn(
            "number",
            "proof_of_report_required",
            "Report the export in CERS and record its proof-of-report number before the goods "
            "leave Canada, or give the NDR code that exempts it.",
        )


def export_permit_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """Restricted goods travel with their permit (CERS element 7.2.1; D20-1-1 paras. 12-14)."""
    if d.data.get("restricted") is True and not d.data.get("export_permit"):
        yield warn(
            "data.export_permit",
            "export_permit_required",
            "Restricted goods need their export permit, licence or certificate number.",
        )


def _is_date(digits: str) -> bool:
    """YYYYMMDD, or YYYYMM (day 1), is a real date."""
    try:
        date.fromisoformat(f"{digits[0:4]}-{digits[4:6]}-{digits[6:8] or '01'}")
    except ValueError:
        return False
    return True


def _has_report_date(number: str) -> bool:
    """CERS: YYYYMMDD after the authorization ID; G7 EDI (17 characters): YYYYMM there; Summary
    Reporting: none for SUM9999, YYYYMM after the authorization ID for a monthly report."""
    if number.startswith("SUM"):
        return len(number) == 7 or _is_date(number[13:19])
    return _is_date(number[6:14]) or (len(number) == 17 and _is_date(number[6:12]))


def proof_of_report_date_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The proof of report carries its submission date (or month) after the authorization ID."""
    if d.number is None or not re.fullmatch(PROOF_OF_REPORT, d.number):
        return
    if not _has_report_date(d.number):
        yield warn(
            "number",
            "proof_of_report_date",
            "The proof-of-report number has no submission date (YYYYMMDD, or YYYYMM for G7 EDI "
            "and monthly summary reports) after the authorization ID; check it against the CBSA "
            "confirmation.",
        )


def hs_code_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    for ln in d.lines:
        code = ln.data.get("hs_code")
        if isinstance(code, str) and ln.tariff_code and ln.tariff_code != code:
            yield warn(
                f"lines.{ln.line_no}.data.hs_code",
                "hs_code_differs",
                f"The export classification {code} differs from the line's tariff code "
                f"{ln.tariff_code}.",
            )


def _export_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    """What other modules read: whether a declaration is needed at all (NDR), and whether the
    proof of report is recorded and the goods left."""
    code = d.data.get("ndr_code")
    required = declaration_required(d)
    return {
        "declaration_required": required,
        "ndr_code": code if isinstance(code, str) and not required else None,
        "proof_of_report": d.number is not None,
        "reported": CustomsEffect.CLEARED in effects,
        "exited": CustomsEffect.EXITED in effects,
    }


EXPORT_DECLARATION: Final = DeclarationSchema(
    number_label="Proof of report number",
    number_pattern=PROOF_OF_REPORT,
    number_hint=PROOF_OF_REPORT_HINT,
    office_label="Customs office of exit",
    value_basis="FOB",
    value_basis_label="Value FOB place of exit",
    value_tolerance=Decimal("1"),
    fields=EXPORT_FIELDS,
    line_fields=EXPORT_LINE_FIELDS,
    # D20-1-1 para. 47: the carrier needs the proof of report before the goods leave Canada.
    # TODO(verify): recording the proof of report clears the export declaration.
    events=(
        EventKind(
            "reported",
            "Reported (proof of report issued)",
            CustomsEffect.CLEARED,
            ref_label="Proof of report number",
            ref_required=True,
        ),
        EventKind("exited", "Goods exited Canada", CustomsEffect.EXITED, "Exit reference"),
        EventKind("amendment", "Declaration amended", CustomsEffect.AMENDED, "Amendment reference"),
    ),
    rules=(ndr_rule, export_permit_rule, proof_of_report_date_rule, hs_code_rule),
    facts=_export_facts,
    notes=(
        "Report the export in CERS and give the proof-of-report number to the carrier before the "
        "goods leave Canada.",
        "Exports that need no declaration (e.g. NDR1, non-restricted goods for consumption in "
        "the United States) carry the NDR code instead of a proof of report.",
    ),
)


# ---------------------------------------------------------------------------------------------
# Commercial Accounting Declaration schema

# D17-1-10 field 1: the importer's BN15, the BN and the RM account identifier (123456789RM1234);
# field 17: the release date.
# TODO(verify): the CAD importer field is the BN15 with the RM account and the release date.
CAD_FIELDS: Final = (
    FieldSpec(
        "transaction_number",
        "Transaction number",
        FieldKind.TEXT,
        pattern=TRANSACTION_NUMBER,
        hint=TRANSACTION_HINT,
        max_length=20,
        normalise=_digits,
    ),
    FieldSpec(
        "importer_rm",
        "Importer business number (RM account)",
        FieldKind.TEXT,
        required=True,
        hint=RM_HINT,
        max_length=20,
        normalise=_from_result(validate_rm_account),
    ),
    FieldSpec("release_date", "Release date", FieldKind.DATE),
)

CAD_LINE_FIELDS: Final = (
    FieldSpec(
        "tariff_code",
        "Classification number",
        FieldKind.TEXT,
        required=True,
        pattern=CLASSIFICATION_NUMBER,
        hint="10 digits of the Customs Tariff, e.g. 8471.30.00.00",
        max_length=16,
        normalise=_digits,
    ),
    FieldSpec("customs_value", "Value for duty (CAD)", FieldKind.DECIMAL),
    FieldSpec("duty_rate", "Customs duty rate (%)", FieldKind.DECIMAL),
)


def transaction_number_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The CAD's number is its transaction number: both, when given, are the same."""
    given = d.data.get("transaction_number")
    if isinstance(given, str) and d.number is not None and given != d.number:
        yield error(
            "data.transaction_number",
            "transaction_number_differs",
            f"The transaction number {given} differs from the declaration number {d.number}; "
            "the same transaction number is used to release and to account for the goods.",
        )


def cad_lines_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """A warning, not an error, when there are no lines: an error would refuse saving a CAD
    draft before its lines are known."""
    if not d.lines:
        yield warn(
            "lines",
            "cad_lines_required",
            "A CAD accounts for the goods line by line: add each line with its 10-digit "
            "classification number before it is accepted.",
        )
    for ln in d.lines:
        prefix = f"lines.{ln.line_no}.data"
        code = ln.data.get("tariff_code")
        if isinstance(code, str) and ln.tariff_code and ln.tariff_code != code:
            yield warn(
                f"{prefix}.tariff_code",
                "tariff_code_differs",
                f"The classification number {code} differs from the line's tariff code "
                f"{ln.tariff_code}.",
            )
        rate = ln.data.get("duty_rate")
        if isinstance(rate, str) and _over_100(rate):
            yield warn(
                f"{prefix}.duty_rate",
                "duty_rate_unusual",
                f"A duty rate of {rate}% is unusual; check the tariff item's rate.",
            )


def _over_100(rate: str) -> bool:
    try:
        return Decimal(rate) > Decimal(100)
    except InvalidOperation:
        return False


def release_date_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    released = d.data.get("release_date")
    if (
        isinstance(released, str)
        and d.declaration_date is not None
        and date.fromisoformat(released) > d.declaration_date
    ):
        yield warn(
            "data.release_date",
            "release_after_accounting",
            "The release date is after the declaration date; check both dates.",
        )


def _cad_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    released = d.data.get("release_date")
    return {
        "release_date": released if isinstance(released, str) else None,
        "released": CustomsEffect.CLEARED in effects,
        "accounted": CustomsEffect.EXITED in effects,
    }


CAD: Final = DeclarationSchema(
    number_label="Transaction number",
    number_pattern=TRANSACTION_NUMBER,
    number_hint=TRANSACTION_HINT,
    office_label="Port of release",
    value_basis="FOB",
    value_basis_label="Value for duty",
    value_tolerance=Decimal("1"),
    fields=CAD_FIELDS,
    line_fields=CAD_LINE_FIELDS,
    # Accounting completes the CAD's life: `accounted` takes the core's EXITED effect (status
    # completed); the core has no effect of its own for "accounted" (ADR 0098 effects), a core
    # gap reported for epic #7 (EXITED reads as "goods exited" on an import track).
    events=(
        EventKind("released", "Released by the CBSA", CustomsEffect.CLEARED, "Release reference"),
        EventKind(
            "accounted",
            "CAD accepted",
            CustomsEffect.EXITED,
            ref_label="CAD acceptance reference",
            ref_required=True,
        ),
        EventKind("amendment", "CAD amended", CustomsEffect.AMENDED, "Adjustment reference"),
    ),
    rules=(transaction_number_rule, cad_lines_rule, release_date_rule),
    facts=_cad_facts,
    notes=(
        "Your customs broker submits the CAD in CARM; record its transaction number, the "
        "importer's RM account and the lines here, then the release and the acceptance.",
        "Goods released before accounting are accounted for within five business days after "
        "release.",
    ),
)
