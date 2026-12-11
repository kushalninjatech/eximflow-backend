"""#200 AI twins for customs and LCs: LC clause review, the `lc_application` draft kind."""

from __future__ import annotations

from typing import Final

from app.core.copy.ai_runs_api import AI_RUN_TASK_SUMMARIES
from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_RUN_TASK_SUMMARIES["lc_clause_review"] = "Reviewed a letter of credit's clauses"

LC_CLAUSE_REVIEW: Final[dict[str, str]] = {
    "no_clauses": (
        "This letter of credit has no documents-required (46A) or additional-conditions (47A) "
        "clauses to review."
    ),
    "failed": "The clauses could not be reviewed right now. Review them with the checklist.",
    "deferred": "The clause review is busy right now. Try again in a few minutes.",
    "reviewed": "Reviewed the 46A/47A clauses with AI: {kept} findings to look at",
}

AI_DRAFTS["kind_lc_application"] = "LC application"
AI_DRAFTS["source_purchase_order"] = "Purchase order {ref}"
AI_DRAFTS["purchase_order_not_import"] = (
    "An LC application is drafted for an import purchase order only."
)
AI_DRAFT_FIELDS["role"] = "Our role"
AI_DRAFT_FIELDS["status"] = "Status"
AI_DRAFT_FIELDS["purchase_order_id"] = "Purchase order"
AI_DRAFT_FIELDS["beneficiary_party_id"] = "Beneficiary (supplier)"
AI_DRAFT_FIELDS["amount"] = "Amount"
AI_DRAFT_FIELDS["applicant"] = "Applicant"
AI_DRAFT_FIELDS["beneficiary"] = "Beneficiary"
AI_DRAFT_FIELDS["goods_description"] = "Goods"
AI_DRAFT_FIELDS["port_of_loading"] = "Port of loading"
AI_DRAFT_FIELDS["port_of_discharge"] = "Port of discharge"
AI_DRAFT_FIELDS["latest_shipment_date"] = "Latest shipment date"
AI_DRAFT_FIELDS["partial_shipments_text"] = "Partial shipments"
AI_DRAFT_FIELDS["transhipment_text"] = "Transhipment"
AI_DRAFT_FIELDS["documents_required_text"] = "Documents required (46A)"
AI_DRAFT_MISSING["purchase_order_required"] = "Draft from the import purchase order"
AI_DRAFT_MISSING["purchase_order_not_priced"] = "The purchase order has no total yet"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
