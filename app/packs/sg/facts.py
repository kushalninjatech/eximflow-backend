"""Singapore: pack framework v2 facts (ADR 0230) for identity and records (#160). Every fact is
to verify until an expert reviews it (TICKET_STANDARD §10). Read on a primary page 2026-12-11:
MOM's public holidays page only. Everything else comes from the orchestrator's research
(docs/product/research/global/asean.md, Singapore rows 8 and 9); the IRAS, Customs and PDPC pages
tried on 2026-12-11 returned 404 or no legal text.

TODO(verify): no invoice numbering rule modelled for Singapore tax invoices
"""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    Weekday,
    to_verify,
)

CUSTOMS_EXPORT_PROCEDURES: Final = (
    "https://www.customs.gov.sg/doing-business/export-operations/export-procedures/"
    "export-procedures-overview/"
)
GST_ACT: Final = "https://sso.agc.gov.sg/Act/GSTA1993"
INCOME_TAX_ACT: Final = "https://sso.agc.gov.sg/Act/ITA1947"
PDPA: Final = "https://sso.agc.gov.sg/Act/PDPA2012"
PDPC_TRANSFER: Final = (
    "https://www.pdpc.gov.sg/-/media/files/pdpc/pdf-files/advisory-guidelines/"
    "the-transfer-limitation-obligation---ch-19-(270717).pdf"
)
MOM_HOLIDAYS: Final = "https://www.mom.gov.sg/employment-practices/public-holidays"

_TRADE_DOCS: Final = ("CI", "PL", "PAYMENT_ADVICE", "LC")

RETENTION: Final = (
    RetentionRule(
        code="CUSTOMS_DOCUMENTS",
        name="Customs trade documents",
        years=5,
        start=StartEvent.TRANSACTION_END,
        legal_basis="Singapore Customs: trade documents kept at least 5 years",
        document_types=("CUSTOMS_DEC", "CI", "PL"),
        provenance=to_verify(
            CUSTOMS_EXPORT_PROCEDURES,
            what=(
                "5 years is from the research (customs export procedures overview, not opened "
                "by this ticket). Confirm the Customs Act section and the event the 5 years "
                "run from; counted here from the end of the transaction, the later reading."
            ),
        ),
    ),
    RetentionRule(
        code="GST_RECORDS",
        name="GST records, with their invoices and vouchers",
        years=5,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis="Goods and Services Tax Act 1993 s.46 (citation unverified): 5 years",
        document_types=_TRADE_DOCS,
        provenance=to_verify(
            GST_ACT,
            what=(
                "Research gives 5 years and s.46 (citation unverified). Confirm that the 5 "
                "years run from the end of the accounting period the record relates to; "
                "counted here from the end of the financial year, which is later."
            ),
        ),
    ),
    RetentionRule(
        code="INCOME_TAX_RECORDS",
        name="Income tax records",
        years=6,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Income Tax Act 1947 s.67 (citation unverified): at least 5 years from the "
            "relevant Year of Assessment, the year after the basis period, so 6 years from "
            "the end of the financial year"
        ),
        document_types=_TRADE_DOCS,
        provenance=to_verify(
            INCOME_TAX_ACT,
            what=(
                "Research gives 5 years and s.67 (citation unverified); IRAS counts them from "
                "the relevant Year of Assessment, the year after the basis period, so 6 "
                "years from the end of the financial year are kept to avoid deleting early. "
                "Confirm the wording and whether 5 years from the YA is the exact rule."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="PDPA_TRANSFER_LIMITATION",
            summary=(
                "No data localisation. Personal data may leave Singapore only if the recipient "
                "is bound by legally enforceable obligations (contract, binding corporate "
                "rules) to a standard of protection comparable to the PDPA."
            ),
            legal_basis="Personal Data Protection Act 2012 s.26 and the PDP Regulations",
            tenant_duty="Put a contract and due diligence in place with overseas processors.",
            provenance=to_verify(
                PDPA,
                PDPC_TRANSFER,
                what=(
                    "From the research (2017 PDPC guideline, chapter 19), not opened by this "
                    "ticket: the PDPC page returned no legal text on 2026-12-11. Confirm s.26 "
                    "and the PDP Regulations as now in force."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="SG",
        notes=(
            "Public holidays 2026 and 2027 as published by MOM. A holiday on a Sunday is "
            "followed by a public holiday on the Monday (1 June, 10 August and 9 November 2026; "
            "8 February 2027).",
            "MOM lists Hari Raya Puasa 2026 on Saturday 21 March; Labour Day and Christmas Day "
            "2027 fall on Saturdays; MOM names no substitute day for those.",
        ),
        provenance=to_verify(
            MOM_HOLIDAYS,
            what=(
                "MOM's list was read on 2026-12-11 (2026: 1 Jan, 17-18 Feb, 21 Mar, 3 Apr, 1 "
                "May, 27 May, 31 May, 9 Aug, 8 Nov, 25 Dec; 2027: 1 Jan, 6-7 Feb, 10 Mar, 26 "
                "Mar, 1 May, 17 May, 20 May, 9 Aug, 28 Oct, 25 Dec; Monday substitutes 1 Jun, "
                "10 Aug, 9 Nov 2026 and 8 Feb 2027). Islamic dates can shift by a day: re-check "
                "against MOM's notices. Confirm Saturday is not a working day for Customs."
            ),
        ),
    ),
)
