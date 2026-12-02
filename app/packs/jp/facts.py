"""Japan: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/east-asia-oceania.md (Japan rows)."""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.facts import (
    AdvanceFiling,
    CustomsValueRule,
    DeadlineEvent,
    Destination,
    EvidenceRule,
    FilingDeadline,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    TransportMode,
    ValueBasis,
    to_verify,
    verified,
)

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
EXPORT_EXEMPTION: Final = "https://www.nta.go.jp/taxes/shiraberu/taxanswer/shohi/6551.htm"
CUSTOMS_RECORDS: Final = (
    "https://www.customs.go.jp/tetsuzuki/c-answer/extsukan/5012_jr.htm",
    "https://www.customs.go.jp/shiryo/chobo.htm",
)
_FROM_PERMIT = "counted from the day after the permit date"

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_EXEMPT",
        name="Export, exempt from consumption tax",
        applies_when="Goods exported from Japan",
        legal_basis="Consumption Tax Act art. 7",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=EvidenceRule(
            documents=("CUSTOMS_DEC",),
            provenance=verified(EXPORT_EXEMPTION),
        ),
        notes=(
            "The evidence is the export permit, kept 7 years at the place of tax payment. Postal "
            "exports of JPY 200,000 or less (FOB) need no export permit; the postal receipt is "
            "kept instead.",
        ),
        provenance=verified(EXPORT_EXEMPTION),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="EXPORT_TAX_EVIDENCE",
        name="Consumption-tax export evidence",
        years=7,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        direction=EXPORT,
        legal_basis="Consumption Tax Act: export evidence kept 7 years at the place of tax payment",
        document_types=("CUSTOMS_DEC",),
        provenance=to_verify(
            EXPORT_EXEMPTION,
            what=(
                "The 7 years are verified; their start is not stated in the research, so the end "
                "of the calendar year is assumed."
            ),
        ),
    ),
    RetentionRule(
        code="IMPORT_BOOKS",
        name="Importers' books",
        years=7,
        start=StartEvent.CUSTOMS_CLEARANCE,
        direction=IMPORT,
        legal_basis=f"Customs Act arts. 94, 94-5; Order art. 83: 7 years, {_FROM_PERMIT}",
        provenance=verified(*CUSTOMS_RECORDS),
    ),
    RetentionRule(
        code="IMPORT_DOCUMENTS",
        name="Importers' customs documents",
        years=5,
        start=StartEvent.CUSTOMS_CLEARANCE,
        direction=IMPORT,
        legal_basis=f"Customs Act arts. 94, 94-5; Order art. 83: 5 years, {_FROM_PERMIT}",
        document_types=("CUSTOMS_DEC",),
        provenance=verified(*CUSTOMS_RECORDS),
    ),
    RetentionRule(
        code="EXPORT_RECORDS",
        name="Exporters' books and customs documents, electronic records included",
        years=5,
        start=StartEvent.CUSTOMS_CLEARANCE,
        direction=EXPORT,
        legal_basis=f"Customs Act arts. 94, 94-5; Order art. 83: 5 years, {_FROM_PERMIT}",
        document_types=("CUSTOMS_DEC",),
        provenance=verified(*CUSTOMS_RECORDS),
    ),
)

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CIF,
        description="Commercial goods: the price plus freight and insurance to the port of import",
        legal_basis="Japan Customs valuation of imported goods (CIF basis)",
        provenance=verified("https://www.customs.go.jp/tsukan/kanizeiritsu.htm"),
    ),
)

ADVANCE_FILINGS: Final = (
    AdvanceFiling(
        code="AFR",
        name="Advance Filing Rules (maritime container cargo)",
        direction=IMPORT,
        system="NACCS",
        applies_to="Maritime container cargo",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                variant="container",
                condition="Maritime container cargo",
                event=DeadlineEvent.DEPARTURE,
                hours_before=24,
                rule="24 hours before departure from the port of loading",
            ),
        ),
        provenance=verified("https://www.customs.go.jp/news/news/advance5_j/index.htm"),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="APPI_TRANSFERS",
            summary=(
                "Providing personal data to a third party abroad, entrustment included, needs the "
                "person's prior consent, unless the country has an equivalent system (the EU and "
                "UK are designated) or the recipient keeps a system meeting the PPC Rules' "
                "standards."
            ),
            legal_basis="Act on the Protection of Personal Information art. 28",
            tenant_duty="When relying on consent, give the prescribed information first.",
            provenance=verified(
                "https://www.ppc.go.jp/all_faq_index/faq1-q12-1",
                "https://www.ppc.go.jp/personalinfo/legal/guidelines_offshore",
            ),
        ),
    ),
)
