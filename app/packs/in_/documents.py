"""India: what export invoices must declare (ADR 0124).

CGST Rules 2017, rule 46 (proviso): an invoice for the export of goods carries the endorsement
"SUPPLY MEANT FOR EXPORT ... ON PAYMENT OF INTEGRATED TAX" or "SUPPLY MEANT FOR EXPORT ... UNDER
BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX", as the case may be. The company's
Letter of Undertaking (registration `LUT`, its ARN) decides which: a live LUT on the document date
means without payment; no LUT on record means on payment of IGST (the company records its LUT in
company setup, SET-04, to change that).

TODO(verify): the current text of CGST rule 46 (the endorsement wording, and whether the LUT ARN
must be quoted) with a GST practitioner before relying on it.
"""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import DeclarationFacts, DocumentDeclaration
from app.packs.in_.facts import RULE_46

# Notification 17/2017-Central Tax, which substituted the export proviso of rule 46 (read
# 2026-12-09); the treatments' verified legends cite the same text.
_RULE_46 = RULE_46
_VERIFY = "CGST rule 46 endorsement wording (and the LUT ARN line) with a GST practitioner"


def _no_lut(facts: DeclarationFacts) -> bool:
    return not facts.registrations.get("LUT")


DOCUMENT_DECLARATIONS = (
    DocumentDeclaration(
        code="in.ci.export_under_lut",
        document_types=frozenset({"CI"}),
        text=(
            "SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF"
            " INTEGRATED TAX (LUT ARN {LUT})"
        ),
        directions=(TradeDirection.EXPORT,),
        sources=(_RULE_46,),
        verify=_VERIFY,
        superseded_by_treatment=True,  # --- #66: the treatment's verified rule 46 legend
    ),
    DocumentDeclaration(
        code="in.ci.export_on_payment_of_igst",
        document_types=frozenset({"CI"}),
        text="SUPPLY MEANT FOR EXPORT ON PAYMENT OF INTEGRATED TAX",
        directions=(TradeDirection.EXPORT,),
        when=_no_lut,
        sources=(_RULE_46,),
        verify=_VERIFY,
        superseded_by_treatment=True,  # --- #66: the treatment's verified rule 46 legend
    ),
)
