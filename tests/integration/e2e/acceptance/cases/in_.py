"""IN: an Indian exporter selling to Germany (the IN pack): IEC, GSTIN, AD code and LUT; a
shipping bill with LEO and EGM; IRMs mapped and the e-BRC from DGFT; RoDTEP and the IGST
refund claimed. All synthetic."""

from __future__ import annotations

import json
import uuid

from tests.access_support import AD_CODE, DE_EORI, DE_VAT, GSTIN, IEC, IN_ACCOUNT, IN_IFSC, IN_SWIFT
from tests.integration.e2e.acceptance.case import (
    Certificate,
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    Filing,
    Incentive,
    OpenBookStage,
    OpenBuyer,
    PackCase,
    Proceeds,
    ReceivedDocument,
    Registration,
    UploadFile,
)

LUT_ARN = "AD2704260012345"
BANK_CODE = "SYNB0001234"


def shipping_bill_number() -> str:
    return f"{uuid.uuid4().int % 10_000_000:07d}"


def dgft_ebrc_file(c: Certificate) -> UploadFile:
    """The e-BRC data file as DGFT publishes it (JSON)."""
    rows = [{
        "eBRCNumber": f"{BANK_CODE}A{uuid.uuid4().int % 10**8:08d}",
        "eBRCDate": c.on.strftime("%d%m%Y"), "eBRCStatus": "F", "billNo": c.invoice_ref,
        "sbCumInvoiceNumber": c.declaration_ref, "sbCumInvoiceDate": None,
        "realisedValueFCC": f"{c.amount:.2f}", "currencyCode": c.currency,
        "realizationDt": c.on.strftime("%d%m%Y"), "brcUtilStatus": "Available",
    }]  # fmt: skip
    return UploadFile("ebrc.json", json.dumps(rows).encode(), "application/octet-stream")


IN_CASE = PackCase(
    code="IN",
    country="IN",
    country_name="India",
    base_currency="INR",
    pack="IN",
    fiscal_year_start_month=4,
    timezone="Asia/Kolkata",
    legal_name="Synthetic Solvents Exports Private Limited",
    address={"line1": "Plot 12, GIDC Estate", "city": "Vapi", "postal_code": "396195",
             "country": "IN"},
    registrations=(
        Registration("IEC", IEC),
        Registration("GSTIN", GSTIN, scope="Maharashtra"),
        Registration("AD_CODE", AD_CODE, scope="INNSA1"),
        Registration("LUT", LUT_ARN, valid_to="2027-03-31"),
    ),
    foreign_registrations=(Registration("VAT", DE_VAT), Registration("EORI", DE_EORI)),
    bank_account={
        "label": "USD EEFC", "kind": "eefc", "currency": "USD", "country": "IN",
        "account_holder": "Synthetic Solvents Exports Pvt Ltd", "bank_name": "Synthetic Bank Ltd",
        "bank_address": "Fort, Mumbai", "account_number": IN_ACCOUNT, "swift_bic": IN_SWIFT,
        "routing_code": IN_IFSC, "routing_type": "IFSC", "ad_code": AD_CODE, "is_default": True,
    },
    port="INNSA",
    buyer_country="DE",
    buyer_country_name="Germany",
    buyer_tax_id="DE987654328",
    buyer_port="DEHAM",
    buyer_city="Hamburg",
    fx_rate="84.00",
    open_buyer=OpenBuyer("Aurora Textiles Synthetic IN", "DEHAM", "Germany"),
    costing=Costing(unit_cost="80", inland_origin="25000", export_clearance="8000",
                    origin_terminal="12000"),
    declaration_type="SHIPPING_BILL",
    declaration=Declaration(
        number=shipping_bill_number,
        customs_office="INNSA1",
        exchange_rate="84.10",
        tariff_code="29141100",
        copy_title="SHIPPING BILL",
        data={"sb_type": "drawback", "igst_status": "lut", "lut_arn": LUT_ARN},
        line_data={"scheme_code": "19", "rodtep": True, "drawback_serial_no": "291401"},
    ),
    # The invoice is issued export under LUT, proof of export within 3 months.
    ci_checks=CiChecks(tax_treatment="EXPORT_LUT", evidence_task=True),
    customs_events=(CustomsEvent("leo", "cleared"), CustomsEvent("egm", "completed")),
    supplier_documents=(
        ReceivedDocument("SDS", "SAFETY DATA SHEET"),
        ReceivedDocument("REACH_CONF", "REACH CONFORMITY DECLARATION"),
    ),
    advance_filings=(Filing("ENS", "Entry summary declaration: filed by the carrier in ICS2"),),
    realisation=True,
    proceeds=Proceeds(
        open_book=OpenBookStage("Bank advice", "bank_advice", reference_prefix="FIRA"),
        remittance={"purpose_code": "P0102", "bank_code": BANK_CODE, "branch_code": "1234567"},
        allocation={"port_code": "INNSA1"},
        certificate=dgft_ebrc_file,
        certified_stage="ebrc_issued",
    ),
    incentives=(
        Incentive("RODTEP", "8715.00", {"rodtep_claimed": True}, "SYN-SCRIP-1"),
        Incentive("IGST_REFUND", "188244.00", {"egm_filed": True}, "SYN-SCROLL-1"),
    ),
)  # fmt: skip
