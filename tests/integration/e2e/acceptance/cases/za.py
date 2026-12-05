"""ZA: a South African exporter selling to Germany (the ZA pack): VAT number and customs client
number; an export declaration (MRN) with the tariff check digit, released and exited; the
invoice zero-rated with proof of export; export proceeds under exchange control (SARB B.18). All
synthetic.

Test data: orchestrator s6 research (#278, 2026-12-05). The tariff line 2914.11.00 CD 1
(acetone) is SARS Schedule No. 1 Part 1 (consolidation dated 2026-11-13). TODO(verify): SARS
publishes no check-digit algorithm, so the CD is copied from the schedule, not computed; the pack
checks the 9-digit code on shape only.
"""

from __future__ import annotations

import uuid

from app.core import clock
from tests.access_support import AD_CODE, IEC
from tests.integration.e2e.acceptance.case import (
    Certificate,
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    Filing,
    OpenBuyer,
    PackCase,
    PackFacts,
    Proceeds,
    ReceivedDocument,
    Registration,
    UploadFile,
)

VAT = "4000000002"  # 400000000 + Luhn digit 2
CUSTOMS_CLIENT = "90000001"  # 8 digits, not the general code 70707070
# Schedule 1 subheading 2914.11.00 (acetone) and its CD column, "1": N 9 on the declaration.
TARIFF_HEADING = "291411001"
OFFICE = "DBN"  # Durban, the SARS district office where the goods are released


def mrn() -> str:
    """A movement reference number: office of entry, date (CCYYMMDD), a 7-digit number."""
    return f"{OFFICE}{clock.now():%Y%m%d}{uuid.uuid4().int % 10**7:07d}"


def no_certificate(c: Certificate) -> UploadFile:
    """South African exchange control has no realisation certificate: the authorised dealer
    reports to FinSurv (B.18(D)) and a person records its reference on the realisation."""
    raise NotImplementedError("the ZA pack has no realisation certificate to import")


ZA_CASE = PackCase(
    code="ZA",
    country="ZA",
    country_name="South Africa",
    base_currency="ZAR",
    pack="ZA",
    fiscal_year_start_month=3,
    timezone="Africa/Johannesburg",
    legal_name="Synthetic Chemicals Exports (Pty) Ltd",
    address={"line1": "12 Synthetic Quay, Maydon Wharf", "city": "Durban",
             "postal_code": "4001", "country": "ZA"},
    registrations=(Registration("VAT", VAT), Registration("CUSTOMS_CLIENT", CUSTOMS_CLIENT)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD CFC account", "currency": "USD", "country": "ZA",
        "account_holder": "Synthetic Chemicals Exports (Pty) Ltd",
        "bank_name": "Synthetic Bank Ltd", "bank_address": "Smith Street, Durban",
        "account_number": "1000000001", "routing_code": "999999", "routing_type": "BRANCH",
        "swift_bic": "SYNBZAJ2XXX", "is_default": True,
    },
    port="ZADUR",
    buyer_country="DE",
    buyer_country_name="Germany",
    buyer_tax_id="DE987654328",
    buyer_port="DEHAM",
    buyer_city="Hamburg",
    fx_rate="18.30",
    open_buyer=OpenBuyer("Aurora Textiles Synthetic ZA", "DEHAM", "Germany"),
    costing=Costing(unit_cost="17.40", inland_origin="5500", export_clearance="2000",
                    origin_terminal="3000"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        customs_office=OFFICE,
        exchange_rate="18.30",
        tariff_code=TARIFF_HEADING,
        copy_title="GOODS DECLARATION",
        data={"customs_client_number": CUSTOMS_CLIENT, "customs_procedure_code": "H 60-00",
              "port_of_exit": OFFICE},
        # USD 20,000 FOB at 18.30, whole rand.
        line_data={"tariff_heading": TARIFF_HEADING, "statistical_unit": "KG",
                   "customs_value": "366000"},
    ),
    # The invoice is zero-rated as a direct export (VAT Act s.11(1)(a)), proof within 90 days.
    ci_checks=CiChecks(tax_treatment="EXPORT_ZERO_RATED", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_ZERO_RATED", treatment_evidence=True),
    customs_events=(CustomsEvent("released", "cleared"), CustomsEvent("exited", "completed")),
    supplier_documents=(
        ReceivedDocument("SDS", "SAFETY DATA SHEET"),
        ReceivedDocument("REACH_CONF", "REACH CONFORMITY DECLARATION"),
    ),
    advance_filings=(Filing("ENS", "Entry summary declaration: filed by the carrier in ICS2"),),
    # The ZA pack tracks export proceeds (SARB B.18, ADR 0331): received, then sold to the
    # authorised dealer or kept in a CFC account. It has no remittance messages and no
    # certificate file.
    realisation=True,
    proceeds=Proceeds(
        remittance={},
        allocation={},
        certificate=no_certificate,
        certified_stage="proceeds_sold_or_cfc",
    ),
    incentives=(),
)  # fmt: skip
