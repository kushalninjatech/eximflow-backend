"""PL: a Polish exporter selling to the US (the EU pack narrowed to Poland): NIP (VAT) and EORI;
a PLN base currency; an export declaration (MRN) released and exited from Gdańsk; no
realisation regime and no export incentive, so step 11 runs its not-required form. All
synthetic.

What the pack says about the invoice's e-invoice reference (#211): Poland's `EXPORT_EXEMPT`
links KSeF (exports are issued in KSeF), so a KSeF number is asked for at issue exactly when the
tenant has stated the entity in KSeF scope on the issue date (SET-04, `e_invoice_in_scope`).
This workspace states no scope ("no answer is not in scope"), so the invoice issues without a
KSeF number (step 10c).

Test data (orchestrator s6, #289): NIP `9999999901` (weights 6,5,7,2,3,4,5,6,7, mod 11; VIES and
the MF white list: not registered), EORI `PL` + NIP + `00000`, IBAN with a synthetic bank code
`999` (TODO(verify): not checked against the NBP register), CN `29141100` (acetone, CN 2026).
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

PL_VAT = "PL9999999901"
PL_EORI = "PL999999990100000"
PL_IBAN = "PL96999000120000000000000001"
PL_BIC = "SYNBPLP2XXX"
# 1 USD in PLN (synthetic, near the market rate).
USD_PLN = "3.65"


def mrn() -> str:
    """A movement reference number as the Polish export system (AES/ECS PL2) issues it:
    procedure letter A (export only), shape per the EU pack (#190)."""
    return f"26PL{uuid.uuid4().int % 10**12:012d}A3"


PL_CASE = PackCase(
    code="PL",
    country="PL",
    country_name="Poland",
    base_currency="PLN",
    pack="EU",
    fiscal_year_start_month=1,
    timezone="Europe/Warsaw",
    legal_name="Syntetyczna Chemia Eksport Sp. z o.o.",
    address={"line1": "ul. Długie Pobrzeże 1", "city": "Gdańsk", "postal_code": "80-888",
             "country": "PL"},
    registrations=(Registration("VAT", PL_VAT), Registration("EORI", PL_EORI)),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "PL",
        "account_holder": "Syntetyczna Chemia Eksport Sp. z o.o.",
        "bank_name": "Bank Syntetyczny S.A.", "bank_address": "ul. Targ Rybny 1, Gdańsk",
        "iban": PL_IBAN, "swift_bic": PL_BIC, "is_default": True,
    },
    port="PLGDN",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USNYC",
    buyer_city="New York",
    fx_rate=USD_PLN,
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic PL", "GBFXT", "United Kingdom"),
    # In PLN: the same cost sheet as the EUR cases at about 4.2 PLN to the euro.
    costing=Costing(unit_cost="3.55", inland_origin="1260", export_clearance="630",
                    origin_terminal="1050"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=mrn,
        # Synthetic office of export (shape: PL + 6), TODO(verify): not a real Gdańsk office.
        customs_office="PL999001",
        exchange_rate=USD_PLN,
        tariff_code="29141100",
        copy_title="EXPORT ACCOMPANYING DOCUMENT",
    ),
    # The invoice is issued VAT-exempt export (art. 146 VAT Directive), exit evidence; the
    # pack's Polish EXPORT_EXEMPT links KSeF, needed only when the entity is in KSeF scope.
    ci_checks=CiChecks(tax_treatment="EXPORT_EXEMPT", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_EXEMPT", treatment_evidence=True,
                         ci_languages=()),
    customs_events=(CustomsEvent("release", "cleared"), CustomsEvent("exit", "completed")),
    supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
    advance_filings=(
        Filing("ISF", "Importer Security Filing: filed by the importer of record (10+2)"),
    ),
    # The buyer files the ISF and passes on the transaction number it returns (#132).
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFPL000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required("the EU pack has no realisation regime and no export incentive"),
    },
)  # fmt: skip
