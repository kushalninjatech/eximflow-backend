"""Mexico: IMMEX as a duty relief with a ledger (ADR 0126), not an incentive.

Checked 2026-12-02 against the Decreto IMMEX (DOF 1 Nov 2006, amended to 28 Aug 2025 per the DOF
notice of 23 Jun 2026), the Ley Aduanera (last reform DOF 19 Nov 2025, in force 1 Jan 2026), Anexo
24 of the RGCE 2026 and the Ley del IVA:

- Decreto IMMEX arts. 1-2: goods imported temporarily for an industrial process or service
  (elaboración, transformación o reparación) and then exported.
- Ley Aduanera art. 108: temporary imports stay up to 18 months (raw materials, parts,
  consumables, packaging, labels), 2 years (containers and trailer boxes), or the programme's
  validity (machinery and equipment). Since 1 Jan 2026, when a programme is cancelled the goods
  are imported definitively or returned within 60 calendar days.
- Decreto IMMEX art. 25: an annual report of total sales and exports to the Secretaría de
  Economía by the last working day of May; missed, temporary imports are suspended, and still
  missing at the end of August the programme is cancelled from 1 September.
- Ley Aduanera art. 59(I) and Decreto IMMEX art. 24(IX): automated inventory control, with the
  minimum content of Anexo 24 of the RGCE.
- Ley del IVA art. 28-A: a VAT credit of 100 % on temporary imports with SAT certification.

TODO(verify): the Mexican texts were read from archived copies (Wayback) of the official DOF,
diputados.gob.mx and sat.gob.mx URLs, which didn't answer automated requests; re-check them live.
TODO(verify): Decreto IMMEX art. 4 (2006 text) cuts the stay to 12 months for goods in its
Annexes II and III; confirm the current annexes before relying on 18 months for those goods.
TODO(verify): the text of RGCE rule 4.3.1 that requires the Anexo 24 inventory control.
"""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    ClaimStep,
    ClaimType,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveProgram,
    PackParameter,
    ProgrammeKind,
    ReliefTerms,
)
from app.packs.incentives import declaration_required, fact_required

DECRETO_IMMEX = "https://www.dof.gob.mx/nota_detalle_popup.php?codigo=4936351"
DECRETO_2026_NOTICE = "https://sidof.segob.gob.mx/notas/docFuente/5792091"
DECRETO_2010 = "https://dof.gob.mx/nota_detalle_popup.php?codigo=5172388"
LEY_ADUANERA = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LAdua.pdf"
ANEXO_24 = (
    "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anexos/"
    "Anexo24delasRGCEpara2026.pdf"
)
LEY_IVA = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LIVA.pdf"

AUTHORISATION = "authorisation_ref"
_ART_108 = "Ley Aduanera art. 108"

IMMEX = IncentiveProgram(
    "IMMEX",
    "IMMEX (manufacturing, maquila and export services)",
    TradeDirection.IMPORT,
    rules=(
        declaration_required("temporary import pedimento"),
        fact_required(AUTHORISATION, "authorisation_missing", "Add the IMMEX programme number."),
    ),
    declaration_fields=(AUTHORISATION,),
    kind=ProgrammeKind.RELIEF,
    sources=(DECRETO_IMMEX, DECRETO_2026_NOTICE, LEY_ADUANERA, ANEXO_24),
    claim_types=(
        ClaimType(
            "INPUTS",
            "Raw materials, parts, consumables, packaging and labels",
            f"{_ART_108} fraction I",
            windows=(
                ClaimWindow(
                    anchor=DeadlineAnchor.IMPORT_DATE,
                    months=18,
                    basis=f"up to 18 months from the temporary import ({_ART_108}-I)",
                    sources=(LEY_ADUANERA,),
                ),
            ),
            notes=("Goods in the decree's Annexes II and III may have 12 months (art. 4).",),
        ),
        ClaimType(
            "CONTAINERS",
            "Containers and trailer boxes",
            f"{_ART_108} fraction II",
            windows=(
                ClaimWindow(
                    anchor=DeadlineAnchor.IMPORT_DATE,
                    months=24,
                    basis=f"up to 2 years from the temporary import ({_ART_108}-II)",
                    sources=(LEY_ADUANERA,),
                ),
            ),
        ),
        ClaimType(
            "MACHINERY",
            "Machinery, equipment and tools",
            f"{_ART_108} fraction III",
            notes=("They may stay while the programme is valid; enter the deadline yourself.",),
        ),
    ),
    relief=ReliefTerms(
        authorisation_label="IMMEX programme number",
        debit="Goods imported temporarily under the programme (temporary import pedimento)",
        discharge="Return or export of the goods, or the products made from them, within the "
        "stay the Ley Aduanera allows (art. 108)",
        closing="Annual report of total sales and exports to the Secretaría de Economía by the "
        "last working day of May (Decreto IMMEX art. 25)",
        sources=(DECRETO_IMMEX, DECRETO_2026_NOTICE, LEY_ADUANERA),
        authorisation_fact=AUTHORISATION,
    ),
    steps=(
        ClaimStep("Hold an IMMEX programme", "you", "Authorised by the Secretaría de Economía."),
        ClaimStep(
            "Import temporarily",
            "your customs broker",
            "Temporary import pedimento under the programme; duties are not paid.",
        ),
        ClaimStep(
            "Keep the automated inventory control",
            "you",
            "With the content of Anexo 24 (Ley Aduanera art. 59(I)).",
        ),
        ClaimStep(
            "Return or export in time",
            "your customs broker",
            "Within 18 months for inputs, 2 years for containers (Ley Aduanera art. 108).",
        ),
        ClaimStep(
            "Annual report",
            "you",
            "Total sales and exports to the Secretaría de Economía by the last working day of May.",
        ),
    ),
    records=(
        "Automated inventory control with the Anexo 24 content (Ley Aduanera art. 59(I))",
        "Temporary import and export (return) pedimentos",
        "Annual report to the Secretaría de Economía (Decreto IMMEX art. 25)",
    ),
    notes=(
        "A relief, not a refund: duties are deferred while the goods are processed and exported.",
        "If the programme is cancelled, import the goods definitively or return them within 60 "
        "calendar days (Ley Aduanera art. 108, from 1 Jan 2026).",
    ),
)

IVA_IEPS_CERT = IncentiveProgram(
    "IVA_IEPS_CERT",
    "Certificación IVA/IEPS",
    TradeDirection.IMPORT,
    kind=ProgrammeKind.RELIEF,
    sources=(LEY_IVA,),
    notes=(
        "With SAT certification, a VAT credit equal to 100% of the VAT on temporary imports "
        "(Ley del IVA art. 28-A).",
    ),
)

PARAMETERS = (
    PackParameter(
        key="immex_stay_months",
        label="Temporary imports of inputs under IMMEX may stay",
        value="18",
        unit="months",
        sources=(LEY_ADUANERA,),
        applies_to="IMMEX inputs (Ley Aduanera art. 108-I)",
    ),
    PackParameter(
        key="immex_annual_report",
        label="IMMEX annual report to the Secretaría de Economía due",
        value="last working day of May",
        sources=(DECRETO_IMMEX, DECRETO_2026_NOTICE),
        applies_to="IMMEX programme holders (Decreto IMMEX art. 25)",
    ),
)
