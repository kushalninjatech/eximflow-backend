"""CA: a Canadian exporter selling to Germany (the CA pack): the Business Number with its RM
(import-export) and RT (GST/HST) program accounts and the CARM registration; an export
declaration reported in CERS (proof of report) and exited; the invoice zero-rated for GST/HST;
duties drawback listed by the pack but nothing claimed, and no export-proceeds regime, so step
11 runs its not-required form. All synthetic.

The numbers are the s6 test data (#275): BN 100000009 is 10000000 with its Luhn digit; the RM,
RT and CARM values pass the pack's program-account validators. The NDR1 ("no declaration
required") behaviour for goods to the US is covered by the CA customs pack's own tests (#134):
this buyer is in Germany, so the export needs its declaration.
"""

from __future__ import annotations

import uuid

from app.core import clock
from tests.access_support import AD_CODE, DE_VAT, IEC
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
    Registration,
)
from tests.integration.e2e.acceptance.marks import not_required

BN = "100000009"  # TODO(verify): the CRA doesn't publish the BN check; the pack only warns
RM_ACCOUNT = f"{BN}RM0001"  # TODO(verify): BN + RM + 4 digits (pack TODO)
RT_ACCOUNT = f"{BN}RT0001"  # TODO(verify): BN + RT + 4 digits (pack TODO)
# The EFT routing shape: 0 + institution 999 + transit 00001. TODO(verify): institution 999 was
# not checked against the Payments Canada list; the API checks no routing code but IFSC.
TRANSIT = "099900001"
# The Canadian Export Classification of acetone (Statistics Canada, 65-209-X2026001, ch. 29:
# 2914.11 00): CERS takes the 8-digit export classification, not the 10-digit import tariff.
ACETONE_EXPORT = "29141100"


def proof_of_report() -> str:
    """A CERS proof-of-report number: the exporter's authorization ID (2 letters + 4 digits),
    the submission date (YYYYMMDD) and the CBSA's sequence number."""
    return f"SY1234{clock.now():%Y%m%d}{uuid.uuid4().int % 10**6:06d}"


CA_CASE = PackCase(
    code="CA",
    country="CA",
    country_name="Canada",
    base_currency="CAD",
    pack="CA",
    fiscal_year_start_month=1,
    timezone="America/Toronto",
    legal_name="Synthetic Chemical Exports Inc.",
    address={"line1": "1000 Rue de la Commune Ouest", "city": "Montreal",
             "postal_code": "H3C 1A1", "country": "CA"},
    registrations=(
        Registration("BN", BN),
        Registration("RM", RM_ACCOUNT),
        Registration("RT", RT_ACCOUNT),
        Registration("CARM", RM_ACCOUNT),
    ),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "CA",
        "account_holder": "Synthetic Chemical Exports Inc.", "bank_name": "Synthetic Bank of Canada",
        "bank_address": "1 Place Ville Marie, Montreal", "account_number": "1234567",
        "routing_code": TRANSIT, "routing_type": "TRANSIT", "swift_bic": "SYNBCAT2XXX",
        "is_default": True,
    },
    port="CAMTR",
    buyer_country="DE",
    buyer_country_name="Germany",
    buyer_tax_id=DE_VAT,
    buyer_port="DEHAM",
    buyer_city="Hamburg",
    fx_rate="1.36",
    open_buyer=OpenBuyer("Aurora Textiles Synthetic CA", "DEHAM", "Germany"),
    costing=Costing(unit_cost="1.15", inland_origin="400", export_clearance="200",
                    origin_terminal="350"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=proof_of_report,
        exchange_rate="1.36",
        tariff_code=ACETONE_EXPORT,
        copy_title="EXPORT DECLARATION (CERS)",
        data={"exporter_bn": RM_ACCOUNT, "destination_country": "DE", "restricted": False},
        line_data={"hs_code": ACETONE_EXPORT},
    ),
    # The invoice is zero-rated for GST/HST (Excise Tax Act Sch. VI Part V s.12). The pack states
    # an evidence rule for it (#517), so a proof-of-export task opens.
    ci_checks=CiChecks(tax_treatment="EXPORT_ZERO_RATED", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_ZERO_RATED", treatment_evidence=True,
                         ci_languages=()),
    # CERS: proof of report issued (cleared), then the goods leave Canada.
    customs_events=(CustomsEvent("reported", "cleared"), CustomsEvent("exited", "completed")),
    supplier_documents=(
        ReceivedDocument("SDS", "SAFETY DATA SHEET"),
        ReceivedDocument("REACH_CONF", "REACH CONFORMITY DECLARATION"),
    ),
    advance_filings=(Filing("ENS", "Entry summary declaration: filed by the carrier in ICS2"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required(
            "the CA pack has no export-proceeds regime, and drawback is listed but not claimed"
        ),
    },
)  # fmt: skip
