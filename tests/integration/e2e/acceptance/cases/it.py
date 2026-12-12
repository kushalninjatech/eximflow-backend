"""IT: an Italian exporter selling to the US (the EU pack narrowed to Italy): Partita IVA and
EORI; an export declaration (MRN) released and exited from Genoa; no realisation regime and no
export incentive, so step 11 runs its not-required form. All synthetic.

What the pack says about the invoice's e-invoice reference (#211): Italy's SDI covers
cross-border supplies, but an export with a customs export declaration (bolletta doganale) is
excluded (d.lgs. 127/2015 art. 1(3-bis)), so the narrowed pack's `EXPORT_EXEMPT` names no
scheme and the invoice issues without an Identificativo SdI (step 10c). Only Italy's
`INTRA_EU_SUPPLY` links SDI.

Test data (orchestrator s6, #289): P.IVA `IT99999990015` (serial 9999999, office 001, Luhn 5;
VIES: not registered), EORI the same number, IBAN with a synthetic ABI `99999`
(TODO(verify): not checked against the Banca d'Italia register), CN `29141100` (acetone, CN 2026).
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

IT_VAT = "IT99999990015"
IT_EORI = "IT99999990015"
IT_IBAN = "IT12L9999901000000000000001"
IT_BIC = "SYNBITM2XXX"


def mrn() -> str:
    """A movement reference number as the Italian export system (AIDA) issues it: procedure
    letter A (export only), shape per the EU pack (#190)."""
    return f"26IT{uuid.uuid4().int % 10**12:012d}A8"


IT_CASE = PackCase(
    code="IT",
    country="IT",
    country_name="Italy",
    base_currency="EUR",
    pack="EU",
    fiscal_year_start_month=1,
    timezone="Europe/Rome",
    legal_name="Chimica Sintetica Export S.r.l.",
    address={"line1": "Via di Francia 1", "city": "Genova", "postal_code": "16149",
             "country": "IT"},
    registrations=(Registration("VAT", IT_VAT), Registration("EORI", IT_EORI)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "IT",
        "account_holder": "Chimica Sintetica Export S.r.l.",
        "bank_name": "Banca Sintetica S.p.A.", "bank_address": "Via Roma 1, Genova",
        "iban": IT_IBAN, "swift_bic": IT_BIC, "is_default": True,
    },
    port="ITGOA",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USNYC",
    buyer_city="New York",
    fx_rate="0.92",
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic IT", "GBFXT", "United Kingdom"),
    costing=Costing(unit_cost="0.85", inland_origin="300", export_clearance="150",
                    origin_terminal="250"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        # Synthetic office of export (shape: IT + 6), TODO(verify): not a real Genoa office.
        customs_office="IT999001",
        exchange_rate="0.92",
        tariff_code="29141100",
        copy_title="EXPORT ACCOMPANYING DOCUMENT",
    ),
    # The invoice is issued VAT-exempt export (art. 146 VAT Directive), exit evidence; the
    # pack's Italian EXPORT_EXEMPT names no e-invoice scheme (exports under a customs
    # declaration are outside SDI), so no Identificativo SdI is asked for at issue.
    ci_checks=CiChecks(tax_treatment="EXPORT_EXEMPT", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_EXEMPT", treatment_evidence=True,
                         ci_languages=()),
    customs_events=(CustomsEvent("release", "cleared"), CustomsEvent("exit", "completed")),
    supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
    advance_filings=(
        Filing("ISF", "Importer Security Filing: filed by the importer of record (10+2)"),
    ),
    # The buyer files the ISF and passes on the transaction number it returns (#132).
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFIT000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required("the EU pack has no realisation regime and no export incentive"),
    },
)  # fmt: skip
