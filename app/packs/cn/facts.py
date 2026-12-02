"""China: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/east-asia-oceania.md (China rows)."""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    Destination,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)

VAT_LAW: Final = "https://fgk.chinatax.gov.cn/zcfgk/c100009/c5237365/content.html"
REBATE_MEASURES: Final = "https://fgk.chinatax.gov.cn/zcfgk/c100012/c5247423/content.html"

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when=(
            "Exported goods, unless the State Council provides otherwise; cross-border services "
            "within the scope the State Council sets"
        ),
        legal_basis="VAT Law of the PRC (in force 1 Jan 2026) art. 10(4), (5)",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        provenance=verified(VAT_LAW),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="EXPORT_REBATE_DOCUMENTS",
        name="Export rebate filing-support documents (备案单证)",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Export VAT rebate Measures (STA Announcement 2026 No. 5) art. 45",
        provenance=to_verify(
            REBATE_MEASURES,
            what=(
                "The 10 years are verified; their start is not stated in the research, so the "
                "end of the calendar year is assumed."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="CROSS_BORDER_DATA",
            summary=(
                "Trade, transport and manufacturing data with no personal information or important "
                "data may leave China freely. Personal information of fewer than 100,000 people a "
                "year (non-sensitive, sent by a non-CIIO) is exempt; 100,000 to 1 million people, "
                "or fewer than 10,000 with sensitive data, needs a standard contract or "
                "certification; more needs a CAC security assessment (valid 3 years)."
            ),
            legal_basis="CAC Provisions on Promoting and Regulating Cross-Border Data Flows "
            "(22 Mar 2024)",
            provenance=verified(
                "https://www.cac.gov.cn/2024-03/22/c_1712776611775634.htm",
                "https://www.cac.gov.cn/2024-03/22/c_1712776612187994.htm",
            ),
        ),
    ),
)
