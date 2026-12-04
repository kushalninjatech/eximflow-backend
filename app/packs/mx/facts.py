"""Mexico: pack framework v2 facts (ADR 0230, ticket #143). Every fact is to verify until a
customs broker (agente aduanal), tax adviser or lawyer in Mexico signs it off (TICKET_STANDARD §10).

The federal legal portals (diputados.gob.mx, sat.gob.mx, dof.gob.mx) did not answer from here on
2026-12-04, so each statute was read that day on the Internet Archive's copy of its official URL
(the snapshot date is given with each source); every fact cites the official URL, the snapshot and
the date it was read.

MX customs (pedimento schemas, levies) and MX tax (IVA, CFDI) add their own constants to this file.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    CUSTOMS_VALUE,
    RECORDS,
    CustomsValueRule,
    DocumentLanguageRule,
    HolidaySource,
    ImportLevy,
    PackCalendar,
    RetentionRule,
    StartEvent,
    ValueBasis,
    Weekday,
    to_verify,
)

READ_ON: Final = "read 2026-12-04"
# Código Fiscal de la Federación, last reform DOF 09-04-2026: art. 11 (fiscal year), art. 12
# (days that don't count in deadlines), art. 17-D (e.firma), art. 30 (keeping the accounting).
CFF: Final = "https://www.diputados.gob.mx/LeyesBiblio/pdf/CFF.pdf"
CFF_COPY: Final = "https://web.archive.org/web/20261126163359/https://www.diputados.gob.mx/LeyesBiblio/pdf/CFF.pdf"
# Ley Aduanera, last reform DOF 19-11-2025: art. 59 fr. V (the electronic file of each pedimento).
LADUA: Final = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LAdua.pdf"
LADUA_COPY: Final = (
    "https://web.archive.org/web/20261115123043/https://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LAdua.pdf"
)
# Código de Comercio, last reform DOF 14-11-2025: art. 37 (records in Spanish), art. 38 (vouchers
# kept ten years).
CCOM: Final = "https://www.diputados.gob.mx/LeyesBiblio/pdf/CCom.pdf"
CCOM_COPY: Final = (
    "https://web.archive.org/web/20261126184744/https://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "CCom.pdf"
)
# Ley del Impuesto sobre la Renta, last reform DOF 13-11-2026: art. 9 (the annual return is filed
# within three months of the end of the fiscal year).
LISR: Final = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LISR.pdf"
LISR_COPY: Final = (
    "https://web.archive.org/web/20261203074115/https://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LISR.pdf"
)
PYTHON_HOLIDAYS: Final = "https://pypi.org/project/holidays/"
TRADE_RECORDS: Final = tuple(sorted(TRADE_RECORD_TYPES))
# The electronic file of a pedimento (Ley Aduanera art. 59 fr. V): the pedimento, CFDIs, commercial
# invoices, payment transfers or letters of credit, transport and insurance costs. pack.py's record
# retention keeps these types as well as the trade records.
CUSTOMS_FILE: Final = ("CUSTOMS_DEC", "CI", "PAYMENT_ADVICE", "LC", "FREIGHT_INV", "INS")


def sources(*urls: str) -> tuple[str, ...]:
    """The URLs a fact was read on, then the date they were read."""
    return (*urls, READ_ON)


RETENTION: Final = (
    RetentionRule(
        code="TAX_RECORDS",
        name="Accounting and the documents behind it (tax)",
        years=5,
        start=StartEvent.FILING_DEADLINE,
        legal_basis=(
            "CFF art. 30: five years from the date the returns they relate to were filed or were "
            "due"
        ),
        document_types=TRADE_RECORDS,
        notes=(
            "Counted from the related return, not from the document: a company's annual return "
            "is due within three months of the end of the fiscal year (LISR art. 9), so a record "
            "of 2026 is kept until 31 March 2032 at least.",
            "Records of acts whose tax effects last several years are kept five years from the "
            "return of the last year with effects; records under appeal or in court, five years "
            "from the final ruling.",
            "Incorporation deeds, capital changes, mergers and the returns themselves are kept "
            "for as long as the company exists.",
        ),
        provenance=to_verify(
            *sources(CFF, CFF_COPY, LISR, LISR_COPY),
            what=(
                "Tax adviser, Mexico: confirm that CFF art. 30's five years run from the filing "
                "or due date of the related return (for a company, the annual return due within "
                "three months of the year end, LISR art. 9), and which trade documents it covers."
            ),
        ),
    ),
    RetentionRule(
        code="CUSTOMS_RECORDS",
        name="Electronic file of each pedimento",
        years=5,
        start=StartEvent.FILING_DEADLINE,
        legal_basis=(
            "Ley Aduanera art. 59 fr. V: the electronic file of each pedimento is kept as part of "
            "the accounting for the periods of CFF art. 30"
        ),
        document_types=CUSTOMS_FILE,
        notes=(
            "The file holds the pedimento as transmitted with its annexes and acknowledgements, "
            "and the documents behind the operation: CFDIs, commercial invoices, payment "
            "transfers or letters of credit, transport and insurance costs, contracts.",
        ),
        provenance=to_verify(
            *sources(LADUA, LADUA_COPY, CFF, CFF_COPY),
            what=(
                "Customs broker (agente aduanal), Mexico: confirm that the pedimento's electronic "
                "file follows CFF art. 30's five years from the related return, and the document "
                "types it holds."
            ),
        ),
    ),
    RetentionRule(
        code="COMMERCIAL_RECORDS",
        name="Original vouchers of the company's operations (commercial law)",
        years=10,
        start=StartEvent.ISSUE,
        legal_basis=(
            "Código de Comercio art. 38: a merchant keeps the original vouchers of its operations, "
            "on paper or electronically, for at least ten years"
        ),
        document_types=TRADE_RECORDS,
        notes=(
            "Electronic copies must follow the official standard (NOM) on digitising and keeping "
            "data messages.",
        ),
        provenance=to_verify(
            *sources(CCOM, CCOM_COPY),
            what=(
                "Lawyer, Mexico: confirm from when art. 38's ten years are counted (the operation "
                "or voucher date is assumed) and that it covers invoices, customs, transport and "
                "payment documents."
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="MX",
        notes=(
            "CFF art. 12: deadlines in days skip Saturdays, Sundays and 1 January, the first "
            "Monday of February, the third Monday of March, 1 and 5 May, 16 September, the third "
            "Monday of November, 25 December and the day power passes to a new President.",
            "5 May isn't in the holiday calendar used, so a tax deadline counted in days may end "
            "one day later than shown around it.",
            "CFF art. 12 still names 1 December for the change of President; the holiday "
            "calendar used has 1 October from 2024 (next in 2030).",
            "Days the federal tax authorities are on general holiday don't count either, except "
            "for filing returns and paying taxes.",
        ),
        provenance=to_verify(
            *sources(CFF, CFF_COPY, PYTHON_HOLIDAYS),
            what=(
                "Tax adviser, Mexico: confirm the Saturday-Sunday weekend and the CFF art. 12 "
                "holidays for tax and customs deadlines, whether 5 May and the date of the change "
                "of President (1 December in art. 12, 1 October in the holiday calendar) move "
                "deadlines, and the SAT general holiday periods each year."
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document=RECORDS,
        languages=("es",),
        rule=(
            "Accounting records are kept in Spanish, even by a foreign merchant; otherwise a fine "
            "applies and the authorities may order a sworn translation at the company's cost "
            "(Código de Comercio art. 37)."
        ),
        provenance=to_verify(
            *sources(CCOM, CCOM_COPY),
            what=(
                "Accountant or tax adviser, Mexico: confirm art. 37 (records in Spanish) covers "
                "the records EximFlow keeps, and whether records kept in another language "
                "alongside a Spanish version are accepted."
            ),
        ),
    ),
)

# --- #148 MX customs: customs value and import levies (consumer: import-core, ADR 0236). Read
# 2026-12-04 on the Internet Archive's copies of the official URLs (diputados.gob.mx timed out):
# Ley Aduanera arts. 56 fr. I, 64, 65 fr. I d) and 80; Ley Federal de Derechos art. 49 (last
# reform DOF 13-11-2026); Ley del IVA arts. 1 and 27 (last reform DOF 12-11-2021).
LFD: Final = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LFD.pdf"
LFD_COPY: Final = (
    "https://web.archive.org/web/20261203044907/https://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LFD.pdf"
)
LIVA: Final = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LIVA.pdf"
LIVA_COPY: Final = (
    "https://web.archive.org/web/20261126163402/https://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LIVA.pdf"
)

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CIF,
        description=(
            "Valor en aduana: the transaction value (price paid) plus commissions, packing, and "
            "the transport, insurance and related costs (handling, loading, unloading) until the "
            "goods arrive at the place of importation, where not already in the price"
        ),
        legal_basis="Ley Aduanera art. 64 and art. 65 fr. I (inciso d: to art. 56 fr. I)",
        levies=(
            ImportLevy(
                code="IGI",
                name="Impuesto General de Importación",
                base=(CUSTOMS_VALUE,),
                provenance=to_verify(
                    *sources(LADUA, LADUA_COPY),
                    what=(
                        "Customs broker (agente aduanal), Mexico: the IGI is the tariff line's "
                        "rate (TIGIE) on the customs value (Ley Aduanera arts. 64 and 80)."
                    ),
                ),
            ),
            ImportLevy(
                code="DTA",
                name="Derecho de trámite aduanero",
                base=(CUSTOMS_VALUE,),
                rate=Decimal("0.8"),
                provenance=to_verify(
                    *sources(LFD, LFD_COPY),
                    what=(
                        "Customs broker (agente aduanal), Mexico: the DTA is 8 per thousand of the "
                        "value for the IGI on definitive imports (LFD art. 49 fr. I), with the "
                        "fixed amounts of fr. II-VII for IMMEX, temporary, exempt and other "
                        "operations, and its place in the IVA base."
                    ),
                ),
            ),
            ImportLevy(
                code="IVA",
                name="Impuesto al valor agregado",
                base=(CUSTOMS_VALUE, "IGI", "DTA"),
                rate=Decimal("16"),
                provenance=to_verify(
                    *sources(LIVA, LIVA_COPY),
                    what=(
                        "Tax adviser, Mexico: import IVA is 16% (LIVA art. 1) on the value for "
                        "the IGI plus the IGI and the other contributions paid on the import, the "
                        "DTA among them (LIVA art. 27)."
                    ),
                ),
            ),
        ),
        notes=(
            "DTA: 8 per thousand applies to definitive imports and to goods exempt from the IGI; "
            "IMMEX temporary imports, temporary imports to be returned in the same state, exempt "
            "operations, transits and rectifications pay a fixed amount per operation instead "
            "(LFD art. 49 fr. II-VII).",
            "IVA's base also takes any other contribution paid on the import (cuotas "
            "compensatorias, IEPS, ISAN), not only the IGI and the DTA (LIVA art. 27).",
        ),
        provenance=to_verify(
            *sources(LADUA, LADUA_COPY, LFD, LFD_COPY, LIVA, LIVA_COPY),
            what=(
                "Customs broker (agente aduanal), Mexico: the customs value is the transaction "
                "value with freight, insurance and related costs to the place of importation "
                "(Ley Aduanera arts. 64, 65 fr. I d), 56 fr. I), and the levies are charged in "
                "the order IGI, DTA, IVA."
            ),
        ),
    ),
)
# --- end #148
