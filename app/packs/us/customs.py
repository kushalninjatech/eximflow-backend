"""United States: the EEI, entry (CBP Form 3461), entry summary (CBP Form 7501) and ISF schemas
(ADR 0098).

Exports are reported as Electronic Export Information (EEI) in AES; AES answers with an Internal
Transaction Number (ITN), and the proof of filing citation "AES" + ITN goes on the bill of lading
or air waybill. Shipments the Foreign Trade Regulations exempt carry an exemption legend instead
("NOEEI § 30.37(a)" for low-value lines, "NOEEI § 30.36" for Canada). Imports are entered on CBP
Form 3461 (or its ACE cargo release equivalent), then summarised on CBP Form 7501 within ten
working days after the time of entry; vessel cargo also needs an Importer Security Filing (ISF)
before loading abroad. We record what was filed and what CBP did; nothing here files anything.

Every datum stays `to_verify` until a customs broker or export compliance expert signs it off.
Read on 2026-12-05, the CFR 2026 edition on govinfo.gov (no Federal Register rule since changes
the parts used here; #497):
- 15 CFR 30.1 (ITN, routed export), 30.2(a)(1)(iv) (EEI regardless of value), 30.6 (data
  elements, (b)(5) licence number and (b)(15) licence value), 30.7 and Appendix B to part 30
  (proof of filing citation, exemption legends), 30.36 (Canada) and 30.37 (miscellaneous
  exemptions: (a) the $2,500 low-value exemption, tested per origin; (y) Country Group E:1/E:2).
- 15 CFR 758.1(b) (EEI whatever the value under the EAR), (c)(4) and (g)(3) (the ECCN on NLR
  lines), and part 740 Supplement No. 1 (Country Groups E:1 and E:2).
- AESTIR Appendix F (CBP, 23 November 2026): licence and licence exemption type codes, C33 = No
  License Required, when each code needs an ECCN, the licence number or symbol to report and
  whether a licence value is required.
Read on 2026-12-04:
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
from collections.abc import Callable, Iterable, Mapping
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
from app.packs.us import export_controls
from app.packs.us.export_controls import CHINA_RUSSIA_VENEZUELA, E1_E2_COUNTRIES
from app.packs.us.registrations import validate_importer_number
from app.validators.iso import validate_country
from app.validators.result import Result

READ_ON: Final = "read 2026-12-04"
_ECFR: Final = "https://www.ecfr.gov/current"
# 15 CFR (the FTR and the EAR): the CFR 2026 edition on govinfo.gov, re-read for #497.
READ_ON_CFR_2026: Final = "CFR 2026 ed., read 2026-12-05"
_FTR: Final = "https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol1/xml/CFR-2026-title15-vol1"
FTR_30_1: Final = f"{_FTR}-sec30-1.xml (15 CFR 30.1; {READ_ON_CFR_2026})"
FTR_30_2: Final = f"{_FTR}-sec30-2.xml (15 CFR 30.2(a)(1)(iv); {READ_ON_CFR_2026})"
FTR_30_6: Final = f"{_FTR}-sec30-6.xml (15 CFR 30.6; {READ_ON_CFR_2026})"
FTR_30_7: Final = f"{_FTR}-sec30-7.xml (15 CFR 30.7; {READ_ON_CFR_2026})"
FTR_30_36: Final = f"{_FTR}-sec30-36.xml (15 CFR 30.36; {READ_ON_CFR_2026})"
FTR_30_37: Final = f"{_FTR}-sec30-37.xml (15 CFR 30.37; {READ_ON_CFR_2026})"
FTR_APPENDIX_B: Final = (
    f"{_FTR}-part30-appB.xml "
    f"(Appendix B to part 30, AES filing citation, exemption and exclusion legends; "
    f"{READ_ON_CFR_2026})"
)
EAR_758_1: Final = export_controls.EAR_758_1
EAR_740_SUPP1: Final = export_controls.EAR_740_SUPP1
AESTIR_F: Final = (
    "https://www.cbp.gov/sites/default/files/2026-11/aestir_appendix_f_20261123_508.pdf "
    "(AESTIR Appendix F, License and License Exemption Type Codes and Reporting Guidelines, "
    "23 November 2026; read 2026-12-05)"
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
# (30.6(a)(17)). "Items of domestic and foreign origin under the same commodity classification
# number must be reported separately and EEI filing is required when either is over $2,500": the
# owner chose to follow that (ADR 0454, option C), so each origin is summed on its own and the two
# are never added; when each is $2,500 or less but together they are over, an information note
# says no filing is required. Values are compared as given (30.6(a)(17) rounds to whole dollars).
# TODO(verify): the $2,500 low-value exemption per Schedule B number, domestic and foreign origin
# tested separately, compared before rounding to whole dollars.
LOW_VALUE_LIMIT_USD: Final = Decimal("2500")
# True: the test runs per (Schedule B number, origin), as 30.37(a) says (option A/C of #497).
# False: both origins of one number are summed together (option B, the stricter reading).
LOW_VALUE_BY_ORIGIN: Final = True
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
# AESTIR Appendix F, Tables A to G (23 November 2026): every licence and licence exemption type
# code (C73 to C80 and the voluntary disclosure codes VDC, VDS and VDO added in 2026).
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
    ("C73", "C73: Artificial Intelligence Authorization (AIA)"),
    ("C74", "C74: Advanced Compute Manufacturing (ACM)"),
    ("C75", "C75: Low Processing Performance (LPP)"),
    ("C76", "C76: Universal Validated End-User (UVEU)"),
    ("C77", "C77: National Validated End-User (NVEU)"),
    ("C78", "C78: Syria Peace and Prosperity (SPP)"),
    ("C79", "C79: Fab License"),
    ("C80", "C80: Encryption Licensing Arrangement"),
    ("VDC", "VDC: Commerce voluntary self-disclosure"),
    ("VDS", "VDS: State voluntary disclosure"),
    ("VDO", "VDO: other partner government agency voluntary disclosure"),
)
# Appendix F's ECCN column: "Mandatory" (or "Required", or "Must be" one of a list) for these
# codes; E01 does not allow an ECCN; the others allow one.
# TODO(verify): the licence codes that need an ECCN, and E01 that allows none.
ECCN_REQUIRED: Final = frozenset(
    {
        "C30", "C35", "C36", "C38", "C41", "C42", "C43", "C44", "C45", "C46", "C50", "C51",
        "C53", "C54", "C57", "C58", "C59", "C62", "C64", "C65", "C66", "C67", "C68", "C69",
        "C70", "C71", "C72", "C73", "C74", "C75", "C76", "C77", "C78", "C79", "C80",
    }
)  # fmt: skip
ECCN_NOT_ALLOWED: Final = frozenset({"E01"})

# AESTIR Appendix F (23 November 2026), the "License Number" column (15 CFR 30.6(b)(5)): the
# fixed symbol to report for a licence exception or authorisation ("NLR" for C33), the codes that
# need a licence, permit, case or citation number, and the codes whose licence value is required
# (30.6(b)(15): the value designated on the export licence).
# TODO(verify): the licence number symbols, the codes that need a licence number and the codes
# that need a licence value, per AESTIR Appendix F of 23 November 2026.
LICENCE_SYMBOLS: Final[dict[str, str]] = {
    "C33": "NLR", "C35": "LVS", "C36": "GBS", "C38": "TSR", "C40": "TMP", "C41": "RPL",
    "C42": "GOV", "C43": "GFT", "C44": "TSU", "C45": "BAG", "C46": "AVS", "C50": "ENC",
    "C53": "APP", "C54": "SS-WRC", "C57": "VEU", "C58": "CCD", "C59": "STA", "C60": "DY6",
    "C62": "SCP", "C63": "YFA", "C64": "ACE", "C65": "TGL", "C66": "SCAL", "C68": "ACA",
    "C69": "MED", "C70": "IEC", "C71": "HBM", "C72": "RFF", "C73": "AIA", "C74": "ACM",
    "C75": "LPP", "C76": "UVEU", "C77": "NVEU", "C78": "SPP", "OPA": "OPA", "E01": "AEA",
}  # fmt: skip
LICENCE_NUMBER_REQUIRED: Final[frozenset[str]] = frozenset(
    {
        "C30", "C51", "C67", "C79", "C80", "N01", "N02", "S05", "S61", "S73", "S85", "S94",
        "T10", "T11", "T12",
    }
)  # fmt: skip
LICENCE_VALUE_REQUIRED: Final[frozenset[str]] = frozenset(
    {"C30", "C67", "C80", "S05", "S61", "S73", "S85", "S94", "T12"}
)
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
    # 15 CFR 758.1(b)(8): a party to the export on the Unverified List (Supp. No. 6 to part 744).
    FieldSpec("unverified_list_party", "A party is on the BIS Unverified List", FieldKind.BOOL),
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
    # 15 CFR 30.6(b)(5) and (b)(15); AESTIR Appendix F's licence number and licence value columns.
    FieldSpec(
        "licence_number",
        "Licence number or authorisation symbol",
        FieldKind.TEXT,
        max_length=50,
        normalise=_upper,
        hint="the licence number, the exception symbol (LVS, GBS, ...), or NLR for C33",
    ),
    FieldSpec("licence_value_usd", "Licence value (USD)", FieldKind.DECIMAL),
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


type TotalKey = tuple[str, str | None]

_ORIGIN_LABELS: Final = {"D": "domestic", "F": "foreign"}


def schedule_b_totals(d: DeclarationInput) -> dict[TotalKey, tuple[Decimal, int]]:
    """The value in US dollars per Schedule B number, summed over the declaration's lines, with
    the first line number that carries it (where an issue points). With `LOW_VALUE_BY_ORIGIN`
    the key is (Schedule B number, origin "D" or "F"): items of domestic and foreign origin are
    summed separately (15 CFR 30.37(a)); otherwise it is (Schedule B number, None)."""
    totals: dict[TotalKey, tuple[Decimal, int]] = {}
    for line in d.lines:
        code, value = line.data.get("schedule_b"), _decimal(line.data.get("value_usd"))
        if not isinstance(code, str) or value is None:
            continue
        origin = line.data.get("origin") if LOW_VALUE_BY_ORIGIN else None
        key = (code, origin if isinstance(origin, str) else None)
        total, first = totals.get(key, (Decimal(0), line.line_no))
        totals[key] = (total + value, first)
    return totals


def _over_limit(d: DeclarationInput) -> dict[TotalKey, tuple[Decimal, int]]:
    return {key: t for key, t in schedule_b_totals(d).items() if t[0] > LOW_VALUE_LIMIT_USD}


def _combined_over_limit(d: DeclarationInput) -> dict[str, tuple[Decimal, int]]:
    """Schedule B numbers whose origins are each $2,500 or less but together over it (ADR 0454,
    option C: an information note, never a filing requirement)."""
    if not LOW_VALUE_BY_ORIGIN:
        return {}
    per_code: dict[str, tuple[Decimal, int]] = {}
    any_over: set[str] = set()
    for (code, _), (total, first) in schedule_b_totals(d).items():
        if total > LOW_VALUE_LIMIT_USD:
            any_over.add(code)
        summed, line_no = per_code.get(code, (Decimal(0), first))
        per_code[code] = (summed + total, min(line_no, first))
    return {
        code: t
        for code, t in per_code.items()
        if code not in any_over and t[0] > LOW_VALUE_LIMIT_USD
    }


def _licensed(d: DeclarationInput) -> list[int]:
    return [
        ln.line_no
        for ln in d.lines
        if isinstance(ln.data.get("licence_code"), str)
        and ln.data.get("licence_code") != NO_LICENCE_CODE
    ]


def _eccn(line_data: Mapping[str, object]) -> str | None:
    value = line_data.get("eccn")
    return value.strip().upper() if isinstance(value, str) and value.strip() else None


def _destination(d: DeclarationInput) -> str | None:
    value = d.data.get("destination_country")
    return value.strip().upper() if isinstance(value, str) else None


# 15 CFR 758.1(b): the EAR cases that need EEI whatever the value (the EEI rule of 30.2(a)(1)(iv)
# overrides 30.37). (b)(1) Country Group E:1 or E:2, waived only by the listed shipments of
# 30.37(y); (b)(10) any CCL item (an ECCN, never EAR99) to China with Hong Kong, Russia or
# Venezuela, waived only by the government exemptions 758.1(c)(4) names (30.39, 30.40(a)-(c));
# (b)(3) 9x515 and 600-series items, except the .y paragraphs (C60 DY6), whatever is cited, the
# Canada exemption included; (b)(9) firearms 0A506 and 0A507 except under BAG (C45), while 0A501,
# 0A502, 0A505 and 0A508 depend on the paragraph and only warn; (b)(8) a party on the Unverified
# List, as a person states it. (b)(6) and (b)(11) are not checked (ADR 0454).
# TODO(verify): the 758.1(b) cases that need EEI whatever the value, and their waivers.
E1_E2_WAIVERS: Final = frozenset({"30.37(y)"})
CN_RU_VE_WAIVERS: Final = frozenset({"30.39", "30.40(a)", "30.40(b)", "30.40(c)"})
SERIES_600_OR_9X515: Final = re.compile(r"\d[A-E]6\d{2}|9[A-E]515")
DY6_CODE: Final = "C60"
BAG_CODE: Final = "C45"
FIREARMS_ALWAYS: Final = frozenset({"0A506", "0A507"})
FIREARMS_BY_PARAGRAPH: Final = frozenset({"0A501", "0A502", "0A505", "0A508"})


def ear_reporting_reasons(d: DeclarationInput) -> list[tuple[int | None, str]]:
    """The 15 CFR 758.1(b) cases this declaration falls in, as (line number, or None for the
    whole declaration, reason code), before any waiver. Reason codes: `e1_e2_destination`,
    `cn_ru_ve_ccl_item`, `600_series_or_9x515`, `firearms`, `unverified_list_party`."""
    reasons: list[tuple[int | None, str]] = []
    destination = _destination(d)
    if destination in E1_E2_COUNTRIES:
        reasons.append((None, "e1_e2_destination"))
    if d.data.get("unverified_list_party") is True:
        reasons.append((None, "unverified_list_party"))
    for line in d.lines:
        eccn, code = _eccn(line.data), line.data.get("licence_code")
        if eccn is None:
            continue
        if destination in CHINA_RUSSIA_VENEZUELA and eccn != export_controls.EAR.not_listed_code:
            reasons.append((line.line_no, "cn_ru_ve_ccl_item"))
        if SERIES_600_OR_9X515.match(eccn) and code != DY6_CODE:
            reasons.append((line.line_no, "600_series_or_9x515"))
        if eccn[:5] in FIREARMS_ALWAYS and code != BAG_CODE:
            reasons.append((line.line_no, "firearms"))
    return reasons


def _waived(d: DeclarationInput, reason: str) -> bool:
    citation = d.data.get("exemption_citation")
    if reason == "e1_e2_destination":
        return citation in E1_E2_WAIVERS
    if reason == "cn_ru_ve_ccl_item":
        return citation in CN_RU_VE_WAIVERS
    return False


def _ear_reasons_unwaived(d: DeclarationInput) -> list[tuple[int | None, str]]:
    return [(n, r) for n, r in ear_reporting_reasons(d) if not _waived(d, r)]


def authorisation(line_data: Mapping[str, object]) -> str | None:
    """What the EEI line reports as its licence number (15 CFR 30.6(b)(5)): the fixed symbol of
    its licence code ("NLR" for C33), else the licence number given, else None."""
    code = line_data.get("licence_code")
    if isinstance(code, str) and code in LICENCE_SYMBOLS:
        return LICENCE_SYMBOLS[code]
    number = line_data.get("licence_number")
    return number.strip() if isinstance(number, str) and number.strip() else None


def eei_required(d: DeclarationInput) -> bool:
    """True when the export needs EEI (an ITN): a line has a licence code other than NLR, a
    15 CFR 758.1(b) case applies and isn't waived, or a Schedule B number (per origin) is over
    $2,500 and no exemption other than the low-value one is cited."""
    if _licensed(d) or _ear_reasons_unwaived(d):
        return True
    citation = d.data.get("exemption_citation")
    return bool(_over_limit(d)) and citation in (None, LOW_VALUE_CITATION)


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
    licence code, AESTIR Appendix F says when an ECCN is needed or not allowed, which licence
    number or symbol is reported (30.6(b)(5)) and when the licence value is (30.6(b)(15)); on NLR
    lines the ECCN is required for China, Russia and Venezuela (15 CFR 758.1(g)(3))."""
    destination = _destination(d)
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
        number = line.data.get("licence_number")
        given = number.strip().upper() if isinstance(number, str) and number.strip() else None
        if code in LICENCE_NUMBER_REQUIRED and given is None:
            yield error(
                f"{prefix}.licence_number",
                "licence_number_required",
                f"Licence code {code} needs the licence, permit or case number (or the citation) "
                "it ships under (15 CFR 30.6(b)(5); AESTIR Appendix F).",
            )
        symbol = LICENCE_SYMBOLS.get(code)
        if symbol is not None and given is not None and given != symbol:
            yield error(
                f"{prefix}.licence_number",
                "licence_symbol_mismatch",
                f"Licence code {code} is reported with the symbol {symbol}, not {given}: give "
                f"{symbol} or leave the licence number blank (AESTIR Appendix F).",
            )
        licence_value = _decimal(line.data.get("licence_value_usd"))
        if code in LICENCE_VALUE_REQUIRED and not (
            licence_value is not None and licence_value.is_finite() and licence_value > 0
        ):
            yield error(
                f"{prefix}.licence_value_usd",
                "licence_value_required",
                f"Licence code {code} needs the licence value, the value designated on the export "
                "licence, above zero (15 CFR 30.6(b)(15); AESTIR Appendix F).",
            )
        if code == NO_LICENCE_CODE and not line.data.get("eccn"):
            if destination in CHINA_RUSSIA_VENEZUELA:
                yield error(
                    f"{prefix}.eccn",
                    "eccn_required",
                    f"Line {line.line_no} goes to China, Hong Kong, Russia or Venezuela under "
                    "NLR: give the item's ECCN (EAR99 when it isn't on the Commerce Control "
                    "List), whatever the reason for control (15 CFR 758.1(g)(3)).",
                )
            elif d.number is not None:
                yield warn(
                    f"{prefix}.eccn",
                    "eccn_if_controlled",
                    f"Give line {line.line_no}'s ECCN if the item has a reason for control other "
                    "than anti-terrorism (AT): the EEI reports it on NLR lines then (15 CFR "
                    "758.1(g)(3)).",
                )


def _origin_text(origin: str | None) -> str:
    label = _ORIGIN_LABELS.get(origin or "")
    return f" ({label} origin)" if label else ""


def low_value_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """15 CFR 30.37(a): summed per Schedule B number (and per origin, `LOW_VALUE_BY_ORIGIN`), a
    total over $2,500 needs an ITN unless another exemption is cited; at $2,500 or less (and no
    licence) no EEI is needed and the loading document carries "NOEEI § 30.37(a)". When the
    origins are each $2,500 or less but together over, an information note says so (ADR 0454)."""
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
    over = _over_limit(d)
    if citation in (None, LOW_VALUE_CITATION):
        for (code, origin), (total, line_no) in sorted(over.items(), key=lambda item: item[1][1]):
            yield error(
                f"lines.{line_no}.data.value_usd",
                "itn_required",
                f"Schedule B {code}{_origin_text(origin)} totals {total:,.2f} USD, over the "
                f"{LOW_VALUE_LIMIT_USD:,} USD low-value exemption: file the EEI in AES and record "
                "its ITN, or cite the exemption that applies (15 CFR 30.37(a)).",
            )
    licensed = _licensed(d)
    # Per Schedule B number: a code whose origins are each under the limit gets the note even
    # when another code is over it (only licensed goods need EEI whatever the value).
    if citation in (None, LOW_VALUE_CITATION) and not licensed:
        combined = _combined_over_limit(d)
        for code, (total, line_no) in sorted(combined.items(), key=lambda item: item[1][1]):
            yield warn(
                f"lines.{line_no}.data.value_usd",
                "eei_optional_combined_over_threshold",
                f"Schedule B {code} totals {total:,.2f} USD with its domestic and foreign origin "
                f"items together, but each origin is {LOW_VALUE_LIMIT_USD:,} USD or less: no EEI "
                "filing is required (15 CFR 30.37(a) tests each origin separately). You may "
                "still file, and your forwarder or broker may ask you to.",
            )
    if over or licensed:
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
            "No EEI is needed: every Schedule B number is 2,500 USD or less (each origin on its "
            f"own). Print {exemption_legend(LOW_VALUE_CITATION)} on the bill of lading or air "
            "waybill (unless the Export Administration Regulations require EEI for these goods "
            "or this destination).",
        )


def ear_reporting_rule(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """15 CFR 758.1(b): EEI whatever the value in the EAR cases (see `ear_reporting_reasons`).
    Only without an ITN: a declaration with one has filed."""
    if d.number is not None:
        return
    for line_no, reason in _ear_reasons_unwaived(d):
        path = f"lines.{line_no}.data.eccn" if line_no is not None else None
        if reason == "e1_e2_destination":
            yield error(
                "data.destination_country",
                "itn_required_ear",
                "The destination is in Country Group E:1 or E:2: file the EEI in AES and record "
                "its ITN whatever the value, unless a shipment listed in "
                f"{exemption_legend('30.37(y)')} applies (15 CFR 758.1(b)(1)).",
            )
        elif reason == "unverified_list_party":
            yield error(
                "data.unverified_list_party",
                "itn_required_ear",
                "A party to this export is on the BIS Unverified List: file the EEI in AES and "
                "record its ITN whatever the value (15 CFR 758.1(b)(8)).",
            )
        elif reason == "cn_ru_ve_ccl_item":
            yield error(
                str(path),
                "itn_required_ear",
                f"Line {line_no} is on the Commerce Control List and goes to China (Hong Kong "
                "included), Russia or Venezuela: file the EEI in AES and record its ITN whatever "
                "the value (15 CFR 758.1(b)(10)).",
            )
        elif reason == "600_series_or_9x515":
            yield error(
                str(path),
                "itn_required_ear",
                f"Line {line_no} is a 9x515 or 600-series item: file the EEI in AES and record its "
                "ITN whatever the value and destination, Canada included (15 CFR 758.1(b)(3)).",
            )
        elif reason == "firearms":
            yield error(
                str(path),
                "itn_required_ear",
                f"Line {line_no} is a firearm or shotgun item (0A506 or 0A507): file the EEI in "
                "AES and record its ITN whatever the value, unless it ships under License "
                "Exception BAG (15 CFR 758.1(b)(9)).",
            )
    for line in d.lines:
        eccn = _eccn(line.data)
        if (
            eccn is not None
            and eccn[:5] in FIREARMS_BY_PARAGRAPH
            and line.data.get("licence_code") != BAG_CODE
        ):
            yield warn(
                f"lines.{line.line_no}.data.eccn",
                "ear_reporting_check",
                f"Line {line.line_no} ({eccn}) may need EEI whatever the value: it depends on "
                "the paragraph (0A501.a or .b, a shotgun barrel under 18 inches, ammunition "
                "other than 0A505.c). Check it, and file the EEI if it applies (15 CFR "
                "758.1(b)(9)).",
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
        "ear_reporting": bool(_ear_reasons_unwaived(d)),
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
        ear_reporting_rule,
        eei_schedule_b_rule,
        eei_value_rule,
    ),
    facts=_eei_facts,
    notes=(
        "File the EEI in AES (AESDirect or your forwarder's software) and record the ITN; the "
        "bill of lading or air waybill carries the citation AES followed by the ITN.",
        "Lines of $2,500 or less per Schedule B number, without a licence, need no EEI: the "
        "loading document carries NOEEI § 30.37(a) instead.",
        "Domestic and foreign origin items of one Schedule B number are tested separately "
        "against the $2,500 (15 CFR 30.37(a)).",
        "The Export Administration Regulations require EEI whatever the value for Country Group "
        "E:1 and E:2 destinations, Commerce Control List items to China (Hong Kong included), "
        "Russia or Venezuela, 9x515 and 600-series items, listed firearms and parties on the "
        "Unverified List (15 CFR 758.1(b)).",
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
            "per USPPI, consignee and conveyance, summed over items of the same number and "
            "origin (domestic and foreign origin tested separately, 30.37(a)), except licensed "
            "shipments and the 758.1(b) cases."
        ),
    ),
    "exemption_citations": to_verify(
        FTR_APPENDIX_B,
        FTR_30_37,
        EAR_758_1,
        what=(
            f"{_EXPORT_COMPLIANCE}: the NOEEI legends a shipment without an ITN may cite "
            "(30.36, 30.37(a)-(y), 30.39, 30.40(a)-(c), 30.2(d)(1)-(5)), and the only ones that "
            "waive a 758.1(b) case: 30.37(y) for E:1/E:2, 30.39 and 30.40(a)-(c) for China, "
            "Russia and Venezuela (758.1(c)(4))."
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
            f"{_EXPORT_COMPLIANCE}: the AESTIR Appendix F (23 November 2026) licence codes, "
            "C73-C80 and VDC/VDS/VDO included, C33 as the no-licence code, the codes that need "
            "an ECCN, and that any other code needs an ITN at any value."
        ),
    ),
    "ear_reporting": to_verify(
        EAR_758_1,
        EAR_740_SUPP1,
        FTR_30_2,
        FTR_30_37,
        what=(
            f"{_EXPORT_COMPLIANCE}: the 758.1(b) cases that need EEI whatever the value (E:1/E:2 "
            "= CU, IR, KP, SY; CCL items to CN, HK, RU, VE; 9x515 and 600 series except C60; "
            "0A506/0A507 except C45, 0A501/0A502/0A505/0A508 by paragraph; the Unverified "
            "List), their waivers, and the ECCN on NLR lines (758.1(g)(3))."
        ),
    ),
    "licence_authority": to_verify(
        AESTIR_F,
        FTR_30_6,
        what=(
            f"{_EXPORT_COMPLIANCE}: the licence number column of AESTIR Appendix F (the fixed "
            "symbol per code, NLR for C33; the codes that need a number or citation) and the "
            "codes whose licence value is required (C30, C67, C80, S05, S61, S73, S85, S94, T12)."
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
