"""South Africa: exchange control on export proceeds as a realisation scheme (ADR 0331).

Read on 2026-12-04 in the SARB Currency and Exchanges Manual for Authorised Dealers (version of
2026-10-08, `MANUAL`), section B.18 "Control of exports - general" (page last amended by Circular
6/2021). B.18(B)(i): authorised dealers make exporters aware of their obligations under Exchange
Control Regulations 6, 10 and 11 to:

- (a) sell goods exported within a reasonable time, but no later than six months from the date of
  shipment;
- (b) receive the full foreign currency proceeds not later than six months from the date of
  shipment; an authorised dealer may authorise credit of up to 12 months to foreign importers when
  the credit is necessary in the trade or protects or captures an export market;
- (d) offer the full foreign currency proceeds for sale to an authorised dealer within 30 days
  after becoming entitled to them, or deal with them under the CFC account rules;
- (e) report in writing to an authorised dealer the non-receipt of the full proceeds within the
  prescribed period, and the failure to sell the goods within six months of shipment.

B.18(D): the Financial Surveillance Department monitors the receipt of export proceeds through an
electronic monitoring system; the transactions are reported by authorised dealers (with the
customs client numbers and unique consignment references). Section J and the Manual's
definitions name the system authorised dealers report on: the FinSurv Reporting System.

An exporter whose authorised dealer allowed the 12-month credit of B.18(B)(i)(b) records it as an
extension request (ADR 0375), checked against a limit of six months past the six-month deadline.

Nothing here reports or files anything: a person records what the authorised dealer did.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.constants import TradeDirection
from app.packs.base import (
    PackParameter,
    RealisationPeriod,
    RealisationRequestKind,
    RealisationRequestRule,
    RealisationScheme,
    RealisationStage,
    RequestLimit,
    RequestLimitMeasure,
    StageRecorder,
)

# SARB Currency and Exchanges Manual for Authorised Dealers, version 2026-10-08, read 2026-12-04.
MANUAL = (
    "https://www.resbank.co.za/content/dam/sarb/what-we-do/financial-surveillance/"
    "financial-surveillance-documents/2026/Currency%20and%20Exchanges%20Manual%20for%20"
    "Authorised%20Dealers.pdf"
)
MANUAL_ACCESSED = date(2026, 12, 4)
B18 = "Currency and Exchanges Manual for Authorised Dealers, section B.18"
AD_REFERENCE = "Authorised dealer reference"

# TODO(verify): six months from the date of shipment (B.18(B)(i)(b)); the Manual gives no start
# date, so the period has none, and EximFlow counts from the invoice date, never later.
PERIODS = (
    RealisationPeriod(
        months=6,
        basis=f"date of shipment ({B18}(B)(i)(b); Exchange Control Regulation 6)",
        sources=(MANUAL,),
        verify="Banker (ZA): confirm the six months from the date of shipment in B.18(B)(i)(b) "
        "of the current Manual, that EximFlow may count it from the invoice date (never later "
        "than shipment), and any credit of up to 12 months your authorised dealer allowed",
    ),
)

# TODO(verify): the 12-month credit an authorised dealer may authorise (B.18(B)(i)(b)), recorded
# as an extension of at most six months past the six-month deadline.
CREDIT_LIMIT = RequestLimit(
    key="credit_up_to_12_months",
    label="Months past the six-month deadline: credit of up to 12 months from the date of "
    "shipment, when your authorised dealer authorised it",
    measure=RequestLimitMeasure.EXTENSION_MONTHS,
    value=Decimal(6),
    sources=(MANUAL,),
    accessed_on=MANUAL_ACCESSED,
    verify="Banker (ZA): confirm the credit of up to 12 months in B.18(B)(i)(b) counts from the "
    "date of shipment, so at most six months past the six-month deadline",
)

REQUEST_RULES = (
    RealisationRequestRule(
        kind=RealisationRequestKind.EXTENSION,
        authority="Authorised dealer",
        sources=(MANUAL,),
        accessed_on=MANUAL_ACCESSED,
        limits=(CREDIT_LIMIT,),
        required_documents=(
            "Your authorised dealer's authority to grant the foreign importer credit of up to "
            "12 months",
        ),
        notes=(
            "B.18(B)(i)(b): an authorised dealer may authorise credit of up to 12 months to a "
            "foreign importer when it is satisfied the credit is necessary in the particular "
            "trade, or protects an existing export market or captures a new one.",
        ),
        verify="Banker (ZA): confirm the authorised dealer's authority for credit of up to 12 "
        "months under B.18(B)(i)(b) and that it moves the proceeds deadline",
    ),
)

REALISATION = RealisationScheme(
    name="Export proceeds (exchange control)",
    stages=(
        RealisationStage("proceeds_received", "Export proceeds received", StageRecorder.PAYMENT),
        RealisationStage(
            "proceeds_sold_or_cfc",
            "Proceeds sold to the authorised dealer or kept in a CFC account",
            StageRecorder.PERSON,
            reference_label=AD_REFERENCE,
        ),
    ),
    directions=(TradeDirection.EXPORT,),
    periods=PERIODS,
    notes=(
        "Receive the full foreign currency proceeds within six months of shipment; your "
        "authorised dealer may allow credit of up to 12 months (B.18(B)(i)(b)).",
        "Offer the proceeds for sale to your authorised dealer within 30 days of becoming "
        "entitled to them, or keep them under the CFC account rules (B.18(B)(i)(d)).",
        "Tell your authorised dealer in writing if the full proceeds have not arrived in time "
        "(B.18(B)(i)(e)).",
        "Your authorised dealer reports the transaction to the Financial Surveillance Department "
        "(B.18(D)), on the FinSurv Reporting System (section J); record its reference here. "
        "Nothing is reported for you.",
        "If your authorised dealer allowed credit of up to 12 months, record it as an extension "
        "request (B.18(B)(i)(b)).",
    ),
    requests=REQUEST_RULES,
)

# TODO(verify): the 12-month credit, the 30-day sale and the six-month sale of the goods of
# B.18(B)(i)(a), (b) and (d), shown as parameters.
PARAMETERS = (
    PackParameter(
        key="export_credit_max_months",
        label="Longest credit your authorised dealer may allow a foreign importer",
        value="12",
        unit="months",
        sources=(MANUAL,),
        applies_to=f"Goods exported for sale abroad ({B18}(B)(i)(b))",
        verify="Banker (ZA): confirm the authorised dealer may allow credit of up to 12 months "
        "under B.18(B)(i)(b)",
    ),
    PackParameter(
        key="export_proceeds_sale_days",
        label="Proceeds offered for sale to an authorised dealer (or kept under the CFC account "
        "rules) within",
        value="30",
        unit="days",
        sources=(MANUAL,),
        applies_to=f"Foreign currency export proceeds ({B18}(B)(i)(d))",
        verify="Banker (ZA): confirm the 30 days after becoming entitled to the proceeds in "
        "B.18(B)(i)(d)",
    ),
    PackParameter(
        key="export_goods_sale_months",
        label="Goods exported for sale abroad sold within",
        value="6",
        unit="months",
        sources=(MANUAL,),
        applies_to=f"Goods exported for sale abroad, from the date of shipment ({B18}(B)(i)(a))",
        verify="Banker (ZA): confirm the six months from the date of shipment in B.18(B)(i)(a)",
    ),
)
