"""US: a US exporter selling to Germany (the US pack): the EIN, also its importer number; the
EEI filed in AES above the $2,500 Schedule B threshold, so it carries an ITN, accepted then
exported; the line ships without a licence (C33, ECCN EAR99 in the EEI line data); no federal
VAT, so the invoice carries no tax treatment; drawback offered by the pack but nothing claimed;
no export-proceeds regime, so step 11 runs its not-required form. Base currency USD (fx 1.00).
All synthetic.

The US pack declares the EAR (#497), so #116's checks run for this exporter: step 04 classifies
the acetone as EAR99 (not on the Commerce Control List) and decides its order line, no licence
required, with the catch-all answers all "no", before the order is confirmed. An EAR99 item
needs no Destination Control Statement (15 CFR 758.6), so none is printed."""

from __future__ import annotations

import uuid

from app.core import clock
from tests.access_support import AD_CODE, IEC
from tests.integration.e2e.acceptance.case import (
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    ExportControlCase,
    Filing,
    OpenBuyer,
    PackCase,
    ReceivedDocument,
    Registration,
)
from tests.integration.e2e.acceptance.marks import not_required

# Synthetic: campus prefix 99 (valid per the IRS list in the pack), serial 9000001; EINs carry
# no check digit. The importer number is the EIN with the 2-character suffix 00 (19 CFR 24.5).
EIN = "999000001"
IMPORTER_NUMBER = "99900000100"
# Synthetic ABA routing number: Fed district 09, check digit by the 3-7-1 rule (weighted sum
# mod 10 = 0). TODO(verify): not checked against the FedACH directory.
ABA = "099999999"
ACCOUNT = "100000000001"
BIC = "SYNBUS32XXX"
# Schedule B 2914.11.0000, acetone (Census Schedule B 2026, chapter 29; AES concordance).
SCHEDULE_B = "2914110000"
# The port of export in Schedule D terms (DDPP): Houston, Texas, district 53 (Houston-Galveston),
# port 01. Source: U.S. Census Bureau, Schedule D, "Customs District and Port Codes",
# https://www.census.gov/foreign-trade/schedules/d/distcode.html ("HOUSTON, TX | 5301 | Port";
# read 2026-12-05; the page shows no edition date).
HOUSTON = "5301"
# Read once at import, as the test module reads its TODAY (the declaration_date), so the ITN's
# acceptance date matches the declaration date even if the run crosses UTC midnight.
TODAY = clock.now().date()


def itn() -> str:
    """An Internal Transaction Number as AES returns it: X, the acceptance date (YYYYMMDD) and
    6 digits."""
    return f"X{TODAY:%Y%m%d}{uuid.uuid4().int % 10**6:06d}"


US_CASE = PackCase(
    code="US",
    country="US",
    country_name="United States",
    base_currency="USD",
    pack="US",
    fiscal_year_start_month=1,
    timezone="America/Chicago",
    legal_name="Synthetic Chemical Exports LLC",
    address={"line1": "1200 Synthetic Channel Drive", "city": "Houston", "postal_code": "77029",
             "country": "US"},
    registrations=(Registration("EIN", EIN), Registration("IMPORTER_NUMBER", IMPORTER_NUMBER)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD operating account", "currency": "USD", "country": "US",
        "account_holder": "Synthetic Chemical Exports LLC", "bank_name": "Synthetic Bank NA",
        "bank_address": "Main Street 1, Houston", "account_number": ACCOUNT, "swift_bic": BIC,
        "routing_code": ABA, "routing_type": "ABA", "is_default": True,
    },
    port="USHOU",
    buyer_country="DE",
    buyer_country_name="Germany",
    buyer_tax_id="DE987654328",
    buyer_port="DEHAM",
    buyer_city="Hamburg",
    fx_rate="1.00",
    open_buyer=OpenBuyer("Aurora Textiles Synthetic US", "DEHAM", "Germany"),
    costing=Costing(unit_cost="0.90", inland_origin="400", export_clearance="200",
                    origin_terminal="300"),
    declaration_type="EEI",
    # USD 20,000 on one Schedule B number: over the $2,500 low-value exemption (15 CFR
    # 30.37(a)), so the EEI is filed and AES returns an ITN. No licence (C33); the EEI line's
    # EAR99 matches the product's EAR classification recorded in step 04.
    declaration=Declaration(
        number=itn,
        customs_office=HOUSTON,
        tariff_code=SCHEDULE_B,
        copy_title="ELECTRONIC EXPORT INFORMATION",
        data={"usppi_ein": EIN, "destination_country": "DE"},
        line_data={"schedule_b": SCHEDULE_B, "value_usd": "20000.00", "origin": "D",
                   "licence_code": "C33", "eccn": "EAR99"},
    ),
    # No federal VAT or sales tax on exports: the pack states no tax treatment for the invoice,
    # and its one export treatment (the Destination Control Statement) is export control, not
    # tax. Step 10c checks only the tax treatment: the invoice tax selection keeps only TAX-kind
    # treatments, and the product is EAR99, so no DCS is printed (15 CFR 758.6).
    ci_checks=CiChecks(tax_treatment=None, evidence_task=False),
    customs_events=(CustomsEvent("accepted", "cleared"), CustomsEvent("exported", "completed")),
    supplier_documents=(
        ReceivedDocument("SDS", "SAFETY DATA SHEET"),
        ReceivedDocument("REACH_CONF", "REACH CONFORMITY DECLARATION"),
    ),
    advance_filings=(Filing("ENS", "Entry summary declaration: filed by the carrier in ICS2"),),
    realisation=False,
    incentives=(),
    # --- #497 the EAR: the product is EAR99, catch-all answered "no"
    export_control=ExportControlCase(
        "EAR", True, None,
        {"military_end_use": False, "wmd_concern": False, "sanctioned_end_user": False},
    ),
    # --- end #497
    step_marks={
        "step_11": not_required(
            "the US pack has no export-proceeds regime, and drawback is offered but not claimed"
        ),
    },
)  # fmt: skip
