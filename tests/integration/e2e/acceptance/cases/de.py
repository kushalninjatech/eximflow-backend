"""DE: a German exporter selling to the US (the EU pack): VAT and EORI; an export declaration
(MRN) released and exited; no realisation regime and no export incentive, so step 11 runs its
not-required form. All synthetic."""

from __future__ import annotations

import uuid

from tests.access_support import AD_CODE, DE_BIC, DE_EORI, DE_IBAN, DE_VAT, IEC
from tests.integration.e2e.acceptance.case import (
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    Filing,
    OpenBuyer,
    PackCase,
    ReceivedDocument,
    ReceivedReference,
    Registration,
)
from tests.integration.e2e.acceptance.marks import not_required


def mrn() -> str:
    """A movement reference number as the German customs system (ATLAS) issues it."""
    return f"26DE{uuid.uuid4().int % 10**12:012d}E8"


DE_CASE = PackCase(
    code="DE",
    country="DE",
    country_name="Germany",
    base_currency="EUR",
    pack="EU",
    fiscal_year_start_month=1,
    timezone="Europe/Berlin",
    legal_name="Synthetic Chemiehandel GmbH",
    address={"line1": "Am Sandtorkai 7", "city": "Hamburg", "postal_code": "20457",
             "country": "DE"},
    registrations=(Registration("VAT", DE_VAT), Registration("EORI", DE_EORI)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "DE",
        "account_holder": "Synthetic Chemiehandel GmbH", "bank_name": "Synthetic Bank AG",
        "bank_address": "Jungfernstieg 1, Hamburg", "iban": DE_IBAN, "swift_bic": DE_BIC,
        "is_default": True,
    },
    port="DEHAM",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USNYC",
    buyer_city="New York",
    fx_rate="0.92",
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic DE", "GBFXT", "United Kingdom"),
    costing=Costing(unit_cost="0.85", inland_origin="300", export_clearance="150",
                    origin_terminal="250"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        customs_office="DE004851",
        exchange_rate="0.92",
        tariff_code="29141100",
        copy_title="EXPORT ACCOMPANYING DOCUMENT",
    ),
    # The invoice is issued VAT-exempt export (art. 146 VAT Directive), exit evidence.
    ci_checks=CiChecks(tax_treatment="EXPORT_EXEMPT", evidence_task=True),
    customs_events=(CustomsEvent("release", "cleared"), CustomsEvent("exit", "completed")),
    supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
    advance_filings=(
        Filing("ISF", "Importer Security Filing: filed by the importer of record (10+2)"),
    ),
    # The buyer files the ISF and passes on the transaction number it returns (#132).
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFDE000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required("the EU pack has no realisation regime and no export incentive"),
    },
)  # fmt: skip
