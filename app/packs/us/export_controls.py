"""United States: the Export Administration Regulations (EAR) as the US pack's export-control
regime (#497, ADR 0284, ADR 0454), and the country sets the EEI rules of `customs.py` use for the
15 CFR 758.1(b) cases that need EEI whatever the value.

Declaring the EAR switches #116's checks on for every US seller: a product is classified under
the Commerce Control List (an ECCN) or as EAR99, and each order line is decided before the order
is confirmed. Controlled lines print the Destination Control Statement (the verified
`DESTINATION_CONTROL_STATEMENT` treatment of `facts.py`).

Read on 2026-12-05, CFR 2026 edition on govinfo.gov (amended through 91 FR 74970, 19 Nov 2026;
no later Federal Register rule changes the parts used here):
- 15 CFR 734.3(c): items subject to the EAR that are not on the CCL are EAR99.
- 15 CFR part 740, Supplement No. 1: Country Group E:1 (Iran, North Korea, Syria) and E:2 (Cuba).
- 15 CFR 758.1(b): EEI regardless of value; Note 1 to (b)(10): Hong Kong counts as China.
- 15 CFR 758.6(a)(2): which ECCNs the Destination Control Statement names on the invoice.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.facts import ExportControlRegime, to_verify

READ_ON: Final = "read 2026-12-05"
_GOVINFO: Final = "https://www.govinfo.gov/content/pkg"
EAR_734_3: Final = (
    f"{_GOVINFO}/CFR-2026-title15-vol2/xml/CFR-2026-title15-vol2-sec734-3.xml "
    f"(15 CFR 734.3(c), EAR99; CFR 2026 ed., {READ_ON})"
)
EAR_740_SUPP1: Final = (
    f"{_GOVINFO}/CFR-2026-title15-vol2/xml/CFR-2026-title15-vol2-part740.xml "
    f"(15 CFR part 740, Supplement No. 1, Country Groups; CFR 2026 ed., {READ_ON})"
)
EAR_758_1: Final = (
    f"{_GOVINFO}/CFR-2026-title15-vol3/xml/CFR-2026-title15-vol3-sec758-1.xml "
    f"(15 CFR 758.1(b), (c)(4) and (g)(3); CFR 2026 ed., {READ_ON})"
)
EAR_758_6: Final = (
    f"{_GOVINFO}/CFR-2026-title15-vol3/xml/CFR-2026-title15-vol3-sec758-6.xml "
    f"(15 CFR 758.6(a)(2), Destination Control Statement; CFR 2026 ed., {READ_ON})"
)
FR_UPDATES: Final = (
    "https://www.federalregister.gov/api/v1/documents.json?conditions[cfr][title]=15"
    "&conditions[cfr][part]=758&conditions[publication_date][gte]=2025-12-01 "
    f"(Federal Register rules since the 2026 CFR, latest 91 FR 74970 of 19 Nov 2026; {READ_ON})"
)

# An ECCN: a digit (category), a letter A-E (product group), three digits, then optional
# paragraphs (".a", ".z", ".y.1"). EAR99 is the regime's not-listed code, never a listed one, so
# this is NOT `customs.ECCN_PATTERN` (that one accepts EAR99 on an EEI line).
ECCN_LISTED_PATTERN: Final = re.compile(r"\d[A-E]\d{3}(\.[a-z0-9]+)*$")

# TODO(verify): the EAR as the US export-control regime: BIS, the Commerce Control List, EAR99
# for items not on it, the Destination Control Statement as its legend, and the licence
# exception and authorisation symbols a person may name as a general licence.
EAR: Final = ExportControlRegime(
    code="EAR",
    name="Export Administration Regulations",
    authority="BIS",
    list_name="Commerce Control List (Supplement No. 1 to part 774)",
    list_version="15 CFR 774 Supp. 1, CFR 2026 ed., amended through 91 FR 74970 (19 Nov 2026)",
    code_pattern=ECCN_LISTED_PATTERN,
    not_listed_code="EAR99",
    # The BIS licence exceptions and authorisations of AESTIR Appendix F (their AES symbols).
    general_licences=(
        "LVS",
        "GBS",
        "TSR",
        "TMP",
        "RPL",
        "GOV",
        "GFT",
        "TSU",
        "BAG",
        "AVS",
        "ENC",
        "AGR",
        "APP",
        "VEU",
        "CCD",
        "STA",
        "DY6",
        "SCP",
        "YFA",
        "ACE",
        "TGL",
        "NAC",
        "ACA",
        "MED",
        "IEC",
        "HBM",
        "RFF",
        "AIA",
        "ACM",
        "LPP",
        "UVEU",
        "NVEU",
        "SPP",
    ),
    legend_treatment="DESTINATION_CONTROL_STATEMENT",
    notes=(
        "15 CFR 758.6(a)(2): the Destination Control Statement names the ECCN on the commercial "
        "invoice only for 3A090 (as 3A090.a, .b or .c), 4A090, 9x515, '600 series' items and "
        "the .z paragraphs of 3A001, 4A003, 4A004, 4A005, 5A002, 5A004 and 5A992; the statement "
        "is not needed for EAR99 items or under License Exception BAG or GFT.",
        "15 CFR 758.1(b): EEI is filed whatever the value for a destination in Country Group "
        "E:1 or E:2, any CCL item to China (Hong Kong included), Russia or Venezuela, 9x515 and "
        "600-series items, the listed firearms and ammunition, and a party on the Unverified "
        "List.",
    ),
    provenance=to_verify(
        EAR_734_3,
        EAR_740_SUPP1,
        EAR_758_1,
        EAR_758_6,
        FR_UPDATES,
        what=(
            "Export compliance (US): the EAR regime (BIS, CCL, EAR99, the DCS legend), the "
            "licence exception symbols and the 758.1(b) / 758.6(a)(2) notes"
        ),
    ),
)

REGIMES: Final = (EAR,)

# 15 CFR part 740 Supp. No. 1: Country Group E:1 (terrorist-supporting countries: Iran, North
# Korea, Syria) and E:2 (unilateral embargo: Cuba).
# TODO(verify): Country Groups E:1 and E:2 are Iran, North Korea, Syria and Cuba.
E1_E2_COUNTRIES: Final = frozenset({"CU", "IR", "KP", "SY"})

# 15 CFR 758.1(b)(10) and its Note 1: any CCL item to China (Hong Kong counts as China), Russia or
# Venezuela needs EEI whatever the value.
# TODO(verify): 758.1(b)(10) covers China with Hong Kong, Russia and Venezuela.
CHINA_RUSSIA_VENEZUELA: Final = frozenset({"CN", "HK", "RU", "VE"})
