"""NL: a Dutch exporter selling to the US (the EU pack narrowed to the Netherlands): btw-id and
EORI; an export declaration (MRN) released and exited from Rotterdam; no realisation regime and
no export incentive, so step 11 runs its not-required form. All synthetic (#656).

What the pack says about the invoice's e-invoice reference (#211): the Netherlands has no
national e-invoicing scheme in the pack, only the union-wide rows. The case never assumes a link:
whichever scheme the narrowed pack's Dutch `EXPORT_EXEMPT` names (none today), a reference is
asked for at issue only when the tenant has stated the entity in that scheme's scope on the issue
date (SET-04, `e_invoice_in_scope`). This workspace states no scope ("no answer is not in
scope"), so the invoice issues without one (step 10c).

Test data (#656): RSIN `999999990` (elfproef), btw-id `NL999999990B01` (VIES: not registered),
EORI `NL` + RSIN, IBAN with a synthetic bank code `SYNB` (TODO(verify): not a DNB-registered
code), CN `29141100` (acetone, CN 2026).
"""

from __future__ import annotations

import uuid

from tests.access_support import AD_CODE, IEC
from tests.integration.e2e.acceptance.case import (
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    Filing,
    OpenBuyer,
    PackCase,
    PackFacts,
    ReceivedDocument,
    ReceivedReference,
    Registration,
)
from tests.integration.e2e.acceptance.marks import not_required

NL_VAT = "NL999999990B01"
NL_EORI = "NL999999990"
NL_IBAN = "NL42SYNB0123456789"
NL_BIC = "SYNBNL2AXXX"


def mrn() -> str:
    """A movement reference number as the Dutch export system (DMS) issues it: procedure
    letter A (export only), shape per the EU pack (#190)."""
    return f"26NL{uuid.uuid4().int % 10**12:012d}A2"


NL_CASE = PackCase(
    code="NL",
    country="NL",
    country_name="Netherlands",
    base_currency="EUR",
    pack="EU",
    fiscal_year_start_month=1,
    timezone="Europe/Amsterdam",
    legal_name="Synthetische Chemie Export B.V.",
    address={"line1": "Wilhelminakade 1", "city": "Rotterdam", "postal_code": "3072 AP",
             "country": "NL"},
    registrations=(Registration("VAT", NL_VAT), Registration("EORI", NL_EORI)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "NL",
        "account_holder": "Synthetische Chemie Export B.V.",
        "bank_name": "Synthetische Bank N.V.", "bank_address": "Coolsingel 1, Rotterdam",
        "iban": NL_IBAN, "swift_bic": NL_BIC, "is_default": True,
    },
    port="NLRTM",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USNYC",
    buyer_city="New York",
    fx_rate="0.92",
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic NL", "GBFXT", "United Kingdom"),
    costing=Costing(unit_cost="0.85", inland_origin="300", export_clearance="150",
                    origin_terminal="250"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        # Synthetic office of export (shape: NL + 6), TODO(verify): not a real Rotterdam office.
        customs_office="NL999001",
        exchange_rate="0.92",
        tariff_code="29141100",
        copy_title="EXPORT ACCOMPANYING DOCUMENT",
    ),
    # The invoice is issued VAT-exempt export (art. 146 VAT Directive), exit evidence; no
    # e-invoice reference is asked for at issue while no scope is stated (see the docstring).
    ci_checks=CiChecks(tax_treatment="EXPORT_EXEMPT", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_EXEMPT", treatment_evidence=True,
                         ci_languages=()),
    customs_events=(CustomsEvent("release", "cleared"), CustomsEvent("exit", "completed")),
    supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
    advance_filings=(
        Filing("ISF", "Importer Security Filing: filed by the importer of record (10+2)"),
    ),
    # The buyer files the ISF and passes on the transaction number it returns (#132).
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFNL000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required("the EU pack has no realisation regime and no export incentive"),
    },
)  # fmt: skip
