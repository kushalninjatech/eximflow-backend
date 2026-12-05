"""Mexico: pack framework v2 facts (ADR 0230, ticket #143). Every fact is to verify until a
customs broker (agente aduanal), tax adviser or lawyer in Mexico signs it off (TICKET_STANDARD §10).

The federal legal portals (diputados.gob.mx, sat.gob.mx, dof.gob.mx) did not answer from here on
2026-12-04, so each statute was read that day on the Internet Archive's copy of its official URL
(the snapshot date is given with each source); every fact cites the official URL, the snapshot and
the date it was read.

MX customs (pedimento schemas, levies) and MX tax (IVA, CFDI) add their own constants to this file.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    CUSTOMS_VALUE,
    RECORDS,
    CustomsValueRule,
    Destination,
    DocumentLanguageRule,
    EInvoiceScheme,
    EvidenceRule,
    HolidaySource,
    ImportLevy,
    PackCalendar,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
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

# --- #151 MX tax: export IVA at 0% and the CFDI whose folio fiscal the export invoice records
# (consumer: invoice-tax, epic #7; EximFlow records the folio fiscal, it never stamps or cancels a
# CFDI). sat.gob.mx and diputados.gob.mx timed out on 2026-12-04, so the texts were read that day
# on the Internet Archive's copies of the official URLs:
# - Ley del IVA art. 29 fr. I (last reform DOF 12-11-2021): companies resident in Mexico apply 0%
#   to goods exported definitively under the Ley Aduanera;
# - CFF arts. 29, 29 Bis and 29-A (last reform DOF 09-04-2026): the CFDI, stamped by SAT or an
#   authorised certification provider (PAC), who validates it, assigns its folio and adds SAT's
#   seal; exports of goods not sold, or given free, need a CFDI too;
# - RMF 2026 rule 2.7.1.19 (DOF 28-12-2025): the CFDI of a definitive export with pedimento clave
#   A1 carries the complement SAT publishes (Comercio Exterior), with the tax id of the buyer's
#   country of residence and, where needed, the consignee's;
# - RGCE 2026 rule 3.1.38 (DOF 27-12-2025): an A1 export that is a sale (CFF art. 14) sends the
#   CFDI and states its folios fiscales on the pedimento;
# - Timbre Fiscal Digital 1.1 XSD: the folio fiscal is the 36-character UUID (RFC 4122), pattern
#   [a-f0-9A-F]{8}-[a-f0-9A-F]{4}-[a-f0-9A-F]{4}-[a-f0-9A-F]{4}-[a-f0-9A-F]{12};
# - CFDI 4.0 and Comercio Exterior 2.0 XSDs: the current versions.
_RMF_2026: Final = (
    "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rmf/rmf/"
    "RMF_2026-DOF-28122025.pdf"
)
_RMF_2026_COPY: Final = (
    "https://web.archive.org/web/20261107050623/https://www.sat.gob.mx/minisitio/"
    "NormatividadRMFyRGCE/documentos2026/rmf/rmf/RMF_2026-DOF-28122025.pdf"
)
_RGCE_2026: Final = (
    "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/rgce/"
    "ReglasGeneralesComercioExteriorpara2026.pdf"
)
_RGCE_2026_COPY: Final = (
    "https://web.archive.org/web/20260325022337/https://www.sat.gob.mx/minisitio/"
    "NormatividadRMFyRGCE/documentos2026/rgce/rgce/ReglasGeneralesComercioExteriorpara2026.pdf"
)
_TFD_XSD: Final = (
    "https://www.sat.gob.mx/sitio_internet/cfd/TimbreFiscalDigital/TimbreFiscalDigitalv11.xsd"
)
_TFD_XSD_COPY: Final = (
    "https://web.archive.org/web/20261031191630/https://www.sat.gob.mx/sitio_internet/cfd/"
    "TimbreFiscalDigital/TimbreFiscalDigitalv11.xsd"
)
_CFDI40_XSD: Final = "https://www.sat.gob.mx/sitio_internet/cfd/4/cfdv40.xsd"
_CFDI40_XSD_COPY: Final = (
    "https://web.archive.org/web/20261031202629/http://www.sat.gob.mx/sitio_internet/cfd/4/"
    "cfdv40.xsd"
)
_CCE20_XSD: Final = (
    "https://www.sat.gob.mx/sitio_internet/cfd/ComercioExterior20/ComercioExterior20.xsd"
)
_CCE20_XSD_COPY: Final = (
    "https://web.archive.org/web/20240909053805/http://www.sat.gob.mx/sitio_internet/cfd/"
    "ComercioExterior20/ComercioExterior20.xsd"
)
# The folio fiscal (Timbre Fiscal Digital 1.1, attribute UUID). `^...$` keeps the string usable by
# other regex engines (the API serves it); in Python `$` also matches before a trailing newline, so
# check a value with `fullmatch`.
_CFDI_UUID: Final = r"^[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}$"
_CFDI_COMERCIO_EXTERIOR: Final = "cfdi_comercio_exterior"

E_INVOICE: Final = (
    EInvoiceScheme(
        code="CFDI",
        name="CFDI 4.0 (with Complemento de Comercio Exterior for exports)",
        issued_through="Authorised certification provider (PAC) stamping for SAT",
        destinations=(Destination.ABROAD, Destination.DOMESTIC),
        reference_label="Folio fiscal (UUID)",
        reference_pattern=re.compile(_CFDI_UUID),
        notes=(
            "Before it is issued, SAT or an authorised certification provider (PAC) validates "
            "the CFDI, assigns its folio fiscal and adds SAT's digital seal (CFF arts. 29 fr. IV "
            "and 29 Bis).",
            "The folio fiscal is the 36-character UUID of the Timbre Fiscal Digital.",
            "Exports of goods that are not sold, or are given free, also need a CFDI covering "
            "the operation (CFF art. 29).",
            "A definitive export with pedimento clave A1 carries the Complemento de Comercio "
            "Exterior (version 2.0) with the tax id of the buyer's country of residence and, "
            "where needed, the consignee's (RMF 2026 rule 2.7.1.19).",
        ),
        provenance=to_verify(
            *sources(
                CFF,
                CFF_COPY,
                _RMF_2026,
                _RMF_2026_COPY,
                _TFD_XSD,
                _TFD_XSD_COPY,
                _CFDI40_XSD,
                _CFDI40_XSD_COPY,
                _CCE20_XSD,
                _CCE20_XSD_COPY,
            ),
            what=(
                "Tax adviser, Mexico: confirm that every sale, domestic or export, is invoiced "
                "with a CFDI 4.0 stamped by SAT or a PAC (CFF arts. 29, 29 Bis), that its folio "
                "fiscal is the Timbre Fiscal Digital's 36-character UUID, and that RMF 2026 rule "
                "2.7.1.19 (the Comercio Exterior 2.0 complement on A1 exports) is unchanged by "
                "the 2026 amendments to the RMF."
            ),
        ),
    ),
)

# --- #518 MX proof of export: consequence and no-deadline sources. diputados.gob.mx timed out; read
# 2026-12-05 on the Internet Archive's copies: Ley del IVA arts. 29 fr. I and 30 last paragraph
# (last reform DOF 12-11-2021); Reglamento de la Ley del IVA art. 57 and ch. VI (last reform DOF
# 25-09-2014); Ley Aduanera arts. 36, 36-A fr. II a) and 103 third paragraph (last reform DOF
# 19-11-2025; the copies of 2026-10-30, named in the ticket, and of 2026-11-15, already cited
# above, have the same text). The provenance carries the pack's read marker (READ_ON) only: the MX
# pack tests take every other source to be a URL, so the 2026-12-05 read date is recorded here and
# in the register entry MX-EXPORT-EVIDENCE.
_RLIVA: Final = "https://www.diputados.gob.mx/LeyesBiblio/regley/Reg_LIVA_250914.pdf"
_RLIVA_COPY: Final = (
    "https://web.archive.org/web/20261126163404/https://www.diputados.gob.mx/LeyesBiblio/regley/"
    "Reg_LIVA_250914.pdf"
)
_LADUA_COPY_EVIDENCE: Final = (
    "https://web.archive.org/web/20261030081859/http://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LAdua.pdf"
)
_EVIDENCE_SOURCES: Final = (
    LIVA,
    LIVA_COPY,
    _RLIVA,
    _RLIVA_COPY,
    LADUA,
    LADUA_COPY,
    _LADUA_COPY_EVIDENCE,
)
# --- end #518

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATE",
        name="Export of goods (IVA 0%)",
        applies_when=(
            "A company resident in Mexico sells goods exported definitively under the Ley Aduanera"
        ),
        legal_basis="Ley del IVA art. 29 fr. I",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        direction=TradeDirection.EXPORT,
        e_invoice="CFDI",
        invoice_fields=(_CFDI_COMERCIO_EXTERIOR,),
        notes=(
            "The export CFDI carries the Complemento de Comercio Exterior when the export is "
            "definitive with pedimento clave A1 (RMF 2026 rule 2.7.1.19).",
            "When the A1 export is a sale, the CFDI is sent with the pedimento and its folio "
            "fiscal is stated on it (RGCE 2026 rule 3.1.38).",
        ),
        # The pedimento proves the definitive export LIVA art. 29 fr. I zero-rates, and carries the
        # CFDI's folio fiscal (RGCE 2026 rule 3.1.38). #518: no deadline for it in LIVA arts. 29-31
        # or RLIVA ch. VI (arts. 57-70); the consequence cites LIVA art. 30, RLIVA art. 57 and
        # Ley Aduanera art. 103 (read 2026-12-05, see _EVIDENCE_SOURCES).
        # TODO(verify): the RMF 2026 was not searched for a deadline to obtain the export proof.
        evidence=EvidenceRule(
            documents=("CUSTOMS_DEC",),
            deadline=None,
            consequence=(
                "The 0% rate applies only once the export is definitive; the IVA refund for "
                "exported goods is due only when the export is completed (LIVA art. 30; RLIVA "
                "art. 57); goods that return must repay the export's tax benefits before release "
                "(Ley Aduanera art. 103)."
            ),
            provenance=to_verify(
                *sources(_RGCE_2026, _RGCE_2026_COPY, *_EVIDENCE_SOURCES),
                what=(
                    "Tax adviser, Mexico: the export pedimento, stating the CFDI's folio fiscal "
                    "(RGCE 2026 rule 3.1.38), is taken as the proof of the definitive export LIVA "
                    "art. 29 fr. I taxes at 0%; no deadline to obtain it was found in LIVA arts. "
                    "29-31 or RLIVA ch. VI. Confirm that the RMF sets none, and confirm the "
                    "consequence wording (LIVA art. 30, RLIVA art. 57, Ley Aduanera art. 103). "
                    "The pedimento clave A1 comes from Anexo 22 RGCE, which was not read."
                ),
            ),
        ),
        provenance=to_verify(
            *sources(LIVA, LIVA_COPY, _RMF_2026, _RMF_2026_COPY, _RGCE_2026, _RGCE_2026_COPY),
            what=(
                "Tax adviser, Mexico: confirm that goods exported definitively by a company "
                "resident in Mexico are taxed at 0% IVA (LIVA art. 29 fr. I), that the export "
                "CFDI needs the Comercio Exterior complement (RMF 2026 rule 2.7.1.19) with its "
                "folio fiscal stated on the A1 pedimento (RGCE 2026 rule 3.1.38), and that no "
                "legend is required on the invoice."
            ),
        ),
    ),
)
# --- end #151
