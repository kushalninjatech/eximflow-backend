"""South Korea: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/east-asia-oceania.md (South Korea rows). Statutes name ministries
that were reorganised, so the pack never names a ministry."""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    CustomsValueRule,
    Destination,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    ValueBasis,
    verified,
)

LAW: Final = "https://www.law.go.kr/LSW/lsLinkProc.do"
VAT_ART_21: Final = f"{LAW}?lsNm=부가가치세법&joNo=002100&mode=11"
VAT_DECREE_71: Final = f"{LAW}?lsNm=부가가치세법+시행령&joNo=007100000&mode=11"
CUSTOMS_ART_12: Final = (
    f"{LAW}?lsNm=관세법&joNo=001200000&mode=11",
    f"{LAW}?lsNm=관세법+시행령&joNo=000300&mode=11",
)
TAX_RECORDS: Final = f"{LAW}?lsNm=국세기본법&joNo=008503&mode=11"

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated (영세율)",
        applies_when=(
            "Goods exported directly, or intermediary trade where the contract and payment are "
            "made at a site in Korea"
        ),
        legal_basis="VAT Act art. 21(1)",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        notes=("No tax invoice is issued (VAT Enforcement Decree art. 71(1)(4)).",),
        provenance=verified(VAT_ART_21, VAT_DECREE_71),
    ),
    TaxTreatment(
        code="LOCAL_LC_SUPPLY",
        name="Supply under a local L/C or purchase confirmation, zero-rated",
        applies_when=(
            "Goods supplied in Korea under a local letter of credit (내국신용장) or a purchase "
            "confirmation (구매확인서), other than gold bullion"
        ),
        legal_basis="VAT Act art. 21(1); VAT Enforcement Decree art. 71(1)(4)",
        destinations=(Destination.DOMESTIC,),
        effect=TaxEffect.ZERO_RATED,
        notes=("Needs an (electronic) tax invoice at 0%.",),
        provenance=verified(VAT_ART_21, VAT_DECREE_71),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="TAX_RECORDS",
        name="Tax books and evidence",
        years=5,
        start=StartEvent.FILING_DEADLINE,
        legal_basis="Framework Act on National Taxes art. 85-3(2): 5 years from the statutory "
        "filing deadline",
        document_types=tuple(sorted(TRADE_RECORD_TYPES)),
        provenance=verified(TAX_RECORDS),
    ),
    RetentionRule(
        code="OFFSHORE_TAX_RECORDS",
        name="Tax books and evidence of offshore transactions (역외거래)",
        years=7,
        start=StartEvent.FILING_DEADLINE,
        legal_basis="Framework Act on National Taxes art. 85-3(2): 7 years from the statutory "
        "filing deadline for offshore transactions",
        provenance=verified(TAX_RECORDS),
    ),
    RetentionRule(
        code="IMPORT_CUSTOMS_DOCUMENTS",
        name="Import declaration documents",
        years=5,
        start=StartEvent.DECLARATION_ACCEPTANCE,
        direction=TradeDirection.IMPORT,
        legal_basis="Customs Act art. 12; Enforcement Decree art. 3(1): 5 years from acceptance",
        document_types=("CUSTOMS_DEC",),
        provenance=verified(*CUSTOMS_ART_12),
    ),
    RetentionRule(
        code="EXPORT_CUSTOMS_DOCUMENTS",
        name="Export and re-export declaration documents",
        years=3,
        start=StartEvent.DECLARATION_ACCEPTANCE,
        direction=TradeDirection.EXPORT,
        legal_basis="Customs Act art. 12; Enforcement Decree art. 3(1): 3 years from acceptance",
        document_types=("CUSTOMS_DEC",),
        provenance=verified(*CUSTOMS_ART_12),
    ),
)

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CIF,
        description="Transaction value plus freight and insurance to the port of import",
        legal_basis="Customs Act art. 30(1)(6)",
        notes=("Import VAT is 10% (VAT Act art. 30).",),
        provenance=verified(
            f"{LAW}?lsNm=관세법&joNo=003000&mode=11",
            f"{LAW}?lsNm=부가가치세법&joNo=003000&mode=11",
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="PIPA_TRANSFERS",
            summary=(
                "Personal information may be transferred abroad only with separate consent, under "
                "a law or treaty, where needed for a contract with the person (entrustment or "
                "storage disclosed in the privacy policy), to a recipient holding a PIPC-designated "
                "certification, or to a country the PIPC finds adequate."
            ),
            legal_basis="Personal Information Protection Act art. 28-8(1)",
            provenance=verified(f"{LAW}?lsNm=개인정보+보호법&joNo=002808&mode=11"),
        ),
    ),
)
