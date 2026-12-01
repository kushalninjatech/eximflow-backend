"""China: export VAT rebate (出口退税), for the refund tracker (ADR 0126).

Checked 2026-12-02 on chinatax.gov.cn (fgk.chinatax.gov.cn, the State Taxation Administration's
regulation library) and szs.mof.gov.cn (Ministry of Finance, tax policy department):

- Since 1 Jan 2026 (the VAT Law), the policy is MOF/SAT Announcement 2026 No. 11 (repeals Cai Shui
  [2012] 39) and the procedure SAT Announcement 2026 No. 5 (repeals SAT Announcement 2012 No. 24
  and most of SAT Announcement 2022 No. 9). Exports up to 31 Dec 2025 keep the earlier rules.
- Deadline (2026 No. 11 art. 9(1)4(1)): declare "在货物报关出口之日次月起至次年4月30日前的各增值税
  纳税申报期内"; proceeds not received by 30 April of the next year: the rebate is paid back. A late
  claim with foreign-exchange receipts is possible up to 36 months after export; after that the
  export is treated as a domestic sale.
- Methods (2026 No. 11 art. 2): producers use exempt-credit-refund (免抵退), trading companies
  exempt-refund (免退) on their purchase VAT invoices (2026 No. 5 arts. 16, 18).
- Registration (2026 No. 5 art. 4): before the first claim; changes within 30 days (art. 7).
- Filing documents (备案单证, 2026 No. 5 arts. 45-46): kept within 15 days of declaring, on paper
  or digitally, for 10 years.

Rates per tariff code are in `app/packs/cn/tariff.py`. Nothing is declared for the tenant.
"""

from __future__ import annotations

from datetime import date

from app.packs.base import (
    ClaimStep,
    ClaimType,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveProgram,
    PackParameter,
    ProgrammeKind,
)
from app.packs.incentives import declaration_required

POLICY_2026_11 = "https://fgk.chinatax.gov.cn/zcfgk/c102416/c5247437/content.html"
MEASURES_2026_5 = "https://fgk.chinatax.gov.cn/zcfgk/c100012/c5247423/content.html"
SAT_2022_9 = "https://fgk.chinatax.gov.cn/zcfgk/c100012/c5196771/content.html"
RATE_LIBRARY_2026A = "https://fgk.chinatax.gov.cn/zcfgk/c102424/c5248035/content.html"

VAT_LAW_START = date(2026, 1, 1)

WINDOWS = (
    ClaimWindow(
        anchor=DeadlineAnchor.EXPORT_DATE,
        next_year_by=(4, 30),
        basis="a VAT filing period from the month after export to 30 April of the next year "
        "(MOF/SAT Announcement 2026 No. 11, art. 9)",
        sources=(POLICY_2026_11,),
        effective_from=VAT_LAW_START,
    ),
    ClaimWindow(
        anchor=DeadlineAnchor.EXPORT_DATE,
        next_year_by=(4, 30),
        basis="by 30 April of the year after export (SAT Announcement 2012 No. 24, art. 9, for "
        "exports up to 31 Dec 2025)",
        sources=(POLICY_2026_11, MEASURES_2026_5),
        effective_to=date(2025, 12, 31),
        verified=False,
        verify="the 30 April deadline for exports up to 31 Dec 2025 under the repealed SAT "
        "Announcement 2012 No. 24 (seen only through the 2026 transition clause)",
    ),
)

VAT_REBATE = IncentiveProgram(
    "VAT_REBATE",
    "Export VAT rebate (出口退税)",
    rules=(declaration_required("export declaration (出口货物报关单)"),),
    kind=ProgrammeKind.REFUND,
    sources=(POLICY_2026_11, MEASURES_2026_5, SAT_2022_9, RATE_LIBRARY_2026A),
    windows=WINDOWS,
    claim_types=(
        ClaimType(
            "EXEMPT_CREDIT_REFUND",
            "Exempt, credit and refund (免抵退), for producers",
            "MOF/SAT Announcement 2026 No. 11 art. 2; SAT Announcement 2026 No. 5 art. 16",
            records=("Producer's exempt-credit-refund declaration detail form",),
            notes=("Declare after the month's VAT return (2026 No. 5 art. 15).",),
        ),
        ClaimType(
            "EXEMPT_REFUND",
            "Exempt and refund (免退), for trading companies",
            "MOF/SAT Announcement 2026 No. 11 art. 2; SAT Announcement 2026 No. 5 art. 18",
            records=(
                "Purchase VAT special invoices (增值税专用发票) or customs import VAT payment "
                "certificates for the goods",
            ),
        ),
    ),
    steps=(
        ClaimStep(
            "Register for export rebates (出口退(免)税备案)",
            "you",
            "Once, before the first claim; report changes within 30 days.",
        ),
        ClaimStep(
            "Export declaration", "your customs broker", "The 报关单 data reaches the tax office."
        ),
        ClaimStep(
            "Declare the rebate",
            "you",
            "In a VAT filing period from the month after export to 30 April of the next year.",
        ),
        ClaimStep(
            "Receive the export proceeds",
            "you",
            "Not received by 30 April of the next year: the rebate is paid back.",
        ),
        ClaimStep("Review and refund", "tax office"),
        ClaimStep(
            "Keep the filing documents (备案单证)",
            "you",
            "Within 15 days of declaring; for 10 years, on paper or digitally.",
        ),
    ),
    records=(
        "Export declaration (出口货物报关单)",
        "Purchase and sale contracts (购销合同)",
        "Transport documents: bill of lading, air or rail waybill (提单/运单)",
        "The agreement and invoice of the customs broker who declared for you",
        "Keep the filing documents for 10 years (SAT Announcement 2026 No. 5 art. 46)",
    ),
    notes=(
        "The rebate rate is the VAT rate unless the Ministry of Finance and the tax "
        "administration set another; rates are published in the rebate-rate library.",
        "A late claim with foreign-exchange receipts is possible up to 36 months after export; "
        "after that the export is taxed as a domestic sale (exports from 1 Jan 2026).",
    ),
)

PARAMETERS = (
    PackParameter(
        key="vat_rebate_late_claim_limit",
        label="Latest export VAT rebate claim, with foreign-exchange receipts",
        value="36",
        unit="months after export",
        sources=(POLICY_2026_11,),
        effective_from=VAT_LAW_START,
        applies_to="exports from 1 Jan 2026",
    ),
    PackParameter(
        key="vat_rebate_record_retention",
        label="Rebate filing documents (备案单证) kept",
        value="10",
        unit="years",
        sources=(MEASURES_2026_5,),
        effective_from=VAT_LAW_START,
        applies_to="export VAT rebate claims",
    ),
)
