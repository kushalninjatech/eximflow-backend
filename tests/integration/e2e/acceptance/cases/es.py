"""ES: a Spanish exporter selling to the US (the EU pack narrowed to Spain): NIF-IVA and EORI; an
export declaration (MRN) released and exited from Valencia; no realisation regime and no export
incentive, so step 11 runs its not-required form. All synthetic (#656).

What the pack says about the invoice's e-invoice reference (#211): Spain's VERI*FACTU row
(`ES_VERIFACTU`) is narrowed into the pack and records every invoice, exports included, from its
own start date. The case never assumes a link: whichever scheme the narrowed pack's Spanish
`EXPORT_EXEMPT` names (none today), a reference is asked for at issue only when the tenant has
stated the entity in that scheme's scope on the issue date (SET-04, `e_invoice_in_scope`). This
workspace states no scope ("no answer is not in scope"), so the invoice issues without one
(step 10c).

Test data (#656): CIF `B99999997` (letter B, a sociedad limitada; Luhn control digit 7; VIES:
not registered), NIF-IVA `ES` + CIF, EORI the same number, IBAN with a synthetic entidad `9999`
and valid dígitos de control (TODO(verify): not checked against the Banco de España register), CN
`29141100` (acetone, CN 2026).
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

ES_VAT = "ESB99999997"
ES_EORI = "ESB99999997"
ES_IBAN = "ES8099990001450000000001"
ES_BIC = "SYNBESM2XXX"


def mrn() -> str:
    """A movement reference number as the Spanish export system (AES) issues it: procedure
    letter A (export only), shape per the EU pack (#190)."""
    return f"26ES{uuid.uuid4().int % 10**12:012d}A5"


ES_CASE = PackCase(
    code="ES",
    country="ES",
    country_name="Spain",
    base_currency="EUR",
    pack="EU",
    fiscal_year_start_month=1,
    timezone="Europe/Madrid",
    legal_name="Química Sintética Exportación S.L.",
    address={"line1": "Avenida del Puerto 1", "city": "Valencia", "postal_code": "46021",
             "country": "ES"},
    registrations=(Registration("VAT", ES_VAT), Registration("EORI", ES_EORI)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "ES",
        "account_holder": "Química Sintética Exportación S.L.",
        "bank_name": "Banco Sintético S.A.", "bank_address": "Calle de Colón 1, Valencia",
        "iban": ES_IBAN, "swift_bic": ES_BIC, "is_default": True,
    },
    port="ESVLC",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USNYC",
    buyer_city="New York",
    fx_rate="0.92",
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic ES", "GBFXT", "United Kingdom"),
    costing=Costing(unit_cost="0.85", inland_origin="300", export_clearance="150",
                    origin_terminal="250"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        # Synthetic office of export (shape: ES + 6), TODO(verify): not a real Valencia office.
        customs_office="ES999001",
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
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFES000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required("the EU pack has no realisation regime and no export incentive"),
    },
)  # fmt: skip
