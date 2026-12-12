"""India: realisation of export proceeds (FIRA / bank advice -> e-BRC) and incentive blocker rules
for RoDTEP, duty drawback and IGST refund (ADR 0045).

Nothing here files anything: e-BRC data is drafted for a person to check and submit through the
bank / DGFT; declaration problems become correction requests to the customs broker (CHA).
"""

from __future__ import annotations

import re
from decimal import Decimal

from app.packs.base import (
    RealisationFacts,
    RealisationScheme,
    RealisationStage,
    StageRecorder,
)
from app.packs.in_.ebrc import EBRC_FORMAT
from app.packs.in_.remittance import PERIODS, REMITTANCE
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


_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_AD_CODE = re.compile(r"^[A-Z0-9]{1,7}$")
_PORT_CODE = re.compile(r"^[A-Z0-9]{1,6}$")


def ebrc_draft(f: RealisationFacts) -> dict[str, str | None]:
    """Fields the exporter (or the bank) enters for the e-BRC.

    Meanings of the IRM keys follow the DGFT eBRC technical specification v1.3, §4.3 "Invoice IRM
    Mapping Message" (https://content.dgft.gov.in/Website/eBRC%20Technical%20Specs%20Bulk%20Generation.pdf,
    read 2026-12-11): `port_code` = portCode (port of the shipping bill, 6 characters),
    `irm_number` = irmNumber (50), `irm_date` = irmDt (the IRM's date as shared by the bank in
    DGFT; the spec writes ddMMyyyy, drafted here as ISO), `irm_ifsc_code` = irmIfscCode (11),
    `irm_ad_code` = irmAdCode (7), `irm_currency` = irmFCC (3), `irm_mapped_amount` =
    mappedIRMAmountFCC, `irm_purpose_code` = irmPurposeCode (5). A value that fails its shape is
    left out and its key listed in `fields_to_check` (order: IFSC, AD code, port code, purpose
    code); the port code is also listed when one IRM's lines name different ports. A purpose
    code that isn't eligible for the certificate is kept and listed. Missing values are simply None.
    TODO(verify): which IRM date irmDt means (issue date or remittance date: the spec only says
    "same as IRM shared by bank in DGFT"; the issue date is used first), and the list of fields
    against the current DGFT upload schema. Not drafted (no data): isGstAvail and the GST invoice
    number/date, billNo, isVostro, isThirdPartyExport and the deductions; buyer name and country
    are kept though §4.3 doesn't ask for them."""
    checks: dict[str, str | None] = {
        "port_code": _shaped(f.port_code, _PORT_CODE),
        "irm_ifsc_code": _shaped(f.remittance_bank_code, _IFSC),
        "irm_ad_code": _shaped(f.remittance_branch_code, _AD_CODE),
    }
    purpose = f.remittance_purpose_code
    irm_date = f.remittance_issue_date or f.remittance_date
    draft: dict[str, str | None] = {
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
        "port_code": checks["port_code"],
        "irm_number": f.remittance_reference,
        "irm_date": irm_date.isoformat() if irm_date else None,
        "irm_ifsc_code": checks["irm_ifsc_code"],
        "irm_ad_code": checks["irm_ad_code"],
        "irm_currency": f.remittance_currency,
        "irm_mapped_amount": (
            f"{f.remittance_mapped_amount:f}" if f.remittance_mapped_amount is not None else None
        ),
        "irm_purpose_code": purpose,
    }
    to_check = [
        key
        for key, value in (
            ("irm_ifsc_code", f.remittance_bank_code),
            ("irm_ad_code", f.remittance_branch_code),
            ("port_code", f.port_code),
        )
        if value is not None and checks[key] is None
    ]
    if f.port_code_conflict and "port_code" not in to_check:
        to_check.append("port_code")
    if purpose is not None and not REMITTANCE.certificate_eligible(purpose):
        to_check.append("irm_purpose_code")
    draft["fields_to_check"] = ",".join(to_check) or None
    return draft


def _shaped(value: str | None, pattern: re.Pattern[str]) -> str | None:
    return value if value is not None and pattern.match(value) else None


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


# --- #283 realisation requests
# Extension, write-off and reduction requests (ADR 0375), from the Foreign Exchange Management
# (Export and Import of Goods and Services) Regulations, 2026 (FEMA 23(R)/2026-RB, in force from
# 01-10-2026, as amended up to 02-11-2026), read on rbi.org.in on 2026-12-03:
# - Reg 5(1), last proviso: the Authorised Dealer may, on request by an exporter citing reasons
#   for the delay, allow extension of time. No maximum period is stated.
# - Reg 6: the Authorised Dealer may, on the exporter's request citing reasons for
#   under-realisation or non-realisation, allow reduction in realisation of export value. No
#   percentage is stated. Proviso: up to ₹10 lakh (or its foreign-currency equivalent) per
#   shipping bill or invoice, the reduction (including non-realisation) may be allowed on the
#   exporter's declaration.
# The Master Direction - Export of Goods and Services (and its write-off percentages) is
# superseded from 01-10-2026, so no write-off or reduction percentage is carried here.
import dataclasses as _dataclasses  # noqa: E402
from datetime import date as _date  # noqa: E402

from app.packs.base import (  # noqa: E402
    RealisationRequestKind,
    RealisationRequestRule,
    RequestLimit,
    RequestLimitMeasure,
)

FEMA_2026 = "https://rbi.org.in/SCRIPTS/BS_FemaNotifications.aspx?Id=13277"
REQUESTS_ACCESSED = _date(2026, 12, 3)
AD_BANK = "Authorised Dealer (AD) bank"
_REG_2026_START = _date(2026, 10, 1)

# TODO(verify): Reg 6 proviso threshold of ₹10 lakh per shipping bill or invoice (reduction or
# non-realisation on the exporter's declaration), and how the AD bank converts foreign currency.
DECLARATION_LIMIT = RequestLimit(
    key="declaration_threshold",
    label="Export value up to which your declaration is enough (above it the bank decides on "
    "your reasons), per shipping bill or invoice",
    measure=RequestLimitMeasure.EXPORT_VALUE,
    value=Decimal(1_000_000),
    currency="INR",
    sources=(FEMA_2026,),
    accessed_on=REQUESTS_ACCESSED,
    effective_from=_REG_2026_START,
    verify="₹10 lakh threshold of FEMA 23(R)/2026-RB Reg 6 and its foreign-currency conversion",
)

REQUEST_RULES = (
    # TODO(verify): extension of the realisation period by the AD bank, FEMA 23(R)/2026-RB
    # Reg 5(1) last proviso; no maximum period stated (none carried).
    RealisationRequestRule(
        kind=RealisationRequestKind.EXTENSION,
        authority=AD_BANK,
        sources=(FEMA_2026,),
        accessed_on=REQUESTS_ACCESSED,
        required_documents=("Request to the AD bank citing the reasons for the delay",),
        letter_template="in.realisation_extension",
        notes=(
            "FEMA 23(R)/2026-RB Reg 5(1): the AD bank may allow more time when it is satisfied "
            "with the reasons; the regulation states no maximum.",
        ),
        verify="AD bank extension under FEMA 23(R)/2026-RB Reg 5(1); no maximum period stated",
    ),
    # TODO(verify): write-off as non-realisation under FEMA 23(R)/2026-RB Reg 6 (the 2026
    # regulations have no separate write-off provision).
    RealisationRequestRule(
        kind=RealisationRequestKind.WRITE_OFF,
        authority=AD_BANK,
        sources=(FEMA_2026,),
        accessed_on=REQUESTS_ACCESSED,
        limits=(DECLARATION_LIMIT,),
        required_documents=(
            "Request to the AD bank citing the reasons for non-realisation",
            "Your declaration, where the export value is up to ₹10 lakh per shipping bill or "
            "invoice",
        ),
        letter_template="in.realisation_write_off",
        notes=(
            "FEMA 23(R)/2026-RB Reg 6 covers non-realisation; the write-off percentages of the "
            "superseded Master Direction no longer apply from 01-10-2026.",
        ),
        verify="write-off as non-realisation under FEMA 23(R)/2026-RB Reg 6",
    ),
    # TODO(verify): reduction in export value by the AD bank, FEMA 23(R)/2026-RB Reg 6; no
    # percentage stated (none carried).
    RealisationRequestRule(
        kind=RealisationRequestKind.REDUCTION,
        authority=AD_BANK,
        sources=(FEMA_2026,),
        accessed_on=REQUESTS_ACCESSED,
        limits=(DECLARATION_LIMIT,),
        required_documents=(
            "Request to the AD bank citing the reasons for under-realisation",
            "Your declaration, where the export value is up to ₹10 lakh per shipping bill or "
            "invoice",
        ),
        letter_template="in.realisation_reduction",
        notes=(
            "FEMA 23(R)/2026-RB Reg 6: the AD bank may allow a reduced realisation when it is "
            "satisfied with the reasons; the regulation states no percentage.",
        ),
        verify="reduction in export value under FEMA 23(R)/2026-RB Reg 6; no percentage stated",
    ),
)

REALISATION = _dataclasses.replace(REALISATION, requests=REQUEST_RULES)
# --- end #283


# --- #865 export proceeds countdown
# The RBI caution list, read on rbi.org.in on 2026-12-11:
# - FEMA 23(R)/2026-RB Reg 13 ("Unrealised exports"): proceeds unrealised for more than one
#   year from the due date of realisation (or the AD bank's extended period) restrict further
#   exports to full advance or an irrevocable LC. Its proviso keeps exporters already on the
#   Caution List on 30-09-2026 under the orders of Reg 16 of the 2015 Regulations; it states no
#   number of days after which an exporter is caution-listed.
# - A.P. (DIR Series) Circular No. 03 (RBI/2020-21/50) of 09-10-2020: the Reserve Bank
#   caution-lists an exporter on the AD bank's recommendation (adverse notice of an agency,
#   exporter not traceable, no genuine efforts to realise); no period is stated.
# So no threshold is carried: the countdown shows `overdue`, never `caution`, for India.
from app.packs.base import CautionRule  # noqa: E402

RBI_CAUTION_LISTING_2020 = "https://www.rbi.org.in/scripts/BS_CircularIndexDisplay.aspx?Id=11978"
CAUTION_ACCESSED = _date(2026, 12, 11)

# TODO(verify): RBI caution-list threshold for unrealised export proceeds; no official source
# states a number of days (FEMA 23(R)/2026-RB Reg 13, RBI circular of 09-10-2020).
CAUTION = CautionRule(
    label="RBI caution list",
    after_days_overdue=None,
    sources=(FEMA_2026, RBI_CAUTION_LISTING_2020),
    accessed_on=CAUTION_ACCESSED,
    verify="RBI caution-list threshold for unrealised export proceeds: no official number of "
    "days found; the AD bank recommends caution-listing case by case",
    notes=(
        "FEMA 23(R)/2026-RB Reg 13: proceeds unrealised more than one year past the due date "
        "restrict further exports to full advance or an irrevocable letter of credit.",
        "The Reserve Bank caution-lists an exporter on the AD bank's recommendation; no number "
        "of days is published.",
    ),
)

REALISATION = _dataclasses.replace(REALISATION, caution=CAUTION, declaration_bank_field="ad_code")
# --- end #865


# --- #885 caution alert
# FEMA 23(R)/2026-RB of 13.01.2026 (Foreign Exchange Management (Export and Import of Goods and
# Services) Regulations, 2026), Regulation 13 "Unrealised exports", read on rbi.org.in
# (FEMA_2026) on 2026-12-12: "If the export proceeds of an exporter remain unrealised for a
# period beyond one year from the due date of realisation or extended period, if any, allowed by
# an Authorised Dealer, the exporter shall undertake further exports only against receipt of
# full advance or an irrevocable Letter of Credit." The row's due date already includes an
# approved AD-bank extension, so "or extended period" is honoured. The caution-list threshold
# (`after_days_overdue`) stays None: no official number of days (#865).
# TODO(verify): IN-UNREALISED-RESTRICTION: whether "one year" counts from the due date as our
# records hold it (incl. AD-bank extensions), and whether the AD bank applies the restriction per
# exporter or per shipping bill (expert: banker). The rule's `accessed_on` stays #865's
# (2026-12-11, the same page); it was re-read for this datum on RESTRICTION_ACCESSED.
RESTRICTION_ACCESSED = _date(2026, 12, 12)

REALISATION = _dataclasses.replace(
    REALISATION,
    caution=_dataclasses.replace(
        CAUTION,  # REALISATION.caution, typed (#865 set it just above)
        restriction_after_months=12,
        restriction_label="Further exports only against full advance payment or an irrevocable "
        "letter of credit",
    ),
)
# --- end #885
