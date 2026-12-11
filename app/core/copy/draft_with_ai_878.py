"""#878 Draft with AI part 2: the cost_sheet and counter_offer kinds, and a credit note drafted
from a receipt (the short-payment amount from the record)."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_cost_sheet"] = "Cost sheet"
AI_DRAFTS["kind_counter_offer"] = "Buyer's response"
AI_DRAFTS["receipt_needs_one_invoice"] = (
    "Draft the credit note from a receipt matched to exactly one invoice, or from the invoice."
)
AI_DRAFTS["source_quotation_line"] = "Quotation {ref}, line {line_no}"
AI_DRAFTS["source_outstanding"] = "Outstanding on invoice {ref}"
AI_DRAFTS["quotation_line_display"] = "Line {line_no}: {description}"
for _key, _label in {
    "quotation_line": "Quotation line",
    "unit_cost": "Unit cost",
    "packing_cost": "Packing cost",
    "cost_currency": "Cost currency",
    "decision": "Decision",
    "counter_unit_price": "Counter price",
    "counter_quantity": "Counter quantity",
    "line_note": "Line note",
    "response_note": "Buyer's note",
}.items():
    AI_DRAFT_FIELDS[_key] = _label
AI_DRAFT_MISSING["no_quotation_line"] = "No line of the quotation matches"
AI_DRAFT_MISSING["no_short_payment"] = "The invoice has nothing outstanding"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
