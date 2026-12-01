"""India: realisation of export proceeds (FIRA / bank advice -> e-BRC) and incentive blocker rules
for RoDTEP, duty drawback and IGST refund (ADR 0045).

Nothing here files anything: e-BRC data is drafted for a person to check and submit through the
bank / DGFT; declaration problems become correction requests to the customs broker (CHA).
"""

from __future__ import annotations

from decimal import Decimal

from app.packs.base import (
    RealisationFacts,
    RealisationScheme,
    RealisationStage,
    StageRecorder,
)
from app.packs.in_.ebrc import EBRC_FORMAT
from app.packs.in_.remittance import PERIODS
from app.packs.incentives import (
    declaration_required,
    declared_value_matches,
    flag_pending,
    flag_required,
)

SHIPPING_BILL = "shipping bill"
# Rounding differences of up to one rupee/dollar are ignored (schema_v0 check rule tolerance_abs 1).
VALUE_TOLERANCE = Decimal(1)

SB_REQUIRED = declaration_required(SHIPPING_BILL)
SB_VALUE = declared_value_matches(
    value_key="invoice_value",
    currency_key="invoice_currency",
    document=SHIPPING_BILL,
    tolerance=VALUE_TOLERANCE,
)
RODTEP_DECLARED = flag_required(
    "rodtep_claimed",
    "rodtep_declaration_missing",
    "The shipping bill doesn't carry the RoDTEP declaration, so the credit won't be generated.",
    "Add the RoDTEP claim (RoDTEP declaration) to the shipping bill items.",
)
DRAWBACK_DECLARED = flag_required(
    "drawback_claimed",
    "drawback_declaration_missing",
    "The shipping bill wasn't filed under the drawback scheme.",
    "File the shipping bill under the duty drawback scheme with the drawback serial numbers.",
)
EGM_FILED = flag_pending(
    "egm_filed",
    "egm_pending",
    "The export general manifest (EGM) isn't filed yet; IGST refunds wait for it.",
)

RODTEP_RULES = (SB_REQUIRED, RODTEP_DECLARED, SB_VALUE)
DRAWBACK_RULES = (SB_REQUIRED, DRAWBACK_DECLARED, SB_VALUE)
IGST_REFUND_RULES = (SB_REQUIRED, SB_VALUE, EGM_FILED)
DECLARATION_ONLY = (SB_REQUIRED,)

DECLARATION_FIELDS = ("invoice_value", "invoice_currency")


def ebrc_draft(f: RealisationFacts) -> dict[str, str | None]:
    """Fields the exporter (or the bank) enters for the e-BRC.
    TODO(verify): field list against the current DGFT e-BRC upload schema."""
    return {
        "shipping_bill_number": f.declaration_ref,
        "shipping_bill_date": f.declaration_date.isoformat() if f.declaration_date else None,
        "invoice_number": f.invoice_ref,
        "invoice_date": f.invoice_date.isoformat(),
        "invoice_currency": f.invoice_currency,
        "invoice_value": f"{f.invoice_amount:f}",
        "realised_currency": f.invoice_currency,
        "realised_value": f"{f.realised_amount:f}",
        "realisation_date": f.realised_on.isoformat(),
        "bank_reference": f.payment_reference,
        "fira_number": f.bank_advice_ref,
        "buyer_name": f.buyer_name,
        "buyer_country": f.buyer_country,
    }


REALISATION = RealisationScheme(
    name="Export realisation (FIRA, e-BRC)",
    stages=(
        RealisationStage("payment_received", "Payment received", StageRecorder.PAYMENT),
        RealisationStage(
            "bank_advice",
            "IRM / FIRA / bank advice received",
            reference_label="IRM, FIRA or advice number",
            drafts_filing=True,
        ),
        RealisationStage("ebrc_filed", "e-BRC filed", reference_label="Filing reference"),
        RealisationStage("ebrc_issued", "e-BRC issued", reference_label="e-BRC number"),
    ),
    filing_name="e-BRC",
    filing_draft=ebrc_draft,
    # FEMA: export proceeds realised within nine months of export; the effective-dated periods
    # below (RBI notifications, ADR 0105) win whenever one applies.
    deadline_months=9,
    periods=PERIODS,
    certificate=EBRC_FORMAT,
    notes=("e-BRC data is drafted for you to check; it is never filed automatically.",),
)
