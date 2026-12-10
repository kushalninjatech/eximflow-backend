"""#96 Draft with AI: sales_order and purchase_order

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_sales_order"] = "Sales order"
AI_DRAFTS["kind_purchase_order"] = "Purchase order"
AI_DRAFTS["source_quotation"] = "Quotation {ref}"
AI_DRAFTS["source_sales_order"] = "Sales order {ref}"
AI_DRAFTS["source_party"] = "Party {name}"
AI_DRAFTS["source_cost"] = "Sales order {ref}, line cost"
AI_DRAFT_FIELDS["customer_po_number"] = "Customer PO number"
AI_DRAFT_FIELDS["customer_po_date"] = "Customer PO date"
AI_DRAFT_FIELDS["latest_ship_date"] = "Latest ship date"
AI_DRAFT_FIELDS["supplier_id"] = "Supplier"
AI_DRAFT_FIELDS["sales_order_id"] = "Sales order"
AI_DRAFT_FIELDS["order_date"] = "Order date"
AI_DRAFT_FIELDS["cargo_ready_date"] = "Cargo ready date"
AI_DRAFT_MISSING["supplier_required"] = "Pick the supplier first"
AI_DRAFT_MISSING["no_cost_price"] = "No cost price on the sales order"
