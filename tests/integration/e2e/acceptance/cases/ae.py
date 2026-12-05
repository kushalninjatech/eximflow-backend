"""AE: a Dubai exporter selling to India (the AE pack): the TRN, the Dubai customs client code and
the trade licence; an export declaration lodged in Mirsal 2, cleared, then exited on customs'
exit certificate; the invoice zero-rated for VAT with the 90-day proof-of-export rule; no
export-proceeds regime and no export incentive claimed, so step 11 runs its not-required form.
All synthetic.

The numbers are the s6 test data (#256). TODO(verify): there is no official shape for the TRN
prefix, the Dubai client code or the trade licence number (all are AE pack TODOs); the values pass
because the pack takes 15 digits and free text.

The tariff line is 8 digits, not the 12 the ticket's AC4 asks for: the AE export schema keeps 8
digits for an export to the rest of the world (Dubai Customs' clarification of Notice 10/2025)
and warns on a 12-digit line unless the declaration is marked `gcc_trade`. The buyer is in India,
so the pack's answer is the 8-digit GCC code. Acetone is `29141100` (12-digit ICT
`291411000000`) in Dubai Customs' HS Code Master v3.3, row 3961.

The e-invoice half of AC3 is not proven here. Finalise states an e-invoice requirement only when
the seller entity has a stated in-scope answer for the scheme (`entity_e_invoice_scopes`,
`EInvoicingService.in_scope`; `invoice_tax.checks.e_invoice_requirement`). The journey's fresh
workspace never states one, so no reference is required on any date, before or after phase 1
(2027-01-01), and the shared steps don't read the snapshot's `e_invoice`. Gap row C1 in
`docs/plans/C-acceptance-gaps.md`.

The seller and its goods are on the Dubai mainland, outside any Designated Zone (the legal name's
"FZE" is the ticket's contract): the goods leave through Jebel Ali port as a plain export, not a
free-zone declaration (`free_zone` unset), zero-rated under art. 45(1) on the 90-day evidence rule.
A Designated-Zone seller is a different VAT story (art. 30(3), Executive Regulation art. 51).
The address is invented ("Office 000", "Synthetic Business Centre"); the UAE has no postcodes.
"""

from __future__ import annotations

import uuid

from tests.access_support import DE_EORI, DE_VAT, GSTIN
from tests.integration.e2e.acceptance.case import (
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    OpenBuyer,
    PackCase,
    PackFacts,
    ReceivedDocument,
    Registration,
)
from tests.integration.e2e.acceptance.marks import not_required

TRN = "100999900000003"  # TODO(verify): 15 digits; that every TRN starts with 100 (pack TODO)
CLIENT_CODE = "AE-9990001"  # TODO(verify): "AE-" + 7 digits is a secondary-source shape
TRADE_LICENCE = "SYN-900001"  # TODO(verify): no published shape; the pack takes free text
IBAN = "AE879990000000000000001"  # bank code 999, account 0000000000000001, mod-97 checked
BIC = "SYNBAEA2XXX"
# Acetone in the GCC Common Customs Tariff: the 8-digit code an export outside the GCC takes.
ACETONE_EXPORT = "29141100"
AED_PER_USD = "3.6725"  # the dirham's USD peg


def declaration_number() -> str:
    """A Mirsal 2 export declaration number. TODO(verify): the shape (the pack keeps it as
    issued); a 3-digit prefix and a 9-digit sequence."""
    return f"101{uuid.uuid4().int % 10**9:09d}"


AE_CASE = PackCase(
    code="AE",
    country="AE",
    country_name="United Arab Emirates",
    base_currency="AED",
    pack="AE",
    fiscal_year_start_month=1,
    timezone="Asia/Dubai",
    legal_name="Synthetic Chemicals Trading FZE",
    address={"line1": "Office 000, Synthetic Business Centre, Al Quoz Industrial Area 3",
             "city": "Dubai", "country": "AE"},
    registrations=(
        Registration("TRN", TRN),
        Registration("CUSTOMS_CLIENT_CODE", CLIENT_CODE, scope="AE-DU", valid_to="2027-12-31"),
        Registration("TRADE_LICENCE", TRADE_LICENCE, valid_to="2027-12-31"),
    ),
    foreign_registrations=(Registration("VAT", DE_VAT), Registration("EORI", DE_EORI)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "AE",
        "account_holder": "Synthetic Chemicals Trading FZE", "bank_name": "Synthetic Bank PJSC",
        "bank_address": "Sheikh Zayed Road, Dubai", "iban": IBAN, "swift_bic": BIC,
        "is_default": True,
    },
    port="AEJEA",
    buyer_country="IN",
    buyer_country_name="India",
    buyer_tax_id=GSTIN,
    buyer_port="INNSA",
    buyer_city="Mumbai",
    fx_rate=AED_PER_USD,
    open_buyer=OpenBuyer("Aurora Textiles Synthetic AE", "DEHAM", "Germany"),
    costing=Costing(unit_cost="3.40", inland_origin="1200", export_clearance="600",
                    origin_terminal="900"),
    declaration_type="EXPORT_DECLARATION",
    declaration=Declaration(
        number=declaration_number,
        exchange_rate=AED_PER_USD,
        tariff_code=ACETONE_EXPORT,
        copy_title="EXPORT DECLARATION",
        data={"customs_client_code": CLIENT_CODE, "exit_point": "Jebel Ali"},
        line_data={"net_mass_kg": "16000"},  # the shared trade: 16 t of acetone
    ),
    # The invoice is zero-rated for VAT (Federal Decree-Law 8/2017 art. 45(1)); the goods must
    # leave within 90 days of supply (Executive Regulation art. 30), so a proof-of-export task
    # opens.
    ci_checks=CiChecks(tax_treatment="EXPORT_ZERO_RATED", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_ZERO_RATED", treatment_evidence=True,
                         ci_languages=()),
    # Mirsal 2: cleared by customs, then customs' exit certificate (ref required) marks the exit.
    customs_events=(CustomsEvent("cleared", "cleared"),
                    CustomsEvent("exit_certificate", "completed")),
    supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required(
            "the AE pack has no export-proceeds regime, and no export incentive is claimed"
        ),
    },
)  # fmt: skip
