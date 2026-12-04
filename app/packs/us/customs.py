"""United States: the EEI, entry (CBP Form 3461), entry summary (CBP Form 7501) and ISF schemas
(ADR 0098).

Exports are reported as Electronic Export Information (EEI) in AES; AES answers with an Internal
Transaction Number (ITN), and the proof of filing citation "AES" + ITN goes on the bill of lading
or air waybill. Shipments the Foreign Trade Regulations exempt carry an exemption legend instead
("NOEEI § 30.37(a)" for low-value lines, "NOEEI § 30.36" for Canada). Imports are entered on CBP
Form 3461 (or its ACE cargo release equivalent), then summarised on CBP Form 7501 within ten
working days after the time of entry; vessel cargo also needs an Importer Security Filing (ISF)
before loading abroad. We record what was filed and what CBP did; nothing here files anything.

Read on 2026-12-04 (every datum stays `to_verify` until a customs broker or export compliance
expert signs it off; the eCFR text read was the edition up to date as of 2026-12-02):
- 15 CFR 30.1 (ITN, routed export), 30.2(a)(1)(iv) (EEI regardless of value), 30.6 (data
  elements), 30.7 and Appendix B to part 30 (proof of filing citation, exemption legends), 30.36
  (Canada) and 30.37 (miscellaneous exemptions, (a) the $2,500 low-value exemption).
- 15 CFR 758.1(b) (when the EAR require EEI).
- AESTIR Appendix F (CBP, December 2024): licence and licence exemption type codes, C33 = No
  License Required, and when each code needs an ECCN.
- Census Bureau, "ITN: Trade Term of the Month" (30 May 2012): the ITN is X + the acceptance date
  (year, month, day) + a 6-digit number.
- 19 CFR 24.5 (importer numbers), 101.1 and 101.6(a) (business days, national holidays), 141.68
  (time of entry), 142.3 (CBP Form 3461), 142.11 (CBP Form 7501), 142.12(b) (summary due within
  10 working days after entry), 149.3 (ISF data elements).
- CBP Form 7501 instructions (11/26): Block 1 entry number (filer code + 7 digits + check digit,
  Appendix 1 check digit formula), Block 2 entry types, Block 6 port code (DDPP), Block 7 entry
  date, Blocks 26-27 importer number formats.
- 91 FR (FR Doc. 2026-13276, 1 July 2026): CBP Forms 3461 and 3461 ALT, Entry/Immediate Delivery.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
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
from app.packs.facts import DayCount, Deadline, Provenance, StartEvent, to_verify
from app.packs.us.registrations import validate_importer_number
from app.validators.iso import validate_country
from app.validators.result import Result

READ_ON: Final = "read 2026-12-04"
_ECFR: Final = "https://www.ecfr.gov/current"
FTR_30_1: Final = f"{_ECFR}/title-15/part-30/section-30.1 (15 CFR 30.1; {READ_ON})"
FTR_30_2: Final = f"{_ECFR}/title-15/part-30/section-30.2 (15 CFR 30.2(a)(1)(iv); {READ_ON})"
FTR_30_6: Final = f"{_ECFR}/title-15/part-30/section-30.6 (15 CFR 30.6; {READ_ON})"
FTR_30_7: Final = f"{_ECFR}/title-15/part-30/section-30.7 (15 CFR 30.7; {READ_ON})"
FTR_30_36: Final = f"{_ECFR}/title-15/part-30/section-30.36 (15 CFR 30.36; {READ_ON})"
FTR_30_37: Final = f"{_ECFR}/title-15/part-30/section-30.37 (15 CFR 30.37; {READ_ON})"
FTR_APPENDIX_B: Final = (
    f"{_ECFR}/title-15/part-30/appendix-Appendix%20B%20to%20Part%2030 "
    f"(Appendix B to part 30, AES filing citation, exemption and exclusion legends; {READ_ON})"
)
EAR_758_1: Final = f"{_ECFR}/title-15/part-758/section-758.1 (15 CFR 758.1(b); {READ_ON})"
AESTIR_F: Final = (
    "https://www.cbp.gov/sites/default/files/2024-12/Appendix_F_AESTIR_12032024_508_0.pdf "
    f"(AESTIR Appendix F, License and License Exemption Type Codes, December 2024; {READ_ON})"
)
CENSUS_ITN: Final = (
    "https://www.census.gov/newsroom/blogs/global-reach/2012/05/itn-trade-term-of-the-month.html "
    f"(Census Bureau, ITN: Trade Term of the Month, 30 May 2012; {READ_ON})"
)
CFR_24_5: Final = f"{_ECFR}/title-19/part-24/section-24.5 (19 CFR 24.5; {READ_ON})"
CFR_101: Final = (
    f"{_ECFR}/title-19/part-101/section-101.1 and {_ECFR}/title-19/part-101/section-101.6 "
    f"(19 CFR 101.1 business day, 101.6(a) national holidays; {READ_ON})"
)
CFR_141_68: Final = f"{_ECFR}/title-19/part-141/section-141.68 (19 CFR 141.68; {READ_ON})"
CFR_142_3: Final = f"{_ECFR}/title-19/part-142/section-142.3 (19 CFR 142.3; {READ_ON})"
CFR_142_11: Final = f"{_ECFR}/title-19/part-142/section-142.11 (19 CFR 142.11; {READ_ON})"
CFR_142_12: Final = f"{_ECFR}/title-19/part-142/section-142.12 (19 CFR 142.12(b); {READ_ON})"
CFR_149_3: Final = f"{_ECFR}/title-19/part-149/section-149.3 (19 CFR 149.3; {READ_ON})"
CBP_7501: Final = (
    "https://www.cbp.gov/sites/default/files/2026-11/cbp_form_7501.pdf "
    f"(CBP Form 7501 instructions, edition 11/26; {READ_ON})"
)
FR_3461: Final = (
    "https://public-inspection.federalregister.gov/2026-13276.pdf "
    f"(FR Doc. 2026-13276, 1 July 2026: CBP Forms 3461 and 3461 ALT, Entry/Immediate Delivery; "
    f"{READ_ON})"
)

_BROKER: Final = "Customs broker (US)"
_EXPORT_COMPLIANCE: Final = "Export compliance (US)"


def _from_result(
    validator: Callable[[str], Result[str]],
) -> Callable[[str], tuple[str | None, str | None]]:
    def run(raw: str) -> tuple[str | None, str | None]:
        result = validator(raw)
        return (result.value, None) if result.ok else (None, result.message)

    return run


def _digits(raw: str) -> tuple[str | None, str | None]:
    """'2914.11.0000' as printed is 2914110000: dots, spaces and hyphens dropped (15 CFR
    30.6(a)(12): the decimals are omitted)."""
    return re.sub(r"[.\s-]", "", raw), None


def _upper(raw: str) -> tuple[str | None, str | None]:
    return raw.upper(), None


def _usppi_ein(raw: str) -> tuple[str | None, str | None]:
    # Local import: the pack module imports this one.
    from app.packs.us.pack import validate_ein

    result = validate_ein(raw)
    return (result.value, None) if result.ok else (None, result.message)


def _decimal(value: object) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


# ---------------------------------------------------------------------------------------------
# Electronic Export Information (EEI)

# The ITN: "X", the year, month and day AES accepted the filing, and a 6-digit number (Census
# Bureau, ITN: Trade Term of the Month; Appendix B to part 30, example X20170101987654).
# TODO(verify): the ITN is X + the acceptance date (YYYYMMDD) + 6 digits, 15 characters.
ITN_PATTERN: Final = r"X\d{8}\d{6}"
ITN_HINT: Final = "X, the acceptance date (YYYYMMDD) and 6 digits, like X20261201123456"

# Appendix B to part 30: the proof of filing citation is "AES" followed by the ITN.
PROOF_OF_FILING_PREFIX: Final = "AES"
EXEMPTION_LEGEND_PREFIX: Final = "NOEEI §"

# 15 CFR 30.37(a): exports whose value, from one USPPI to one ultimate consignee on one exporting
# conveyance, is $2,500 or less per Schedule B (or HTSUSA) number need no EEI; several items of one
# Schedule B number are summed. The value is the value at the US port of export in US dollars
# (30.6(a)(17)). Items of domestic and foreign origin are reported separately and EEI is required
# when either is over $2,500; summing both origins under one Schedule B number is the stricter
# reading, used here. Values are compared as given (30.6(a)(17) rounds to whole dollars).
# TODO(verify): the $2,500 low-value exemption per Schedule B number, domestic and foreign origin
# summed together, compared before rounding to whole dollars.
LOW_VALUE_LIMIT_USD: Final = Decimal("2500")
LOW_VALUE_CITATION: Final = "30.37(a)"
CANADA_CITATION: Final = "30.36"

# Appendix B to part 30, items V to IX and XI: the exemption and exclusion legends a filer prints
# instead of an ITN. Item VII: "NOEEI § 30.37" with the corresponding letter of 30.37(b) to (y)
# ((e) and (u) are reserved); item IX: 30.40(a) to (c); item XI: 30.2(d)(1) to (5).
# TODO(verify): the NOEEI exemption and exclusion legends a shipment without an ITN may cite.
EXEMPTION_CITATIONS: Final[tuple[tuple[str, str], ...]] = (
    (CANADA_CITATION, "NOEEI § 30.36: shipment to Canada"),
    (LOW_VALUE_CITATION, "NOEEI § 30.37(a): $2,500 or less per Schedule B number"),
    ("30.37(b)", "NOEEI § 30.37(b): tools of trade"),
    ("30.37(c)", "NOEEI § 30.37(c): US to US through Canada or Mexico"),
    ("30.37(d)", "NOEEI § 30.37(d): Canada or Mexico to the same country through the US"),
    ("30.37(f)", "NOEEI § 30.37(f): technology and software without a licence"),
    ("30.37(g)", "NOEEI § 30.37(g): books, maps and similar articles to foreign libraries"),
    ("30.37(h)", "NOEEI § 30.37(h): gift parcels and humanitarian donations (GFT)"),
    ("30.37(i)", "NOEEI § 30.37(i): diplomatic pouches"),
    ("30.37(j)", "NOEEI § 30.37(j): human remains"),
    ("30.37(k)", "NOEEI § 30.37(k): company business records"),
    ("30.37(l)", "NOEEI § 30.37(l): pets as baggage"),
    ("30.37(m)", "NOEEI § 30.37(m): carriers' stores"),
    ("30.37(n)", "NOEEI § 30.37(n): dunnage"),
    ("30.37(o)", "NOEEI § 30.37(o): US airline aircraft parts and stores (AVS)"),
    ("30.37(p)", "NOEEI § 30.37(p): baggage and personal effects"),
    ("30.37(q)", "NOEEI § 30.37(q): temporary exports returned within 12 months"),
    ("30.37(r)", "NOEEI § 30.37(r): goods imported under a Temporary Import Bond"),
    ("30.37(s)", "NOEEI § 30.37(s): issued banknotes, securities and coins in circulation"),
    ("30.37(t)", "NOEEI § 30.37(t): documents used in international transactions"),
    ("30.37(v)", "NOEEI § 30.37(v): carriers and containers moving as instruments of carriage"),
    ("30.37(w)", "NOEEI § 30.37(w): shipments to APO, DPO or FPO"),
    ("30.37(x)", "NOEEI § 30.37(x): License Exception BAG"),
    ("30.37(y)", "NOEEI § 30.37(y): listed shipments to Country Group E:1 or E:2"),
    ("30.39", "NOEEI § 30.39: shipments to the US Armed Forces"),
    ("30.40(a)", "NOEEI § 30.40(a): shipments to US government agencies and employees"),
    ("30.40(b)", "NOEEI § 30.40(b): shipments to US government agencies and employees"),
    ("30.40(c)", "NOEEI § 30.40(c): shipments to US government agencies and employees"),
    ("30.2(d)(1)", "NOEEI § 30.2(d)(1): goods in transit through the US"),
    ("30.2(d)(2)", "NOEEI § 30.2(d)(2): goods to or from US territories"),
    ("30.2(d)(3)", "NOEEI § 30.2(d)(3): electronic transmissions and intangible transfers"),
    ("30.2(d)(4)", "NOEEI § 30.2(d)(4): goods to or from Guantanamo Bay Naval Base"),
    # Kept because Appendix B lists it, but the owner decision on licensed lines (any code other
    # than C33 needs an ITN, US-EEI-LICENSED-LINES) overrides it: `licence_rule` refuses a
    # licensed line without an ITN whatever legend is cited, so this legend only stands on
    # lines declared C33 until the expert sign-off says otherwise.
    (
        "30.2(d)(5)",
        "NOEEI § 30.2(d)(5): licensed goods destined for the US or international waters",
    ),
)

# AESTIR Appendix F: C33 is No License Required (NLR). Owner decision on #176: a line with any
# other code needs an ITN whatever its value (15 CFR 30.2(a)(1)(iv): licences of BIS, DDTC, DEA,
# NRC or any other agency, and EAR reporting under 758.1(b)). That is stricter than the rules for
# some licence exceptions, which an EEI exemption may still cover (758.1(c)).
# TODO(verify): a line with a licence code other than C33 always needs an ITN.
NO_LICENCE_CODE: Final = "C33"
# AESTIR Appendix F, Tables A to F (December 2024): every licence and licence exemption type code.
# TODO(verify): the AESTIR Appendix F licence type codes are current.
LICENCE_CODES: Final[tuple[tuple[str, str], ...]] = (
    ("C30", "C30: licence issued by BIS"),
    ("C33", "C33: No License Required (NLR)"),
    ("C35", "C35: Limited Value Shipments (LVS)"),
    ("C36", "C36: Shipments to B countries (GBS)"),
    ("C38", "C38: Restricted technology and software (TSR)"),
    ("C40", "C40: Temporary imports, exports and reexports (TMP)"),
    ("C41", "C41: Servicing and replacement of parts and equipment (RPL)"),
    ("C42", "C42: Governments and international organisations (GOV)"),
    ("C43", "C43: Gift parcels and humanitarian donations (GFT)"),
    ("C44", "C44: Technology and software unrestricted (TSU)"),
    ("C45", "C45: Baggage (BAG)"),
    ("C46", "C46: Aircraft and vessels (AVS)"),
    ("C50", "C50: Encryption commodities and software (ENC)"),
    ("C51", "C51: Agricultural commodities (AGR)"),
    ("C53", "C53: Computers (APP)"),
    ("C54", "C54: Short supply, western red cedar"),
    ("C57", "C57: Validated End-User (VEU)"),
    ("C58", "C58: Consumer communications devices (CCD)"),
    ("C59", "C59: Strategic Trade Authorization (STA)"),
    ("C60", "C60: .y 600 series items (DY6)"),
    ("C62", "C62: Support for the Cuban People (SCP)"),
    ("C63", "C63: .y components under 0A501.y (YFA)"),
    ("C64", "C64: Authorized cybersecurity exports (ACE)"),
    ("C65", "C65: Temporary General License (TGL)"),
    ("C66", "C66: Supply chain authorization"),
    ("C67", "C67: Notified advanced computing (NAC)"),
    ("C68", "C68: Advanced computing authorized (ACA)"),
    ("C69", "C69: License Exception Medical (MED)"),
    ("C70", "C70: Implemented export controls (IEC)"),
    ("C71", "C71: High bandwidth memory (HBM)"),
    ("C72", "C72: Restricted fabrication facility (RFF)"),
    ("N01", "N01: NRC specific licence (Form 250/250A)"),
    ("N02", "N02: NRC general licence"),
    ("SAG", "SAG: DDTC agreements"),
    ("SAU", "SAU: Australia ITAR exemptions"),
    ("SCA", "SCA: Canadian ITAR exemption"),
    ("SGB", "SGB: United Kingdom ITAR exemptions"),
    ("S00", "S00: ITAR licence exemption citation"),
    ("S05", "S05: DSP-5 permanent export"),
    ("S61", "S61: DSP-61 temporary import"),
    ("S73", "S73: DSP-73 temporary export"),
    ("S85", "S85: DSP-85 classified articles"),
    ("S94", "S94: Foreign Military Sales letter of acceptance"),
    ("T10", "T10: OFAC specific licence"),
    ("T11", "T11: OFAC general licence"),
    ("T12", "T12: Kimberley Process certificate"),
    ("OPA", "OPA: other partnership government agency licence"),
    ("E01", "E01: DOE/NNSA authorization"),
)
# Appendix F's ECCN column: "Mandatory" (or "Required", or "Must be" one of a list) for these
# codes; E01 does not allow an ECCN; the others allow one.
# TODO(verify): the licence codes that need an ECCN, and E01 that allows none.
ECCN_REQUIRED: Final = frozenset(
    {
        "C30", "C35", "C36", "C38", "C41", "C42", "C43", "C44", "C45", "C46", "C50", "C51",
        "C53", "C54", "C57", "C58", "C59", "C62", "C64", "C65", "C66", "C67", "C68", "C69",
        "C70", "C71", "C72",
    }
)  # fmt: skip
ECCN_NOT_ALLOWED: Final = frozenset({"E01"})
# AESTIR Appendix F: a valid 5-position ECCN from the Commerce Control List, or EAR99 (15 CFR
# 30.6(b)(6): digits and a letter).
# TODO(verify): an ECCN is a digit, a letter A to E and three digits (3A090), or EAR99.
ECCN_PATTERN: Final = r"\d[A-E]\d{3}|EAR99"

# 15 CFR 30.6(a)(9): the port of export in Schedule D terms (8000 for mail); CBP Form 7501 Block 6:
# Schedule D port codes are DDPP, four digits without spaces or hyphens.
# TODO(verify): Schedule D port codes are 4 digits (district + port).
PORT_CODE: Final = r"\d{4}"
PORT_HINT: Final = "4 digits, the Schedule D district and port (DDPP); 8000 for mail"

EEI_FIELDS: Final = (
    FieldSpec(
        "usppi_ein",
        "USPPI EIN",
        FieldKind.TEXT,
        hint="9 digits, like 12-3456789",
        max_length=20,
        normalise=_usppi_ein,
    ),
    FieldSpec(
        "destination_country",
        "Country of ultimate destination",
        FieldKind.TEXT,
        required=True,
        hint="ISO country code",
        max_length=3,
        normalise=_from_result(validate_country),
    ),
    FieldSpec(
        "exemption_citation",
        "Exemption legend (no EEI filed)",
        FieldKind.CHOICE,
        choices=EXEMPTION_CITATIONS,
        hint="printed as NOEEI § ... on the bill of lading or air waybill",
    ),
    FieldSpec("routed_export", "Routed export transaction", FieldKind.BOOL),
    # 15 CFR 30.36(b): the Canada exemption doesn't cover goods stored in Canada for third
    # countries, or moving through Canada to a third destination.
    FieldSpec("onward_from_canada", "Goods go on from Canada to another country", FieldKind.BOOL),
)

EEI_LINE_FIELDS: Final = (
    FieldSpec(
        "schedule_b",
        "Schedule B or HTSUSA number",
        FieldKind.TEXT,
        required=True,
        pattern=r"\d{10}",
        hint="10 digits",
        max_length=20,
        normalise=_digits,
    ),
    FieldSpec(
        "value_usd", "Value at the US port of export (USD)", FieldKind.DECIMAL, required=True
    ),
    FieldSpec(
        "licence_code",
        "Licence or licence exemption code",
        FieldKind.CHOICE,
        choices=LICENCE_CODES,
    ),
    FieldSpec(
        "eccn",
        "ECCN",
        FieldKind.TEXT,
        pattern=ECCN_PATTERN,
        hint="5 characters like 3A090, or EAR99",
        max_length=10,
        normalise=_upper,
    ),
    FieldSpec(
        "origin",
        "Domestic or foreign origin",
        FieldKind.CHOICE,
        required=True,
        choices=(("D", "Domestic"), ("F", "Foreign")),
    ),
    FieldSpec("quantity", "Quantity (Schedule B unit)", FieldKind.DECIMAL),
    FieldSpec("unit", "Schedule B unit of measure", FieldKind.TEXT, max_length=10),
)


def itn_date(itn: str) -> date | None:
    """The acceptance date inside an ITN (X + YYYYMMDD + 6 digits), or None when it isn't a
    date."""
    if not re.fullmatch(ITN_PATTERN, itn):
        return None
    try:
        return date(int(itn[1:5]), int(itn[5:7]), int(itn[7:9]))
    except ValueError:
        return None


def proof_of_filing(itn: str) -> str:
    """The proof of filing citation for the loading document: "AES X20261201123456"."""
    return f"{PROOF_OF_FILING_PREFIX} {itn}"


def exemption_legend(citation: str) -> str:
    """The exemption legend for the loading document: "NOEEI § 30.37(a)"."""
    return f"{EXEMPTION_LEGEND_PREFIX} {citation}"


def schedule_b_totals(d: DeclarationInput) -> dict[str, tuple[Decimal, int]]:
    """The value in US dollars per Schedule B number, summed over the declaration's lines, with
    the first line number that carries it (where an issue points)."""
    totals: dict[str, tuple[Decimal, int]] = {}
    for line in d.lines:
        code, value = line.data.get("schedule_b"), _decimal(line.data.get("value_usd"))
        if not isinstance(code, str) or value is None:
            continue
        total, first = totals.get(code, (Decimal(0), line.line_no))
        totals[code] = (total + value, first)
    return totals


def _licensed(d: DeclarationInput) -> list[int]:
    return [
        ln.line_no
        for ln in d.lines
        if isinstance(ln.data.get("licence_code"), str)
        and ln.data.get("licence_code") != NO_LICENCE_CODE
    ]


def eei_required(d: DeclarationInput) -> bool:
    """True when the export needs EEI (an ITN): a line has a licence code other than NLR, or a
    Schedule B number is over $2,500 and no exemption other than the low-value one is cited."""
    if _licensed(d):
        return True
    citation = d.data.get("exemption_citation")
    over = any(total > LOW_VALUE_LIMIT_USD for total, _ in schedule_b_totals(d).values())
    return over and citation in (None, LOW_VALUE_CITATION)


def itn_date_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The ITN's date part is a real date (X20261301123456 has month 13)."""
    if d.number is not None and itn_date(d.number) is None:
        yield error(
            "number",
            "itn_date",
            f"The ITN's date part ({d.number[1:9]}) isn't a valid date; the ITN is {ITN_HINT}.",
        )


def licence_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """15 CFR 30.2(a)(1)(iv): EEI is filed for licensed shipments whatever their value; with the
    licence code, AESTIR Appendix F says when an ECCN is needed or not allowed."""
    for line in d.lines:
        prefix = f"lines.{line.line_no}.data"
        code = line.data.get("licence_code")
        if not isinstance(code, str):
            continue
        if code != NO_LICENCE_CODE and d.number is None:
            yield error(
                f"{prefix}.licence_code",
                "itn_required_licence",
                f"Line {line.line_no} ships under licence code {code}: file the EEI in AES and "
                "record its ITN, whatever the value (15 CFR 30.2(a)(1)(iv)).",
            )
        if code in ECCN_REQUIRED and not line.data.get("eccn"):
            yield error(
                f"{prefix}.eccn",
                "eccn_required",
                f"Licence code {code} needs the item's ECCN (EAR99 where the code allows it).",
            )
        if code in ECCN_NOT_ALLOWED and line.data.get("eccn"):
            yield error(
                f"{prefix}.eccn",
                "eccn_not_allowed",
                f"Licence code {code} takes no ECCN; remove it.",
            )


def low_value_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """15 CFR 30.37(a): summed per Schedule B number, a total over $2,500 needs an ITN unless
    another exemption is cited; at $2,500 or less (and no licence) no EEI is needed and the
    loading document carries "NOEEI § 30.37(a)"."""
    citation = d.data.get("exemption_citation")
    if d.number is not None and citation is not None:
        yield error(
            "data.exemption_citation",
            "itn_and_exemption",
            "An export carries either its ITN or an exemption legend, not both: remove one.",
        )
        return
    if d.number is not None or not d.lines:
        return
    totals = schedule_b_totals(d)
    over = {code: t for code, t in totals.items() if t[0] > LOW_VALUE_LIMIT_USD}
    if citation in (None, LOW_VALUE_CITATION):
        for code, (total, line_no) in sorted(over.items(), key=lambda item: item[1][1]):
            yield error(
                f"lines.{line_no}.data.value_usd",
                "itn_required",
                f"Schedule B {code} totals {total:,.2f} USD, over the {LOW_VALUE_LIMIT_USD:,} USD "
                "low-value exemption: file the EEI in AES and record its ITN, or cite the "
                "exemption that applies (15 CFR 30.37(a)).",
            )
    if over or _licensed(d):
        return
    unstated = [ln.line_no for ln in d.lines if not ln.data.get("licence_code")]
    if unstated:
        yield warn(
            f"lines.{unstated[0]}.data.licence_code",
            "licence_code_unstated",
            "Give each line's licence code (C33 when no licence is required): the low-value "
            "exemption doesn't cover licensed goods.",
        )
    if citation is None:
        yield warn(
            "data.exemption_citation",
            "eei_not_required",
            "No EEI is needed: every Schedule B number is 2,500 USD or less. Print "
            f"{exemption_legend(LOW_VALUE_CITATION)} on the bill of lading or air waybill "
            "(unless the Export Administration Regulations require EEI for these goods or this "
            "destination).",
        )


def canada_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """15 CFR 30.36: shipments whose country of ultimate destination is Canada need no EEI,
    except licensed ones (30.2(a)(1)(iv)) and goods stored in Canada for, or moving through
    Canada to, another country (30.36(b))."""
    if d.data.get("exemption_citation") != CANADA_CITATION:
        return
    if d.data.get("destination_country") != "CA":
        yield error(
            "data.exemption_citation",
            "canada_exemption_destination",
            f"{exemption_legend(CANADA_CITATION)} covers only shipments whose country of ultimate "
            "destination is Canada.",
        )
    if d.data.get("onward_from_canada") is True:
        yield error(
            "data.onward_from_canada",
            "canada_exemption_onward",
            "Goods stored in Canada for another country, or moving through Canada to another "
            f"country, aren't covered by {exemption_legend(CANADA_CITATION)}: file the EEI.",
        )


def eei_schedule_b_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The line's tariff code, when given, is its Schedule B number."""
    for line in d.lines:
        code = line.data.get("schedule_b")
        if (
            line.tariff_code
            and isinstance(code, str)
            and re.sub(r"\D", "", line.tariff_code) != code
        ):
            yield warn(
                f"lines.{line.line_no}.data.schedule_b",
                "schedule_b_differs",
                f"Line {line.line_no}'s tariff code differs from its Schedule B number.",
            )


def eei_value_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """In a USD declaration, a line's value at the port of export (what the low-value exemption
    sums) is the line's declared value; a difference means one of them is wrong."""
    if d.currency != "USD":
        return
    for line in d.lines:
        value_usd = _decimal(line.data.get("value_usd"))
        if line.value is None or value_usd is None:
            continue
        if abs(line.value - value_usd) > Decimal("0.01"):
            yield warn(
                f"lines.{line.line_no}.data.value_usd",
                "value_usd_differs",
                f"Line {line.line_no}'s value at the US port of export ({value_usd:,.2f} USD) "
                f"differs from its declared value ({line.value:,.2f} USD); the low-value "
                "exemption is checked on the port of export value.",
            )


def _eei_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    citation = d.data.get("exemption_citation")
    return {
        "itn": d.number,
        "proof_of_filing": proof_of_filing(d.number) if d.number is not None else None,
        "exemption_legend": exemption_legend(str(citation)) if citation is not None else None,
        "eei_required": eei_required(d),
        "licensed": bool(_licensed(d)),
        "routed_export": d.data.get("routed_export") is True,
        "aes_accepted": CustomsEffect.CLEARED in effects,
        "exported": CustomsEffect.EXITED in effects,
    }


EEI: Final = DeclarationSchema(
    number_label="ITN",
    number_pattern=ITN_PATTERN,
    number_hint=ITN_HINT,
    office_label="Port of export",
    office_pattern=PORT_CODE,
    office_hint=PORT_HINT,
    value_basis="FOB",
    value_basis_label="Value at the US port of export",
    value_tolerance=Decimal("1"),
    fields=EEI_FIELDS,
    line_fields=EEI_LINE_FIELDS,
    events=(
        EventKind(
            "accepted",
            "AES accepted (ITN)",
            CustomsEffect.CLEARED,
            ref_label="ITN",
            ref_required=True,
        ),
        EventKind("exported", "Goods exported", CustomsEffect.EXITED, "Bill of lading or AWB"),
        EventKind("amendment", "EEI corrected in AES", CustomsEffect.AMENDED, "Correction note"),
    ),
    rules=(
        itn_date_rule,
        licence_rule,
        low_value_rule,
        canada_rule,
        eei_schedule_b_rule,
        eei_value_rule,
    ),
    facts=_eei_facts,
    notes=(
        "File the EEI in AES (AESDirect or your forwarder's software) and record the ITN; the "
        "bill of lading or air waybill carries the citation AES followed by the ITN.",
        "Lines of $2,500 or less per Schedule B number, without a licence, need no EEI: the "
        "loading document carries NOEEI § 30.37(a) instead.",
    ),
)


# ---------------------------------------------------------------------------------------------
# Entry (CBP Form 3461) and entry summary (CBP Form 7501)

# CBP Form 7501 Block 1: the entry number is the 3-character filer code CBP assigns, a 7-digit
# number the filer assigns (leading zeros shown) and a check digit, printed XXX-NNNNNNN-N. The
# same number is used on the entry (19 CFR 142.3) and its summary.
# TODO(verify): the entry number shape (filer code + 7 digits + check digit), hyphens optional,
# and that the CBP Form 3461 carries the same entry number as its CBP Form 7501.
ENTRY_NUMBER: Final = r"[A-Z0-9]{3}-?\d{7}-?\d"
ENTRY_NUMBER_HINT: Final = (
    "filer code (3 characters), 7 digits and a check digit, like B76-0324527-8 (hyphens optional; "
    "matched as XXX-NNNNNNN-N)"
)
# CBP Form 7501 Appendix 1: letters of the filer code become digits (A=1 ... I=9, J=1 ... R=9,
# S=2 ... Z=9); every second digit is doubled (adding 1 and dropping the tens when over 9), the
# others added as they are, and the check digit is 10 minus the units digit of the sum (0 when
# that is 0). A filer CBP authorised to use a check digit factor adds 1 or 2 to it, so a
# mismatch is a warning, not an error.
# TODO(verify): the entry number check digit formula and the check digit factor.
_LETTER_DIGITS: Final = {
    letter: str(value)
    for letters, start in (("ABCDEFGHI", 1), ("JKLMNOPQR", 1), ("STUVWXYZ", 2))
    for value, letter in enumerate(letters, start=start)
}

# CBP Form 7501 Block 2: the two-digit entry type codes.
# TODO(verify): the entry type codes of CBP Form 7501 Block 2 (edition 11/26).
ENTRY_TYPES: Final[tuple[tuple[str, str], ...]] = (
    ("01", "01 Consumption: free and dutiable"),
    ("02", "02 Consumption: quota/visa"),
    ("03", "03 Consumption: antidumping/countervailing duty"),
    ("04", "04 Consumption: appraisement"),
    ("05", "05 Consumption: vessel repair"),
    ("06", "06 Consumption: foreign trade zone"),
    ("07", "07 Consumption: quota/visa and AD/CVD"),
    ("08", "08 Consumption: duty deferral"),
    ("11", "11 Informal: free and dutiable"),
    ("12", "12 Informal: quota other than textiles"),
    ("21", "21 Warehouse"),
    ("22", "22 Re-warehouse"),
    ("23", "23 Temporary importation bond"),
    ("24", "24 Trade fair"),
    ("25", "25 Permanent exhibition"),
    ("26", "26 Foreign trade zone admission"),
    ("31", "31 Warehouse withdrawal for consumption"),
    ("32", "32 Warehouse withdrawal: quota/visa"),
    ("34", "34 Warehouse withdrawal: AD/CVD"),
    ("38", "38 Warehouse withdrawal: quota/visa and AD/CVD"),
    ("51", "51 Government: DCMAO NY military"),
    ("52", "52 Government: other federal agency"),
    ("61", "61 Immediate transportation"),
    ("62", "62 Transportation and exportation"),
    ("63", "63 Immediate exportation"),
)

# CBP Form 7501 Blocks 26-27: the importer number is the IRS EIN (NN-NNNNNNN), the EIN with a
# 2-character suffix, the SSN or the CBP-assigned number YYDDPP-NNNNN (19 CFR 24.5(b)-(d)). SSNs
# are not taken here (a person's identifier; record the EIN or the CBP-assigned number): an SSN
# written NNN-NN-NNNN is refused, and 9 digits without separators are read as an EIN. The
# CBP-assigned number keeps its hyphen, since 11 digits without one are an EIN with a suffix.
# TODO(verify): the CBP-assigned importer number is YYDDPP-NNNNN, all digits.
CBP_ASSIGNED_NUMBER: Final = re.compile(r"(\d{6})-(\d{5})")
SSN_WRITTEN: Final = re.compile(r"\d{3}-\d{2}-\d{4}")
IMPORTER_NUMBER_HINT: Final = (
    "the EIN (12-3456789, optionally with a 2-character suffix) or the CBP-assigned number "
    "(YYDDPP-NNNNN)"
)


def entry_check_digit(number: str) -> int | None:
    """The check digit of an entry number's first 10 characters (filer code + 7 digits), or None
    when the number isn't an entry number."""
    compact = number.replace("-", "")
    if not re.fullmatch(r"[A-Z0-9]{3}\d{7}\d?", compact):
        return None
    digits = [int(_LETTER_DIGITS.get(c, c)) for c in compact[:10]]
    total = 0
    for position, digit in enumerate(digits, start=1):
        if position % 2 == 0:
            doubled = digit * 2
            total += doubled - 9 if doubled > 9 else doubled
        else:
            total += digit
    return (10 - total % 10) % 10


def entry_number_canonical(number: str) -> str:
    """The entry number as XXX-NNNNNNN-N, whether it was typed with hyphens or not, so a CBP Form
    3461 and its 7501 match by number (the framework keeps the number as typed)."""
    compact = number.replace("-", "")
    if not re.fullmatch(r"[A-Z0-9]{3}\d{8}", compact):
        return number
    return f"{compact[:3]}-{compact[3:10]}-{compact[10]}"


def _entry_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    return {
        "entry_number": entry_number_canonical(d.number) if d.number is not None else None,
        "released": CustomsEffect.CLEARED in effects,
    }


def entry_check_digit_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    if d.number is None:
        return
    expected = entry_check_digit(d.number)
    if expected is not None and int(d.number[-1]) != expected:
        yield warn(
            "number",
            "entry_check_digit",
            f"The entry number's check digit should be {expected} (CBP Form 7501 Appendix 1), "
            "unless CBP authorised the filer to use a check digit factor; check the number.",
        )


def _importer_number(raw: str) -> tuple[str | None, str | None]:
    """The EIN (with an optional suffix) normalised to its characters, or the CBP-assigned
    number as YYDDPP-NNNNN."""
    text = raw.strip()
    if SSN_WRITTEN.fullmatch(text):
        return None, f"Importer number: an SSN isn't taken here; give {IMPORTER_NUMBER_HINT}."
    assigned = CBP_ASSIGNED_NUMBER.fullmatch(text)
    if assigned is not None:
        return f"{assigned.group(1)}-{assigned.group(2)}", None
    result = validate_importer_number(raw)
    if result.ok:
        return result.value, None
    return None, f"Importer number: give {IMPORTER_NUMBER_HINT}."


ENTRY_FIELDS: Final = (
    FieldSpec(
        "importer_number",
        "Importer number",
        FieldKind.TEXT,
        required=True,
        hint=IMPORTER_NUMBER_HINT,
        max_length=20,
        normalise=_importer_number,
    ),
    FieldSpec("entry_type", "Entry type", FieldKind.CHOICE, choices=ENTRY_TYPES),
)

ENTRY: Final = DeclarationSchema(
    number_label="Entry number",
    number_pattern=ENTRY_NUMBER,
    number_hint=ENTRY_NUMBER_HINT,
    office_label="Port of entry",
    office_pattern=PORT_CODE,
    office_hint="4 digits, the Schedule D district and port (DDPP)",
    value_basis="FOB",
    value_basis_label="Entered value",
    value_tolerance=Decimal("1"),
    fields=ENTRY_FIELDS,
    events=(
        EventKind("release", "Released by CBP", CustomsEffect.CLEARED, "Release reference"),
        EventKind("amendment", "Entry corrected", CustomsEffect.AMENDED, "Correction reference"),
    ),
    rules=(entry_check_digit_rule,),
    facts=_entry_facts,
    notes=(
        "Your customs broker files the entry (CBP Form 3461 or ACE cargo release) in ACE; record "
        "the entry number here, then the release.",
    ),
)

# 19 CFR 142.12(b): unless filed at the time of entry, the entry summary is filed "within 10
# working days after the time of entry"; 19 CFR 101.1 defines a business day as a weekday other
# than the national holidays of 101.6(a). Counted on the US pack calendar (python-holidays,
# federal) by app/services/calendars `due_date`, from the entry date of CBP Form 7501 Block 7
# (the time of entry, 19 CFR 141.68). Nothing in the core counts a pack `Deadline` forward from a
# declaration yet (reported on #176 under its stop condition), so the due date isn't shown on the
# entry summary until a consumer reads this; `summary_due_rule` warns meanwhile.
# TODO(verify): the entry summary is due 10 working days after the entry date, counted on CBP
# business days (weekdays except the 19 CFR 101.6(a) national holidays).
ENTRY_SUMMARY_DEADLINE: Final = Deadline(
    start=StartEvent.IMPORT_ENTRY,
    days=10,
    day_count=DayCount.WORKING,
    rule="Within 10 working days after the time of entry (19 CFR 142.12(b))",
)


def _entry_date(d: DeclarationInput) -> date | None:
    raw = d.data.get("entry_date")
    return date.fromisoformat(raw) if isinstance(raw, str) else None


_SATURDAY: Final = 5


def weekdays_after(start: date, days: int) -> date:
    """`days` weekdays after `start`, holidays not skipped: the earliest the entry summary can
    fall due (a federal holiday in between only moves it later)."""
    day = start
    for _ in range(days):
        day += timedelta(days=1)
        while day.weekday() >= _SATURDAY:
            day += timedelta(days=1)
    return day


def entry_date_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The summary is filed at or after the entry (Block 3 summary date, Block 7 entry date)."""
    entered = _entry_date(d)
    if d.declaration_date is None or entered is None:
        return
    if d.declaration_date < entered:
        yield error(
            "data.entry_date",
            "summary_before_entry",
            "The entry summary can't be dated before the entry date.",
        )


def summary_due_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """A pack-side approximation of ENTRY_SUMMARY_DEADLINE until the core counts declaration
    deadlines on the US calendar: a summary dated after 10 weekdays from the entry may be late.
    It counts weekdays only, so a federal holiday in between can make the warning early, never
    silent when the summary is late.
    Follow-up: replace it with the calendar-based due date once a core consumer exists (the
    stop-condition report on #176)."""
    entered = _entry_date(d)
    if d.declaration_date is None or entered is None:
        return
    days = ENTRY_SUMMARY_DEADLINE.days
    assert days is not None  # a day count, not months
    earliest_due = weekdays_after(entered, days)
    if d.declaration_date > earliest_due:
        yield warn(
            "declaration_date",
            "summary_may_be_late",
            f"The entry summary is due within {days} working days after the entry date: by "
            f"{earliest_due.isoformat()} counting weekdays, later if a federal holiday falls in "
            "between (19 CFR 142.12(b)). Check it was filed on time; a late summary can cost "
            "liquidated damages.",
        )


def _summary_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    entered = _entry_date(d)
    return {
        "entry_number": entry_number_canonical(d.number) if d.number is not None else None,
        "entry_date": entered.isoformat() if entered is not None else None,
        "summary_accepted": CustomsEffect.CLEARED in effects,
    }


# The release belongs to the entry (CBP Form 3461 or ACE cargo release), also when the summary is
# filed with it; the summary's own event is CBP's acceptance of it. That keeps one release per
# import: recording a second one here would show a second clearance of the same goods.
ENTRY_SUMMARY: Final = DeclarationSchema(
    number_label="Entry number",
    number_pattern=ENTRY_NUMBER,
    number_hint=ENTRY_NUMBER_HINT,
    office_label="Port of entry",
    office_pattern=PORT_CODE,
    office_hint="4 digits, the Schedule D district and port (DDPP)",
    value_basis="FOB",
    value_basis_label="Entered value",
    value_tolerance=Decimal("1"),
    fields=(
        *ENTRY_FIELDS,
        FieldSpec("entry_date", "Entry date", FieldKind.DATE),
    ),
    events=(
        EventKind(
            "summary_accepted",
            "Entry summary accepted by CBP",
            CustomsEffect.CLEARED,
            "Acceptance reference",
        ),
        EventKind(
            "amendment", "Entry summary corrected", CustomsEffect.AMENDED, "Correction reference"
        ),
    ),
    rules=(entry_check_digit_rule, entry_date_rule, summary_due_rule),
    facts=_summary_facts,
    notes=(
        "The entry summary (CBP Form 7501) is due within 10 working days after the time of entry, "
        "with estimated duties, unless it was filed with the entry.",
        "Record CBP's release on the entry (CBP Form 3461 or cargo release), and the summary's "
        "acceptance here.",
    ),
)


# ---------------------------------------------------------------------------------------------
# Importer Security Filing (ISF)

# 19 CFR 149.3(a): the importer's ten data elements, the manufacturer (or supplier), country of
# origin and HTSUS number linked per line item at the six-digit level or more. The container
# stuffing location and consolidator may follow up to 24 hours before arrival (149.2,
# ADVANCE_FILINGS), so they are not required to save the record.
# TODO(verify): the ISF data elements of 19 CFR 149.3(a) and their line-level link.
ISF_FIELDS: Final = (
    FieldSpec("seller", "Seller", FieldKind.TEXT, required=True, max_length=300),
    FieldSpec("buyer", "Buyer", FieldKind.TEXT, required=True, max_length=300),
    FieldSpec(
        "importer_number",
        "Importer of record number",
        FieldKind.TEXT,
        required=True,
        hint=IMPORTER_NUMBER_HINT,
        max_length=20,
        normalise=_importer_number,
    ),
    FieldSpec(
        "consignee_number",
        "Consignee number",
        FieldKind.TEXT,
        required=True,
        hint=IMPORTER_NUMBER_HINT,
        max_length=20,
        normalise=_importer_number,
    ),
    FieldSpec("ship_to", "Ship to party", FieldKind.TEXT, required=True, max_length=300),
    FieldSpec(
        "container_stuffing_location",
        "Container stuffing location",
        FieldKind.TEXT,
        max_length=300,
    ),
    FieldSpec("consolidator", "Consolidator (stuffer)", FieldKind.TEXT, max_length=300),
)

ISF_LINE_FIELDS: Final = (
    FieldSpec(
        "manufacturer",
        "Manufacturer (or supplier)",
        FieldKind.TEXT,
        required=True,
        max_length=300,
    ),
    FieldSpec(
        "country_of_origin",
        "Country of origin",
        FieldKind.TEXT,
        required=True,
        hint="ISO country code",
        max_length=3,
        normalise=_from_result(validate_country),
    ),
    FieldSpec(
        "htsus",
        "HTSUS number",
        FieldKind.TEXT,
        required=True,
        pattern=r"\d{6}(?:\d{2}){0,2}",
        hint="6, 8 or 10 digits",
        max_length=20,
        normalise=_digits,
    ),
)


def isf_late_elements_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    for key, label in (
        ("container_stuffing_location", "container stuffing location"),
        ("consolidator", "consolidator"),
    ):
        if not d.data.get(key):
            yield warn(
                f"data.{key}",
                "isf_element_pending",
                f"Add the {label} no later than 24 hours before the vessel arrives in the US.",
            )


# The ISF releases nothing: its events are recorded without clearing the import (the entry's
# release does that), so they carry the record-only effect.
ISF: Final = DeclarationSchema(
    number_label="ISF transaction number",
    office_label="US port of unlading",
    value_basis="FOB",
    fields=ISF_FIELDS,
    line_fields=ISF_LINE_FIELDS,
    events=(
        EventKind("filed", "ISF filed", CustomsEffect.AMENDED, "ISF transaction number"),
        EventKind("accepted", "ISF accepted by CBP", CustomsEffect.AMENDED, "Acceptance reference"),
        EventKind("amendment", "ISF updated", CustomsEffect.AMENDED, "Update reference"),
    ),
    rules=(isf_late_elements_rule,),
    notes=(
        "For cargo arriving by vessel: file the ISF no later than 24 hours before the cargo is "
        "laden at the foreign port; the stuffing location and consolidator may follow up to 24 "
        "hours before arrival.",
    ),
)


# What each datum rests on (TICKET_STANDARD §10, ADR 0230). The register entries US-EEI-*,
# US-ENTRY-* and US-ISF-* in docs/reference/verify_register.yaml carry the same items.
PROVENANCE: Final[dict[str, Provenance]] = {
    "itn": to_verify(
        CENSUS_ITN,
        FTR_30_1,
        FTR_APPENDIX_B,
        what=(
            f"{_EXPORT_COMPLIANCE}: the ITN is X, the acceptance date (YYYYMMDD) and 6 digits, and "
            "the proof of filing citation is AES followed by the ITN."
        ),
    ),
    "low_value_exemption": to_verify(
        FTR_30_37,
        FTR_30_2,
        FTR_30_6,
        what=(
            f"{_EXPORT_COMPLIANCE}: EEI is not required for Schedule B numbers of $2,500 or less "
            "per USPPI, consignee and conveyance, summed over items of the same number (domestic "
            "and foreign origin summed here), except licensed shipments."
        ),
    ),
    "exemption_citations": to_verify(
        FTR_APPENDIX_B,
        FTR_30_37,
        what=(
            f"{_EXPORT_COMPLIANCE}: the NOEEI legends a shipment without an ITN may cite "
            "(30.36, 30.37(a)-(y), 30.39, 30.40(a)-(c), 30.2(d)(1)-(5))."
        ),
    ),
    "canada_exemption": to_verify(
        FTR_30_36,
        what=(
            f"{_EXPORT_COMPLIANCE}: no EEI for shipments whose ultimate destination is Canada, "
            "except licensed goods and goods stored in or moving through Canada to another country."
        ),
    ),
    "licence_codes": to_verify(
        AESTIR_F,
        FTR_30_2,
        EAR_758_1,
        what=(
            f"{_EXPORT_COMPLIANCE}: the AESTIR Appendix F licence codes, C33 as the no-licence "
            "code, the codes that need an ECCN, and that any other code needs an ITN at any value."
        ),
    ),
    "port_codes": to_verify(
        FTR_30_6,
        CBP_7501,
        what=f"{_BROKER}: Schedule D port codes are 4 digits (district and port).",
    ),
    "entry_number": to_verify(
        CBP_7501,
        CFR_142_3,
        FR_3461,
        what=(
            f"{_BROKER}: the entry number is a 3-character filer code, 7 digits and a check digit "
            "(CBP Form 7501 Appendix 1), the same on CBP Forms 3461 and 7501."
        ),
    ),
    "importer_number": to_verify(
        CFR_24_5,
        CBP_7501,
        what=(
            f"{_BROKER}: the importer number is the EIN (with an optional suffix) or the "
            "CBP-assigned number YYDDPP-NNNNN; SSNs are not taken."
        ),
    ),
    "entry_types": to_verify(
        CBP_7501,
        CFR_142_11,
        what=f"{_BROKER}: the entry type codes of CBP Form 7501 Block 2.",
    ),
    "entry_summary_deadline": to_verify(
        CFR_142_12,
        CFR_101,
        CFR_141_68,
        what=(
            f"{_BROKER}: the entry summary is due 10 working days after the time of entry, "
            "counted on CBP business days."
        ),
    ),
    "isf_elements": to_verify(
        CFR_149_3,
        what=f"{_BROKER}: the ISF data elements of 19 CFR 149.3(a).",
    ),
}
