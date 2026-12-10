"""FR: a French exporter selling to the US (the EU pack narrowed to France): TVA intracommunautaire
and EORI; an export declaration (MRN) released and exited from Le Havre; no realisation regime and
no export incentive, so step 11 runs its not-required form. All synthetic (#656).

What the pack says about the invoice's e-invoice reference (#211): France's e-invoicing and
e-reporting reform (`E_INVOICING_REPORTING`, member state FR) is narrowed into the pack, and its
notes say exports are e-reported, not e-invoiced. The case never assumes a link: whichever scheme
the narrowed pack's French `EXPORT_EXEMPT` names (none today), a reference is asked for at issue
only when the tenant has stated the entity in that scheme's scope on the issue date (SET-04,
`e_invoice_in_scope`). This workspace states no scope ("no answer is not in scope"), so the
invoice issues without one (step 10c).

Test data (#656): SIREN `999999998` (Luhn), TVA `FR11999999998` (key (12 + 3 * (SIREN mod 97))
mod 97; VIES: not registered), EORI `FR` + SIRET (SIREN + NIC `00012`), IBAN with a synthetic
code banque `99999` and a valid clé RIB (TODO(verify): not checked against the Banque de France
register), CN `29141100` (acetone, CN 2026).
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

FR_VAT = "FR11999999998"
FR_EORI = "FR99999999800019"
FR_IBAN = "FR7699999000010000000000115"
FR_BIC = "SYNBFRP2XXX"


def mrn() -> str:
    """A movement reference number as the French export system (DELTA G) issues it: procedure
    letter A (export only), shape per the EU pack (#190)."""
    return f"26FR{uuid.uuid4().int % 10**12:012d}A1"


FR_CASE = PackCase(
    code="FR",
    country="FR",
    country_name="France",
    base_currency="EUR",
    pack="EU",
    fiscal_year_start_month=1,
    timezone="Europe/Paris",
    legal_name="Chimie Synthétique Export SAS",
    address={"line1": "1 Quai de Southampton", "city": "Le Havre", "postal_code": "76600",
             "country": "FR"},
    registrations=(Registration("VAT", FR_VAT), Registration("EORI", FR_EORI)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "FR",
        "account_holder": "Chimie Synthétique Export SAS",
        "bank_name": "Banque Synthétique SA", "bank_address": "1 Rue de Paris, Le Havre",
        "iban": FR_IBAN, "swift_bic": FR_BIC, "is_default": True,
    },
    port="FRLEH",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USNYC",
    buyer_city="New York",
    fx_rate="0.92",
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic FR", "GBFXT", "United Kingdom"),
    costing=Costing(unit_cost="0.85", inland_origin="300", export_clearance="150",
                    origin_terminal="250"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        # Synthetic office of export (shape: FR + 6), TODO(verify): not a real Le Havre office.
        customs_office="FR999001",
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
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFFR000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required("the EU pack has no realisation regime and no export incentive"),
    },
)  # fmt: skip
