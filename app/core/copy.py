"""Every display string the API returns lives here, so wording is reviewable in one place.

Product voice (see the prototype's wording rules): never "agent"; say "AI",
"Suggested by AI", or the automation's job name. Verb-first actions.
Keys are stable; values are English and will move to i18n catalogues.
"""

from __future__ import annotations

from typing import Final

AUTOMATION_NAMES: Final[dict[str, str]] = {
    "smart_inbox": "Smart inbox",
    "document_reading": "Document reading",
    "document_check": "Document check",
    "document_drafting": "Document drafting",
    "follow_ups": "Follow-ups",
    "freight_quotes": "Freight quotes",
    "live_tracking": "Live tracking",
    "collections": "Collections",
    "purser": "Purser",
}

# AI feature switches (ADR 0080): name, what it does, and what a person does by hand when it is off.
AI_FEATURE_NAMES: Final[dict[str, str]] = {
    "all": "AI",
    **AUTOMATION_NAMES,
    "memory": "Memory and learning",
    "skills": "Skills",
    "import_mapping": "Import column mapping",
}

AI_FEATURE_DESCRIPTIONS: Final[dict[str, str]] = {
    "all": "Every AI feature in this workspace.",
    "smart_inbox": "Sorts incoming email and WhatsApp, links it to records and reads enquiries.",
    "document_reading": "Reads uploaded documents and fills in their key fields.",
    "document_check": "Explains name and address differences and drafts correction requests.",
    "document_drafting": "Suggests a template and LC wording when you ask for help drafting.",
    "follow_ups": "Chases missing documents and promises on a schedule.",
    "freight_quotes": "Reads a forwarder's reply into a freight quote.",
    "live_tracking": "Updates shipments from carrier tracking and drafts buyer updates.",
    "collections": "Drafts payment reminders and reads payment advice.",
    "purser": "Answers questions and prepares actions in chat.",
    "memory": "Learns from your corrections and uses what it learned.",
    "skills": "Step-by-step procedures Purser follows.",
    "import_mapping": "Matches spreadsheet columns to fields when you import data.",
}

AI_FEATURE_MANUAL: Final[dict[str, str]] = {
    "all": "Everything AI does can be done by hand from the same screens.",
    "smart_inbox": "Messages still arrive in the inbox. Link them to records and reply by hand.",
    "document_reading": "Documents are still stored and shown. Enter or confirm their fields by hand.",
    "document_check": "Run the Document check and request corrections from each mismatch by hand.",
    "document_drafting": "Generate documents from templates and edit them by hand.",
    "follow_ups": "Send reminders yourself from the record or the inbox.",
    "freight_quotes": "Enter the quote's charges by hand and compare quotes as usual.",
    "live_tracking": "Tracking events are still shown. Record milestones and dates by hand.",
    "collections": "Draft a reminder from the invoice and record payments by hand.",
    "purser": "Use the screens directly.",
    "memory": "Nothing new is learned and learned facts are not used by AI.",
    "skills": "Purser works without skills; skills can't be tested.",
    "import_mapping": "Match each column to a field by hand before importing.",
}

AI_FEATURE_REASONS: Final[dict[str, str]] = {
    "on": "On",
    "ai_off_for_deployment": "AI is turned off for this installation.",
    "feature_off_for_deployment": "This feature is turned off for this installation.",
    "ai_off_for_workspace": "AI is turned off for this workspace.",
    "feature_off_for_workspace": "Turned off for this workspace.",
    "shadow_for_deployment": (
        "Measuring in the background for this installation: AI runs, nobody sees its results yet."
    ),
    "shadow_for_workspace": (
        "Measuring in the background for this workspace: AI runs, nobody sees its results yet."
    ),
    "shadow_unsupported": (
        "Off while AI is measured in the background: this feature can't run unseen."
    ),
    "allowance_exhausted": "Paused: this month's AI allowance is used up.",
}

# Shadow mode and the accuracy dashboard (ADR 0212, screen AI-12).
SHADOW_JOB_NAMES: Final[dict[str, str]] = {
    "document_reading": "Document reading",
    "intake_linking": "Smart inbox: linking conversations",
    "intake_intent": "Smart inbox: what a message is about",
    "follow_ups": "Follow-ups",
    "payment_matching": "Payment suggestions from bank advices",
    "freight_quote_reading": "Freight quote reading",
    "buyer_updates": "Buyer updates from tracking",
}

SHADOW_JOB_DESCRIPTIONS: Final[dict[str, str]] = {
    "document_reading": "Each field AI read from a document, compared with what your team typed.",
    "intake_linking": "The shipment or order AI would have linked a conversation to, compared "
    "with the one your team chose.",
    "intake_intent": "What AI thought a message was about, compared with what your team did next.",
    "follow_ups": "Reminders AI would have sent, compared with the chasers your team sent "
    "themselves.",
    "payment_matching": "The payment AI would have suggested from a bank advice, compared with the "
    "payment your team recorded.",
    "freight_quote_reading": "The charges AI would have read from a forwarder's reply, compared "
    "with the quote your team entered.",
    "buyer_updates": "Updates AI would have sent a buyer, compared with the updates your team "
    "sent.",
}

SHADOW_VERDICT_LABELS: Final[dict[str, str]] = {
    "match": "Same as your team",
    "partial": "Partly the same",
    "miss": "Different from your team",
    "false_positive": "Your team didn't think it was needed",
    "no_human_action": "Nothing to compare with",
}

SHADOW: Final[dict[str, str]] = {
    "method": (
        "While a feature measures in the background, AI runs on your real messages, documents "
        "and shipments but nothing it produces is shown, saved to a record or sent. Each result "
        "is later compared with what your team did by hand. Rates count only results that could "
        "be compared, and each comes with its number of samples and a 95% range (Wilson "
        "interval): with few samples the range is wide. Figures are refreshed every night."
    ),
    "bad_period": "The start date must be on or before the end date.",
    "period_too_long": "Choose a period of at most {days} days.",
    "unknown_job": "There is no AI job called {job}.",
}

AI_MODE_LABELS: Final[dict[str, str]] = {
    "off": "Off",
    "shadow": "Measuring in the background",
    "on": "On",
}

AI_FEATURE_ERRORS: Final[dict[str, str]] = {
    "disabled": "{name} is turned off. {manual}",
    "allowance_exhausted": "{name} is paused until next month: this month's AI allowance is "
    "used up. {manual}",
    "unavailable": "{name} can't be turned on here: {reason}",
    "unknown": "There is no AI feature called {key}.",
    "turned_on": "{name} turned on",
    "turned_off": "{name} turned off",
    "disabled_shadow": (
        "{name} is measuring its accuracy in the background, so its results aren't shown yet. "
        "{manual}"
    ),
    "turned_shadow": "{name} set to measure in the background",
    "shadow_unsupported": "{name} can't measure in the background; turn it on or off instead.",
    "mode_conflict": "Send either `enabled` or `mode`, and make them agree (`enabled: false` is "
    "`mode: off`).",
    "mode_missing": "Send `enabled` or `mode`.",
}

# AI usage and allowances (ADR 0214, screen AI-14). Meters, not prices: no amounts of money here.
AI_USAGE_METER_NAMES: Final[dict[str, str]] = {
    "document_pages_read": "Document pages read",
    "messages_analysed": "Messages analysed",
    "ai_drafts": "Drafts written with AI",
    "autonomous_actions": "Actions done automatically",
    "assistant_questions": "Questions answered by Purser",
    "voice_minutes": "Voice minutes transcribed",
    "ai_managed_records": "Records followed by AI",
    "external_agent_calls": "Requests from connected AI apps",
    "tracked_containers": "Containers tracked live",
}

AI_USAGE_METER_DESCRIPTIONS: Final[dict[str, str]] = {
    "document_pages_read": "Each page of a document the AI read into fields.",
    "messages_analysed": "Each email or WhatsApp message the Smart inbox analysed.",
    "ai_drafts": "Each form filled or message written by AI for a person to check.",
    "autonomous_actions": "Each action sent automatically under a policy you set.",
    "assistant_questions": "Each answer Purser gave.",
    "voice_minutes": "Minutes of voice notes and calls turned into text.",
    "ai_managed_records": "Each record AI followed for at least a day in the month.",
    "external_agent_calls": "Each request your connected AI apps or a partner's system made.",
    "tracked_containers": "Each container live tracking followed in the month.",
}

AI_USAGE_UNITS: Final[dict[str, tuple[str, str]]] = {
    "page": ("page", "pages"),
    "message": ("message", "messages"),
    "draft": ("draft", "drafts"),
    "action": ("action", "actions"),
    "question": ("question", "questions"),
    "minute": ("minute", "minutes"),
    "record_month": ("record", "records"),
    "call": ("request", "requests"),
    "container_month": ("container", "containers"),
}

AI_USAGE_STATUS_LABELS: Final[dict[str, str]] = {
    "no_allowance": "No monthly allowance",
    "within": "Within this month's allowance",
    "warning": "Over 80% of this month's allowance",
    "exhausted": "This month's allowance is used up",
}

AI_USAGE_BEHAVIOUR_LABELS: Final[dict[str, str]] = {
    "pause": "Pause the AI and carry on by hand until next month",
    "continue": "Carry on and count the extra as overage",
}

AI_USAGE: Final[dict[str, str]] = {
    "unknown_meter": "There is no AI meter called {meter}.",
    "bad_period": "Choose a month like 2027-01.",
    "behaviour_changed": "{meter}: at 100% of the allowance, {behaviour}",
    "export_too_large": (
        "This month has {rows} usage rows; the limit for one file is {limit}. Export one meter "
        "at a time."
    ),
    "warning": "80% of this month's allowance used",
    "exhausted": "this month's allowance is used up",
    "next_pause": "The AI pauses at 100%; people carry on by hand.",
    "next_paused": "Paused until next month; people carry on by hand.",
    "next_continue": "Further use counts as overage.",
}

LABELS: Final[dict[str, str]] = {
    "suggested_by_ai": "Suggested by AI",
    "read_by_ai": "Read by AI",
    "ai_analysis": "AI analysis",
    "not_stated": "Not stated",
    "sent_for_you": "Sent for you",
}

HEALTH: Final[dict[str, str]] = {
    "ok": "All systems working",
    "degraded": "Some systems are not responding",
}

REFERENCE: Final[dict[str, str]] = {
    "port_not_found": "We couldn't find a port with that UN/LOCODE.",
    "bad_cursor": "This page link is no longer valid. Reload the list.",
}

# Quotation / order arithmetic (app/services/pricing.py). `{name}` placeholders are filled in.
PRICING: Final[dict[str, str]] = {
    "unknown_currency": "{currency} isn't a currency we can price in. Use an ISO 4217 code like USD.",
    "currency_mismatch": "Every line must be in {expected}; one is in {currency}. Convert it first.",
    "no_lines": "Add at least one line.",
    "quantity_not_positive": "Quantities must be more than zero.",
    "negative_amount": "Prices, costs and charges can't be negative.",
    "not_finite": "Enter a real number.",
    "percent_out_of_range": "Percentages must be between 0 and 100.",
    "too_precise": "{currency} amounts can't have that many decimal places.",
    "discount_both": "Give the discount as a percentage or an amount, not both.",
    "discount_exceeds_subtotal": "The discount is larger than the lines it applies to.",
    "freight_not_allowed": "{incoterm} prices don't include freight. Remove it or change the Incoterm.",
    "insurance_not_allowed": "{incoterm} prices don't include insurance. Remove it or change the Incoterm.",
    "freight_required": "{incoterm} prices must include freight. Enter the freight amount.",
    "insurance_both": "Give the insurance as an amount or as a rate, not both.",
    "insurance_rate_too_high": "That insurance rate is too high to price.",
    "cover_out_of_range": "Insurance cover must be between 100% and 200% of the CIF value.",
    "amount_too_large": "That amount is too large.",
    "incomplete": "Still missing: {missing}.",
}

# Products and pricing (ADRs 0082-0084): product catalogue, price lists, the price lookup.
PRODUCT_CATALOG: Final[dict[str, str]] = {
    "product_not_found": "Product not found.",
    "packing_not_found": "Packing not found.",
    "classification_not_found": "No tariff codes for this product in {country} yet.",
    "classification_exists": "These codes were set meanwhile. Reload and try again.",
    "classification_missing": "There are no codes to update. Reload and try again.",
    "tariff_code_invalid": "{direction} code: {message}",
    "hs6_differs": "{direction} code {code} doesn't start with the product's HS code {hs6}.",
    "policy_unconfirmed": "Not listed as regulated in our data for {country}. Confirm the export policy of {code} in the official schedule.",
    "no_pack_data": "We have no export policy or incentive data for {country} yet.",
    "unit_unknown": "{unit} isn't a UN/ECE unit we know.",
    "unit_is_base": "{unit} is the product's own unit; it needs no conversion.",
    "unit_duplicate": "{unit} is listed twice.",
    "factor_required": "Enter how many {base} one {unit} is.",
    "factor_positive": "A conversion factor must be more than zero.",
    "factor_fixed": "1 {unit} is always {expected} {base}.",
    "factor_disagrees": "1 {unit} = {expected} {base} follows from your {other} conversion; the two disagree.",
    "units_invalid": "Some unit conversions need fixing.",
    "package_type_unknown": "{code} isn't a UN/ECE package type code.",
    "container_type_unknown": "{code} isn't a container type we know.",
    "container_type_duplicate": "Container type {code} is listed twice.",
    "quantity_unit_not_convertible": "{unit} doesn't convert to the product's unit {base}. Add the conversion under Units first.",
    "weight_unit_invalid": "{unit} isn't a unit of weight.",
    "dimension_unit_invalid": "{unit} isn't a unit of length.",
    "weights_disagree": "Gross weight must equal net plus tare ({expected}).",
    "gross_below_net": "Gross weight can't be less than the net weight.",
    "gross_below_tare": "Gross weight must be more than the tare.",
    "volume_too_small": "These dimensions give a volume too small to record.",
    "quantity_positive": "Enter a quantity above zero.",
    "packing_in_use": "Price lists still use this packing. Remove it from them first.",
    "unit_in_use": "Packings {packings} are counted in {unit}; keep that conversion or change them first.",
    "sku_taken": "A product with SKU {sku} already exists.",
}

PRICE_LISTS: Final[dict[str, str]] = {
    "not_found": "Price list not found.",
    "currency_has_lines": "This list has prices in {currency}. Clone it into the new currency instead.",
    "activate_empty": "Add at least one line before activating this price list.",
    "rate_required": "Give the exchange rate from {source} to {target} to convert the prices.",
    "rate_not_needed": "The currency doesn't change; leave out the exchange rate.",
    "buyer_unknown": "Some buyers aren't parties in this workspace.",
    "buyer_archived": "Some buyers are archived. Restore them or remove them from the list.",
    "product_unknown": "Some products aren't in this workspace.",
    "product_archived": "Some products are archived. Restore them or remove their lines.",
    "packing_unknown": "Some packings don't belong to their line's product.",
    "line_duplicate": "Two lines have the same product, packing and unit.",
    "unit_not_convertible": "{unit} doesn't convert to {sku}'s unit {base}.",
    "price_negative": "The change would make {count} price(s) negative.",
    "nothing_matched": "No lines match this filter.",
    "product_archived_lookup": "This product is archived. Restore it to price it.",
    "explain_match": "{ref} {name} ({scope_label}, {currency}{incoterm}, valid {validity}): {price} per {unit}{break_text}.",
    "explain_break": " from {quantity} {unit}",
    "explain_none": "No active price list prices this product for this buyer, date and quantity.",
    "validity_open": "open-ended",
}

PRICE_LIST_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "active": "Active",
    "inactive": "Inactive",
}

PRICE_SCOPE_LABELS: Final[dict[str, str]] = {
    "buyer": "buyer's own list",
    "country": "list for the buyer's country",
    "general": "general list",
}

PRICE_CANDIDATE_LABELS: Final[dict[str, str]] = {
    "matched": "Used for this price",
    "outranked": "Applies, but a more specific or more recent list wins",
    "not_active": "List isn't active",
    "not_valid_on_date": "List isn't valid on this date",
    "buyer_not_covered": "List is for other buyers or countries",
    "currency_mismatch": "List is in another currency",
    "incoterm_mismatch": "List is on another Incoterm",
    "packing_mismatch": "Line is for another packing",
    "unit_not_convertible": "Line's unit doesn't convert to the asked unit",
    "below_moq": "Quantity is below the line's minimum order",
}

EXPORT_POLICY_LABELS: Final[dict[str, str]] = {
    "free": "Free",
    "restricted": "Restricted (licence needed)",
    "prohibited": "Prohibited",
    "ste": "Only through a State Trading Enterprise",
}

PRODUCT_GROUP_LABELS: Final[dict[str, str]] = {
    "dg": "Dangerous goods",
    "not_dg": "Not dangerous goods",
    "none": "Not set",
}


# Commercial module: status labels for boards and messages for refused actions.
ORDER_STATUS_LABELS: Final[dict[str, str]] = {
    "new": "New",
    "analysing": "Analysing",
    "quoted": "Quoted",
    "won": "Won",
    "lost": "Lost",
    "cancelled": "Cancelled",
    "draft": "Draft",
    "sent": "Sent",
    "accepted": "Accepted",
    "rejected": "Rejected",
    "expired": "Expired",
    "superseded": "Superseded",
    "pi_issued": "PI issued",
    "confirmed": "Confirmed",
    "partially_shipped": "Partially shipped",
    "shipped": "Shipped",
    "closed": "Closed",
    "issued": "Issued",
    "acknowledged": "Acknowledged",
    "in_production": "In production",
    "ready": "Ready",
    "dispatched": "Dispatched",
}

ORDERS: Final[dict[str, str]] = {
    "no_customer": "No customer",
    "no_supplier": "No supplier",
    "requirement_not_found": "Requirement not found.",
    "quotation_not_found": "Quotation not found.",
    "sales_order_not_found": "Sales order not found.",
    "purchase_order_not_found": "Purchase order not found.",
    "customer_not_found": "Choose an existing customer.",
    "supplier_not_found": "Choose an existing supplier.",
    "product_not_found": "One of the products doesn't exist.",
    "not_a_customer": "{name} isn't set up as a customer.",
    "not_a_supplier": "{name} isn't set up as a supplier.",
    "bad_transition": "A {kind} can't move from {current} to {target}.",
    "reason_required": "Give a reason.",
    "not_editable": "This {kind} can't be changed once it is {status}.",
    "needs_customer": "Link the requirement to a customer before drafting a quotation.",
    "needs_lines": "Add at least one line first.",
    "pricing_incomplete": "Finish the pricing before sending. Still missing: {missing}.",
    "quotation_expired": "This quotation expired on {date}. Revise it before accepting.",
    "lines_need_products": "Match every line to a product before accepting.",
    "revise_from": "Only a sent, rejected or expired quotation can be revised.",
    "no_lines_for_purchase": "No lines are ready for purchase orders. Give each line a supplier and a cost.",
    "lines_need_costs": "Add a supplier cost to every line that has a supplier.",
    "advance_both": "Give the advance as a percentage or an amount, not both.",
    "advance_too_large": "The advance can't be more than the order total.",
    "pi_needs_lines": "Add priced lines before issuing a proforma invoice.",
    "pi_already_issued": "Proforma invoice {number} is already issued.",
    "delivery_window": "The delivery window must end on or after it starts.",
    "quantity_needs_unit": "Give the quantity and its unit together.",
    "quantity_missing": "Add the quantity and unit to line {lines} before drafting a quotation.",
    "use_action": "Use {action} to do that.",
    "price_list_needs_ref": (
        "A price from a price list needs the price and the lookup's source reference."
    ),
    "purchase_needs_confirmed": "Confirm the sales order before ordering from suppliers.",
    "missing_price": "the price on line {n}",
    "missing_freight": "freight",
    "missing_insurance": "insurance",
    "expiry_needs_date": "Set how long the quotation is valid before sending it.",
    "validity_past": "The validity date has already passed. Choose a later date.",
}

# Cost sheets and the Incoterm ladder (app/services/costing.py, ADR 0086).
COSTING: Final[dict[str, str]] = {
    "not_finite": "Enter a real number.",
    "no_lines": "Add at least one line to cost.",
    "too_many": "A cost sheet can have up to 200 lines, 100 cost elements and 20 incentives.",
    "unknown_currency": "{currency} isn't a currency we can cost in. Use an ISO 4217 code like USD.",
    "quantity_not_positive": "Quantities must be more than zero.",
    "negative_amount": "Costs can't be negative.",
    "target_not_positive": "A target price must be more than zero.",
    "margin_out_of_range": "The margin must be more than -100% and less than 100%.",
    "margin_required": "Give a target margin, or a target price on every line.",
    "target_incoterm_required": "Say which Incoterm the target prices are for.",
    "duplicate_element": "{code} appears twice. Combine the amounts into one element.",
    "element_line_unknown": "There is no line {line} on this cost sheet.",
    "stage_only_other": "Only an 'other' cost can say where it arises.",
    "percent_not_allowed": "{code} can't be a percentage. Enter an amount.",
    "percent_needs_rate": "Give {code} as a percentage (rate) only.",
    "percent_out_of_range": "Percentages must be at least 0 and less than 100.",
    "amount_needs_amount": "Give {code} as an amount only.",
    "amount_too_large": "That amount is too large.",
    "per_unit_mixed_units": "The lines use different units, so {code} per unit must name its line.",
    "cover_only_insurance": "Only a percentage insurance element has a cover.",
    "cover_out_of_range": "Insurance cover must be between 100% and 200% of the price.",
    "duplicate_incentive": "{code} appears twice.",
    "fx_rate_not_positive": "The {base}/{quote} rate must be more than zero.",
    "fx_rate_missing": "Add an exchange rate from {currency} to {to}, or record one under FX rates.",
    "percentages_too_high": "The margin and percentages leave nothing to cover the costs at {incoterm}.",
    "incentive_unknown": "{code} isn't an export incentive of your country pack.",
    "incentive_needs_export": "Export incentives apply to export quotations only.",
    "sheet_lines": "Cost each line of the quotation at most once, by its line id.",
    "sheet_line_unknown": "Line {line} isn't on this quotation.",
    "apply_needs_draft": "Only a draft quotation takes prices from its cost sheet.",
    # Rates from country-pack data (ADR 0138).
    "incentive_rate_or_lines": "{code} takes one rate on the total or a rate per line, not both.",
    "incentive_line_unknown": "{code} names line {line}, which isn't on this cost sheet.",
    "incentive_cap_currency": "A cap on {code} needs its amount and its currency together.",
    "incentive_manual_needs_rate": "Enter the rate of {code}, or take it from your country pack.",
    "incentive_pack_no_rate": "{code} comes from your country pack: don't type a rate for it.",
    "incentive_pack_no_data": "Your country pack has no {code} rates to take.",
}

# Why a pack rate was or wasn't applied to a cost-sheet line (ADR 0138).
INCENTIVE_RATE_STATUS: Final[dict[str, str]] = {
    "applied": "Applied",
    "unverified": "Not applied: the rate still has to be confirmed against its source",
    "no_code": "No export tariff code on this product for your country",
    "no_rate": "No rate in force for this code, date and destination",
    "cap_unit": "Not applied: the rate's cap is per a unit this line can't be converted to",
    "fx_missing": "Not applied: no exchange rate for the cap's currency",
}

# Where a quotation line's cost came from when a cost sheet set it.
COSTING_REF: Final = "Cost sheet"

COST_ELEMENT_LABELS: Final[dict[str, str]] = {
    "goods": "Goods",
    "packing": "Packing and marking",
    "inland_origin": "Inland freight to port",
    "export_clearance": "Export clearance",
    "origin_terminal": "Origin terminal and loading",
    "main_freight": "Main freight",
    "insurance": "Cargo insurance",
    "destination_terminal": "Destination terminal",
    "inland_destination": "Delivery to the named place",
    "unloading": "Unloading at destination",
    "import_clearance": "Import clearance",
    "duties_taxes": "Import duties and taxes",
    "finance": "Finance cost",
    "commission": "Commission",
    "bank_charges": "Bank charges",
    "other": "Other cost",
}

# Sales (C1): pipeline, archive, margin approvals, buyer responses, amendments, line cancellation,
# fulfilment (ADRs 0087-0089).
SALES: Final[dict[str, str]] = {
    "not_a_draft": "Only a draft {kind} can be archived. Cancel it instead, with a reason.",
    "from_quotation": (
        "This {kind} came from an accepted quotation. Cancel it instead, with a reason."
    ),
    "requirement_not_new": (
        "Only an enquiry that hasn't been quoted can be archived. Mark it lost or cancel it instead."
    ),
    "archived": "This record is archived. Restore it first.",
    "below_margin_floor": (
        "The margin of {margin}% is below the workspace floor of {floor}%. "
        "Ask an approver to approve it first."
    ),
    "margin_not_below_floor": "This quotation's margin isn't below the floor; no approval is needed.",
    "margin_unknown": "Add a cost to every line so the margin can be checked.",
    "margin_not_requested": "Request the approval before deciding on it.",
    "margin_already": "This margin is already {status}.",
    "margin_status": "Margin approval applies to draft and sent quotations only.",
    "margin_self": "Someone other than the person who prepared or requested it must approve.",
    "margin_no_limit": "Your role has no approval limit. Ask an owner or set limits in Settings.",
    "margin_over_limit": "This quotation ({amount}) is above your approval limit ({limit}).",
    "margin_needs_rate": "Record a {base}/{quote} exchange rate to compare with your approval limit.",
    "margin_cannot_decide": "Your role can't approve margins.",
    "margin_request_summary": "Margin approval for quotation {ref} r{revision}",
    "counter_offer_ref": "Buyer's counter-offer on {ref}",
    "response_needs_sent": "Record a buyer's response on a sent quotation.",
    "response_lines": "Answer each quotation line at most once.",
    "response_line_unknown": "Line {line} isn't on this quotation.",
    "response_counter_needs": "A counter-offer needs a price or a quantity.",
    "response_counter_only": "Only a counter-offer carries a price or quantity.",
    "response_not_found": "That buyer response isn't on this quotation.",
    "amend_status": "Only an open sales order can be amended.",
    "amend_nothing": "Nothing to amend: the order already says that.",
    "amend_line_unknown": "Line {line} isn't on this sales order.",
    "amend_line_twice": "Line {line} appears twice.",
    "amend_line_in_use": "Line {line} is on a shipment or purchase order and can't be removed.",
    "amend_qty_below": "Line {line} can't go below {qty} {unit} (shipped, allocated or cancelled).",
    "amend_product_in_use": "Line {line} is on a shipment or purchase order; its product can't change.",
    "cancel_status": "Lines can be cancelled on open orders only.",
    "line_not_found": "That line isn't on this sales order.",
    "nothing_to_cancel": "Nothing is left to cancel on line {line}.",
    "cancel_too_much": "Only {qty} {unit} of line {line} is open to cancel.",
    "unit_mismatch": "Shipment quantities in {unit} can't be converted to {expected}.",
    "ack_status": "Record the acknowledgement on an issued purchase order.",
    "revision_moved_on": (
        "The quotation moved on since this revision was archived. Revise the latest one instead."
    ),
    "lines_reordered": "Its order lines are on another purchase order now.",
    "pi_document_failed": "The proforma invoice number is issued, but its document couldn't be drafted.",
}

PIPELINE_LABELS: Final[dict[str, str]] = {
    "requirement": "Enquiries",
    "quotation": "Quotations",
    "sales_order": "Sales orders",
}

RESPONSE_LABELS: Final[dict[str, str]] = {
    "accepted": "Accepted",
    "rejected": "Rejected",
    "counter": "Counter-offer",
    "countered": "Counter-offer",
    "mixed": "Mixed",
}

MARGIN_APPROVAL_LABELS: Final[dict[str, str]] = {
    "requested": "Approval requested",
    "approved": "Approved",
    "rejected": "Rejected",
}


# Status tracks (ADR 0071): the track names, each track's states, the board phases.
TRACK_LABELS: Final[dict[str, str]] = {
    "ops": "Operations",
    "documents": "Documents",
    "money": "Money",
    "regulatory": "Regulatory",
    "shipment": "Shipment",
}

TRACK_STATE_LABELS: Final[dict[str, dict[str, str]]] = {
    "ops": {
        "planning": "Planning",
        "booked": "Booked",
        "cargo_ready": "Cargo ready",
        "gated_in": "Gated in",
        "sailed": "Sailed",
        "arrived": "Arrived",
        "delivered": "Delivered",
    },
    "documents": {
        "not_started": "Not started",
        "in_progress": "In progress",
        "approved": "Approved",
        "released": "Released",
    },
    "money": {
        "not_invoiced": "Not invoiced",
        "invoiced": "Invoiced",
        "partly_paid": "Partly paid",
        "paid": "Paid",
        "realised": "Realised",
    },
    "regulatory": {
        "not_started": "Not started",
        "filed": "Declaration filed",
        "cleared": "Cleared",
        "post_shipment": "Post-shipment pending",
        "complete": "Complete",
        "not_applicable": "Not applicable",
    },
    "shipment": {
        "open": "Open",
        "on_hold": "On hold",
        "closed": "Closed",
        "cancelled": "Cancelled",
    },
}

PHASE_LABELS: Final[dict[str, str]] = {
    "planning": "Planning",
    "pre_shipment": "Pre-shipment",
    "in_transit": "In transit",
    "post_shipment": "Post-shipment",
    "ready_to_close": "Ready to close",
    "on_hold": "On hold",
    "closed": "Closed",
    "cancelled": "Cancelled",
}

TRACK_SOURCE_LABELS: Final[dict[str, str]] = {
    "manual": "Changed by a person",
    "derived": "Updated from recorded facts",
    "opening_balance": "Opening balance (imported)",
}


def track_state_label(track: str, state: str) -> str:
    return TRACK_STATE_LABELS.get(track, {}).get(state, state)


RISK_LABELS: Final[dict[str, str]] = {
    "blocking": "Blocking",
    "watch": "Watch",
    "on_track": "On track",
}

CUTOFF_LABELS: Final[dict[str, str]] = {
    "si": "SI cut-off",
    "vgm": "VGM cut-off",
    "dg": "DG cut-off",
    "cy": "Gate-in cut-off",
    "doc": "Documents cut-off",
}

MILESTONE_LABELS: Final[dict[str, str]] = {
    "CARGO_READY": "Cargo ready",
    "EMPTY_PICKUP": "Empty container picked up",
    "STUFFED": "Container stuffed",
    "SI_SUBMITTED": "Shipping instructions sent",
    "VGM_SUBMITTED": "VGM submitted",
    "DG_SUBMITTED": "DG declaration submitted",
    "DOCS_SUBMITTED": "Documents submitted",
    "GATE_IN": "Gated in at port",
    "CUSTOMS_CLEARED": "Cleared by customs",
    "LOADED": "Loaded on vessel",
    "SAILED": "Sailed",
    "TRANSHIPMENT": "Transhipment",
    "ARRIVED": "Arrived",
    "DISCHARGED": "Discharged",
    "IMPORT_CLEARED": "Cleared for import",
    "DELIVERED": "Delivered",
    "DOCS_TO_BANK": "Documents sent to bank",
    "PAYMENT_RECEIVED": "Payment received",
}

CALENDAR_LABELS: Final[dict[str, str]] = {
    "sailing": "Sails",
    "arrival": "Arrives",
    "task_due": "Task due",
}

# Activity lines for shipment domain events, keyed by event type.
SHIPMENT_EVENTS: Final[dict[str, str]] = {
    "shipment.created": "Shipment created",
    "shipment.updated": "Shipment details updated",
    "shipment.track_changed": "Status changed",
    "shipment.opening_balance": "Opening balance recorded",
    "shipment.status_changed": "Shipment status changed",
    "shipment.tracks_updated": "Status updated from recorded facts",
    "shipment.line_added": "Cargo line added",
    "shipment.line_updated": "Cargo line updated",
    "shipment.line_removed": "Cargo line removed",
    "shipment.booking_recorded": "Booking added",
    "shipment.booking_confirmed": "Booking confirmed",
    "shipment.booking_updated": "Booking updated",
    "shipment.cutoff_changed": "Cut-off changed",
    "shipment.milestone_recorded": "Milestone recorded",
    "shipment.container_added": "Container added",
    "shipment.container_updated": "Container updated",
    "shipment.container_content_added": "Cargo packed into a container",
    "shipment.task_added": "Task added",
    "shipment.task_updated": "Task updated",
    "shipment.risk_changed": "Risk changed",
    "shipment.risk_signals_updated": "Checks and payments updated",
    "shipment.cutoff_reminder": "Cut-off reminder",
    "shipment.requirements_changed": "Required documents updated",
    "shipment.requirement_waived": "Required document waived",
    "shipment.requirement_unwaived": "Waiver withdrawn",
    "shipment.schedule_changed": "Sailing schedule changed",
    # Shipment execution (C2, ADRs 0090-0093)
    "shipment.booking_rolled_over": "Booking rolled to another sailing",
    "shipment.booking_cancelled": "Booking cancelled",
    "shipment.container_archived": "Container removed",
    "shipment.container_content_updated": "Container cargo changed",
    "shipment.container_content_removed": "Cargo taken out of a container",
    "shipment.milestone_updated": "Milestone changed",
    "shipment.milestone_removed": "Milestone removed",
    "shipment.requirement_added": "Required document added",
    "shipment.requirement_updated": "Required document updated",
    "shipment.vgm_declared": "VGM declared",
    "shipment.packing_list_saved": "Packing list saved",
    "shipment.packing_list_finalized": "Packing list finalized",
    "shipment.transport_document_recorded": "Transport document draft recorded",
    "shipment.transport_document_updated": "Transport document updated",
    "shipment.transport_document_draft_approved": "Transport document draft approved",
    "shipment.transport_document_issued": "Transport document issued",
    "shipment.transport_document_released": "Transport document released",
}

SHIPMENT: Final[dict[str, str]] = {
    "not_found": "Shipment not found.",
    "line_not_found": "Cargo line not found.",
    "booking_not_found": "Booking not found.",
    "container_not_found": "Container not found.",
    "task_not_found": "Task not found.",
    "party_not_found": "We couldn't find that party in your workspace.",
    "product_not_found": "We couldn't find that product in your workspace.",
    "user_not_found": "That person isn't a member of your workspace.",
    "reason_required": "Give a reason for putting this shipment on hold or cancelling it.",
    "reason_required_track": "Give a reason for moving this status back or marking it not"
    " applicable.",
    "on_hold": "This shipment is on hold. Resume it before moving its status tracks.",
    "same_state": "This status is already {state}.",
    "closed": "This shipment is closed or cancelled and can't be changed.",
    "currency_mismatch": "All cargo lines on a shipment must use the same currency.",
    "line_has_contents": "This cargo line is packed in a container. Remove it from the container first.",
    "booking_cancelled": "This booking is cancelled or rejected and can't be confirmed.",
    "window_too_long": "Pick a window of at most 180 days.",
    "window_order": "The end of the window must be after its start.",
    "bad_week": "Give the week as YYYY-Www, like 2026-W49.",
    "view_not_found": "Saved view not found.",
    "team_view_permission": "Only workspace admins can change team views.",
    "group_customer_unknown": "Unknown customer",
    "requirement_not_found": "This shipment doesn't need that document.",
    "waive_reason": "Give a reason for waiving this document.",
    "port_unknown": "We don't know the port {code}. Check the UN/LOCODE (for example INNSA).",
    "sales_order_not_found": "We couldn't find that sales order in your workspace.",
    "lc_not_found": "We couldn't find that letter of credit in your workspace.",
    "from_order_status": "Only a confirmed or partly shipped sales order can be shipped.",
    "from_order_payment": "Set the sales order's payment method before creating its shipment.",
    "from_order_incoterm": "Set the sales order's Incoterm before creating its shipment.",
}

RISK_REASONS: Final[dict[str, str]] = {
    "blocking_discrepancies": "{count} blocking document mismatch(es) open",
    "payment_overdue": "Payment is overdue",
    "cutoff_passed": "{label} passed without being done",
    "cutoff_imminent": "{label} in {hours} h",
    "cutoff_soon": "{label} in {hours} h",
    "no_booking_near_etd": "No confirmed booking and ETD is in {days} day(s)",
    "no_booking_etd_passed": "No confirmed booking and the planned ETD has passed",
    "overdue_tasks": "{count} overdue task(s)",
    "eta_delayed": "Arrival is {hours} h later than first planned",
}

REQUIRED_DOC_STATUS_LABELS: Final[dict[str, str]] = {
    "missing": "Missing",
    "received": "Received",
    "in_review": "In review",
    "approved": "Approved",
    "waived": "Waived",
}

REMINDERS: Final[dict[str, str]] = {
    "task_title": "{label} for {ref} in {hours} h",
    "task_detail": "{label} is at {at} UTC. Make sure it is done in time.",
}

# ---------------------------------------------------------------- shipment execution (C2)

EXECUTION: Final[dict[str, str]] = {
    "content_not_found": "We couldn't find that cargo in the container.",
    "milestone_not_found": "Milestone not found.",
    "container_archived": "This container was removed from the shipment. Add it again instead.",
    "container_has_dependents": "This container still holds cargo, packing-list packages or a"
    " VGM declaration. Take them out first.",
    "over_allocated": "Line {line} has {available} {what} left to put in containers; this would"
    " put {allocated} in.",
    "booking_not_current": "Only the shipment's current booking can be rolled over.",
    "booking_dead": "This booking is cancelled, rejected or completed.",
    "already_sailed": "The cargo has sailed: it can't be rolled over any more.",
    "rollover_unchanged": "Give a different vessel, voyage or ETD for the roll-over.",
    "booking_already_cancelled": "This booking is already cancelled.",
    "line_has_packages": "This cargo line is on the packing list. Take it off the packing list"
    " first.",
    "milestone_actual_future": "An actual time can't be in the future.",
    "milestone_needs_time": "A milestone needs a planned or an actual time.",
    "requirement_exists": "This shipment already needs that document. Change its owner or due"
    " date instead.",
    "requirement_rule_fields": "The rules decide this document's name, level, stage and provider;"
    " only owner, due date and note can change.",
    "vgm_no_number": "Give the container its number before declaring its VGM.",
    "vgm_per_container": "VGM is declared per container on this shipment: use the container's"
    " VGM action.",
    "packing_list_final": "The packing list is final. Give a reason to revise it.",
    "packing_list_empty": "Add the packages before finalizing the packing list.",
    "packing_list_inconsistent": "The packing list doesn't agree with the cargo lines or the"
    " containers yet.",
    "packing_list_not_found": "This shipment has no packing list yet.",
    "package_line_not_found": "A package row names a cargo line that isn't on this shipment.",
    "package_container_not_found": "A package row names a container that isn't on this shipment.",
    "packing_without_product": "A package row takes a product packing, but its cargo line has no"
    " product.",
    "packing_not_of_product": "That packing isn't one of the cargo line's product's packings.",
    "packing_archived": "That product packing is archived. Choose another or give the figures.",
    "transport_document_not_found": "Transport document not found.",
    "transport_document_issued": "The transport document is issued: only its notes and issued"
    " copy can change.",
    "transport_document_transition": "A transport document can't go from {from_} to {to}.",
    "transport_document_number": "Give the transport document's number to issue it.",
    "transport_document_number_taken": "This shipment already has a {type} with number {number}.",
    "document_not_on_shipment": "That document isn't one of this shipment's documents.",
    "buyer_rule_exists": "This customer already has a rule for that document. Change it instead.",
    "buyer_rule_not_found": "Document rule not found.",
    "buyer_rule_customer_only": "Document rules are kept for customers (parties with the"
    " customer role).",
}

PACKING_CHECKS: Final[dict[str, str]] = {
    "no_packages": "No packages on the packing list yet.",
    "line_not_packed": "Line {line} has no packages on the packing list.",
    "line_packages": "Line {line}: {packed} packages on the packing list, {expected} on the cargo"
    " line.",
    "line_weight": "Line {line}: {kind} weight {packed} kg on the packing list, {expected} kg on"
    " the cargo line.",
    "line_quantity": "Line {line}: the packages hold {packed} {unit}, the cargo line says"
    " {expected} {unit}.",
    "unallocated": "{count} package row(s) aren't in a container, but the containers are packed.",
    "container_contents": "Container {container}, line {line}: {packed} packages on the packing"
    " list, {stuffed} stuffed.",
    "container_unnumbered": "(no number yet)",
    "gap": "Package numbers missing: {missing}.",
    "override": "Declared {total} {declared} instead of the computed {computed}.",
}

TRANSPORT_DOCUMENT_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft received",
    "draft_approved": "Draft approved",
    "issued": "Issued",
    "released": "Released",
}

DEADLINE_LABELS: Final[dict[str, str]] = {
    "document_due": "{name} due",
    "sailing": "Sails",
    "arrival": "Arrives",
    "invoice_due": "Invoice {ref} due",
    "realisation_due": "Realisation due",
    "task_due": "{title}",
}

SHIPPING_INSTRUCTIONS: Final[dict[str, str]] = {
    "no_forwarder": "Choose the shipment's forwarder first (or the booking's).",
    "no_contact": "The forwarder has no contact with {channel}. Add one to the party first.",
    "not_drafted": "Draft the shipping instructions first (documents: SI).",
    "wrong_document": "Attach this shipment's current shipping instructions.",
    "subject": "Shipping instructions {ref}{booking}",
    "body": "Dear {name},\n\nPlease find attached our shipping instructions for {ref}{booking}."
    " Kindly confirm and send us the draft bill of lading.\n\nThank you.",
}

BUYER_RULES: Final[dict[str, str]] = {
    "rule_name": "Required by the customer",
    "source": "Customer document requirements",
    "sets": "{originals} original(s), {copies} copy(ies)",
    "legalised": "legalised: {how}",
    "wording": "wording: {text}",
    "labelling": "labelling: {text}",
}

LEGALISATION_LABELS: Final[dict[str, str]] = {
    "none": "Not legalised",
    "chamber_of_commerce": "Chamber of commerce",
    "apostille": "Apostille",
    "embassy": "Embassy",
    "consulate": "Consulate",
    "notary": "Notary",
}

ROLLOVER: Final[dict[str, str]] = {
    "remark": "Rolled to {vessel} {voyage}: {reason}",
}


def illegal_transition(track: str, from_state: str, to_state: str) -> str:
    name = TRACK_LABELS.get(track, track)
    return (
        f"{name} can't move from {track_state_label(track, from_state)}"
        f" to {track_state_label(track, to_state)}."
    )


_REQUIREMENT_LABELS: Final[dict[str, str]] = {
    "cargo_lines": "at least one cargo line",
    "confirmed_booking": "a confirmed booking",
    "reason": "a reason",
    "invoice": "an invoice for this shipment",
    "payment": "a payment matched to its invoices",
    "invoices_paid": "every invoice paid",
    "realisation": "the realisation of every payment recorded",
    "incentive_claims": "its incentive claims settled",
    "realisation_certificate": "the realisation certificate of every payment recorded",
}


def requirement_label(code: str) -> str:
    if code.startswith("document:"):
        doc = code.split(":", 1)[1]
        return f"the {DOCUMENT_TYPES.get(doc, doc)} approved or waived"
    if code.startswith("milestone:"):
        milestone = code.split(":", 1)[1]
        return f'the milestone "{MILESTONE_LABELS.get(milestone, milestone)}"'
    if code.startswith("track:"):
        _, track, state = [*code.split(":", 2), "", ""][:3]
        name = TRACK_LABELS.get(track, track)
        if state == "complete":
            return f"{name} complete"
        return f"{name} at {track_state_label(track, state)} or later"
    if code.startswith("facts:"):
        _, track, state = [*code.split(":", 2), "", ""][:3]
        return (
            f"the recorded facts corrected first (they show"
            f" {TRACK_LABELS.get(track, track)} at {track_state_label(track, state)})"
        )
    return _REQUIREMENT_LABELS.get(code, code)


def guard_failed(track: str, to_state: str, missing: tuple[str, ...]) -> str:
    needs = ", ".join(requirement_label(m) for m in missing)
    name = TRACK_LABELS.get(track, track)
    return f"To move {name} to {track_state_label(track, to_state)} this shipment needs {needs}."


# ---------------------------------------------------------------- rule packs and document checks

DOCUMENT_TYPES: Final[dict[str, str]] = {
    "PI": "Proforma invoice",
    "CI": "Commercial invoice",
    "PL": "Packing list",
    "SI": "Shipping instructions",
    "VGM": "Verified gross mass declaration",
    "LC_COVER": "Bank covering letter (LC presentation or collection)",
    "QUOTATION": "Quotation",
    "SUPPLIER_PO": "Purchase order to supplier",
    "BKG": "Booking confirmation",
    "BL_DRAFT": "Bill of lading (draft)",
    "BL": "Bill of lading",
    "AWB": "Air waybill",
    "CMR": "Road consignment note (CMR)",
    "CIM": "Rail consignment note (CIM)",
    "COO": "Certificate of origin (non-preferential)",
    "COO_PREF": "Certificate or statement of origin (preferential)",
    "HEALTH": "Health certificate",
    "PHYTO": "Phytosanitary certificate",
    "FUMIG": "Fumigation / ISPM 15 treatment certificate",
    "NWPD": "Non-wood packing declaration",
    "DGD": "Dangerous goods declaration",
    "SDS": "Safety data sheet",
    "COA": "Certificate of analysis",
    "INS": "Insurance certificate",
    "INSP": "Inspection certificate",
    "DRAFT": "Bill of exchange (draft)",
    "BC": "Beneficiary certificate",
    "EXPORT_DECL": "Export customs declaration",
    "IMPORT_DECL": "Import customs declaration",
    "ENS": "Entry summary declaration (ICS2)",
    "ISF": "Importer security filing (10+2)",
    "REACH_CONF": "REACH registration confirmation",
    "API_WC": "Written confirmation for active substances",
    "GMP_CERT": "GMP certificate",
    "ORGANIC_COI": "Organic certificate of inspection",
    "HALAL": "Halal certificate",
    "KC_CERT": "KC safety confirmation",
    "MILL_CERT": "Mill test certificate (melt and pour)",
    "SHIPPING_ADVICE": "Shipment advice",
    "OTHER": "Other document",
}

SOURCE_LABELS: Final[dict[str, str]] = {
    "MASTER": "master data",
    "BOOKING": "booking",
    "LC": "letter of credit",
    "PRESENTATION": "presentation",
    "CI": "invoice",
    "PI": "proforma invoice",
    "PL": "packing list",
    "SI": "shipping instructions",
    "VGM": "VGM declaration",
    "BL_DRAFT": "BL draft",
    "BL": "bill of lading",
    "AWB": "air waybill",
    "COO": "certificate of origin",
    "COO_PREF": "preferential origin certificate",
    "INS": "insurance certificate",
    "DGD": "DG declaration",
    "SDS": "safety data sheet",
    "EXPORT_DECL": "export declaration",
    "IMPORT_DECL": "import declaration",
    "ECTN": "cargo tracking note",
}

FIELD_LABELS: Final[dict[str, str]] = {
    "shipper.name": "shipper",
    "shipper.address": "shipper address",
    "consignee.text": "consignee",
    "notify.text": "notify party",
    "invoice.number": "invoice number",
    "invoice.date": "invoice date",
    "invoice.amount": "invoice amount",
    "invoice.amount_due": "amount due after the advance",
    "invoice.currency": "currency",
    "goods.description": "goods description",
    "goods.hs_code": "HS code",
    "goods.quantity": "quantity",
    "goods.packages_count": "number of packages",
    "goods.net_weight_kg": "net weight (kg)",
    "goods.gross_weight_kg": "gross weight (kg)",
    "goods.volume_cbm": "volume (cbm)",
    "goods.marks": "marks and numbers",
    "goods.origin_country": "country of origin",
    "container.numbers": "container numbers",
    "container.seals": "seal numbers",
    "container.equipment": "equipment",
    "transport.vessel": "vessel",
    "transport.voyage": "voyage",
    "transport.pol": "port of loading",
    "transport.pod": "port of discharge",
    "transport.etd": "departure date",
    "transport.eta": "arrival date",
    "transport.shipped_on_board_date": "on-board date",
    "transport.bl_number": "BL number",
    "transport.freight_terms": "freight terms",
    "transport.clean": "clean on board status",
    "transport.transhipment": "transhipment",
    "shipment.partial": "partial shipment",
    "lc.number": "LC number",
    "dg.un_number": "UN number",
    "dg.class": "IMO class",
    "dg.packing_group": "packing group",
    "incoterm": "Incoterm",
    "presentation.date": "presentation date",
}

RULES: Final[dict[str, str]] = {
    "always": "applies to every shipment in this pack",
    "trade_direction": "trade direction is {value}",
    "origin_country": "origin is {value}",
    "origin_region": "origin {country} is in {value}",
    "destination_country": "destination is {value}",
    "destination_region": "destination {country} is in {value}",
    "hs_prefix": "HS {code} is within {value}",
    "product_category": "product category is {value}",
    "product_flag": "goods are flagged {value}",
    "product_flag_none": "goods are not flagged {value}",
    "packing_material": "packing includes {value}",
    "payment_method": "payment terms are {value}",
    "incoterm": "Incoterm is {value}",
    "transport_mode": "transport is by {value}",
    "lc_present": "a letter of credit is in place",
    "lc_absent": "no letter of credit",
    "preference_claimed": "a trade-agreement preference is claimed",
    "preference_not_claimed": "no trade-agreement preference is claimed",
    "starter_unverified": "Starter rule: confirm it with your customs broker before relying on it.",
}

RULE_PACKS: Final[dict[str, str]] = {
    "not_found": "Rule pack not found.",
    "code_taken": "A rule pack with this code already exists.",
    "nothing_to_publish": "There is no draft to publish. Edit the pack first.",
    "published_immutable": "A published version can't be changed. Edit the pack to start a new draft.",
    "duplicate_rule_key": "Two rules use the same key: {key}.",
    "dependency_cycle": "Document dependencies form a loop: {cycle}.",
    "self_dependency": "A document can't depend on itself: {code}.",
    "archived": "This rule pack is archived.",
    "suggestion_not_found": "Rule suggestion not found.",
    "suggestion_decided": "This suggestion has already been decided.",
}

CHECKS: Final[dict[str, str]] = {
    "mismatch": "{subject} shows {field} {subject_value}; {reference} shows {reference_value}.",
    "fix_should_be": "{subject}: {field} {subject_value} should be {reference_value} as per {reference}.",
    "numeric_mismatch": (
        "{subject} shows {field} {subject_value}; {reference} shows {reference_value} "
        "(difference {difference}, allowed {allowed})."
    ),
    "set_mismatch": "{subject} {field} don't match {reference}: {detail}.",
    "set_missing": "missing {values}",
    "set_extra": "not in {reference}: {values}",
    "fix_set": "{subject}: {field} should be {reference_value} as per {reference}.",
    "missing_value": "{subject} has no {field}.",
    "fix_add_value": "{subject}: add the {field}.",
    "fix_add_value_as": "{subject}: add the {field} {reference_value} as per {reference}.",
    "fuzzy_mismatch": "{subject} {field} reads differently from {reference} ({similarity}% similar).",
    "fix_review": "{subject}: check the {field} against {reference}.",
    "unreadable": "{subject} {field} {subject_value} couldn't be read as {kind}.",
    "fix_unreadable": "{subject}: confirm the {field}.",
    "date_order": "{subject} {field} {subject_value} must be {relation} {other_field} {other_value}.",
    "fix_date_order": "{subject}: correct the {field} or the {other_field}.",
    "not_gte": "{subject} {field} {subject_value} is less than {other_field} {other_value}.",
    "not_lte": "{subject} {field} {subject_value} is more than {other_field} {other_value}.",
    "fix_consistency": "{subject}: correct the {field} or the {other_field}.",
    "equipment_mismatch": "{subject} equipment {subject_value} doesn't match {reference} {reference_value}.",
    "count_mismatch": "{subject} lists {count} containers; {reference} has {expected}.",
    "fix_count": "{subject}: list all {expected} containers as per {reference}.",
    "lc_amount_over": (
        "{subject} amount {currency} {subject_value} is over the LC amount {currency} {lc_amount} "
        "plus {tolerance}% tolerance (maximum {currency} {maximum})."
    ),
    "fix_lc_amount": (
        "{subject}: the amount can't exceed {currency} {maximum} (LC 32B/39A); reduce it or ask "
        "the buyer to amend the LC."
    ),
    "lc_currency": "{subject} currency {subject_value} differs from the LC currency {lc_value} (32B).",
    "fix_lc_currency": "{subject}: invoice in {lc_value} as per the LC (32B).",
    "lc_late_shipment": (
        "{subject} on-board date {subject_value} is after the LC latest shipment date {lc_value} (44C)."
    ),
    "fix_lc_late_shipment": "Ship by {lc_value}, or ask the buyer to extend 44C by amendment.",
    "lc_port": "{subject} {field} {subject_value} doesn't match the LC {tag} {lc_value}.",
    "fix_lc_port": "{subject}: {field} should be {lc_value} as per the LC ({tag}).",
    "lc_presentation_late": (
        "Documents had to be presented by {deadline} ({days} days after shipment on "
        "{subject_value}, within expiry {expiry}); it is now {as_of}."
    ),
    "fix_lc_presentation": "Present the documents now and ask the bank whether the buyer will waive the late presentation.",
    "lc_expired": "The LC expired on {lc_value}; it is now {as_of}.",
    "fix_lc_expired": "Ask the buyer to extend the LC expiry (31D) by amendment.",
    "lc_not_clean": "{subject} shows a clause declaring a defective condition of the goods or packaging.",
    "fix_lc_not_clean": "Ask the carrier for a clean on-board bill of lading (UCP 600 Art. 27).",
    "lc_transhipment": "{subject} shows transhipment but the LC does not allow it (43T).",
    "fix_lc_transhipment": "Ship direct or ask the buyer to allow transhipment by amendment.",
    "lc_partial": "{subject} shows a partial shipment but the LC does not allow it (43P).",
    "fix_lc_partial": "Ship the full quantity in one shipment or ask the buyer to allow partial shipments.",
    "lc_goods": "{subject} goods description doesn't correspond with the LC (45A): missing {words}.",
    "fix_lc_goods": "{subject}: describe the goods as in the LC (45A): {lc_value}.",
    "lc_number": "{subject} LC number {subject_value} differs from the LC {lc_value} (20).",
    "fix_lc_number": "{subject}: the LC number should be {lc_value}.",
}

LETTERS_OF_CREDIT: Final[dict[str, str]] = {
    "not_found": "Letter of credit not found.",
    "number_taken": "A letter of credit with number {number} already exists.",
    "unreadable": "We couldn't read this MT700: {reason}",
    "amendment_not_found": "LC amendment not found.",
    "amendment_decided": "This amendment has already been decided.",
    "amendment_empty": "This amendment changes nothing we can apply.",
    "discrepancy_not_found": "Discrepancy not found.",
    "discrepancy_not_open": "Only open discrepancies can be accepted or dismissed.",
    "check_run_not_found": "Check run not found.",
}

INTEGRATIONS: Final[dict[str, str]] = {
    "gmail": "Gmail",
    "gmail_description": "Read and send email from a Google Workspace or Gmail mailbox.",
    "outlook": "Outlook",
    "outlook_description": "Read and send email from a Microsoft 365 or Outlook mailbox.",
    "whatsapp": "WhatsApp Business",
    "whatsapp_description": (
        "Receive messages sent or forwarded to your business number. WhatsApp can't read "
        "personal chats or groups: forward what matters to the business number."
    ),
    "not_configured": "This connection isn't available yet. Contact support to turn it on.",
    "not_connected": "Connect this app first.",
}

RISK: Final[dict[str, str]] = {
    "lookalike_domain": "Sender's address looks like a known contact's, but isn't",
    "bank_detail_change": "Asks to pay a new bank account",
    "urgency_pressure": "Pushes for urgent action",
    "risky_attachment": "Attachment could be harmful",
    "prompt_injection": "Tries to give instructions to the AI",
    "suspected_phishing": "Looks like a phishing attempt",
    "held": "Held for review: no automation will act on this until someone checks it",
}

INBOX: Final[dict[str, str]] = {
    "thread_not_found": "We couldn't find that conversation.",
    "message_not_found": "We couldn't find that message.",
    "body_missing": "The text of this message isn't available.",
    "link_target_missing": "We couldn't find that shipment or order in your workspace.",
}

IMPORTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that import.",
    "too_large": "This file is too large. Upload a file under {limit_mb} MB.",
    "too_many_rows": "This file has more than {limit} rows. Split it into smaller files.",
    "too_many_columns": "This file has more than {limit} columns.",
    "unsupported_type": "Upload an Excel (.xlsx) or CSV file.",
    "empty": "This file has no rows to import.",
    "unreadable": "We couldn't read this file. Save it as .xlsx or CSV and try again.",
    "already_done": "This import has already been completed.",
    "unknown_column": "Column {column} isn't in this file.",
    "field_not_allowed": "{field} can't be imported as part of {kind}.",
    "missing_required": "Map a column to {fields} before importing.",
    "mapped_summary": "Mapped {mapped} of {total} columns",
    "ambiguous_one": "'{header}' is ambiguous",
    "ambiguous_many": "{count} columns are ambiguous",
    "suggested_by_ai": "Suggested by AI",
    # Import wizard (ADR 0106, 0107).
    "missing_one_of": "Map a column to one of {fields} before importing.",
    "mapping_not_confirmed": "Confirm the column mapping first.",
    "row_not_found": "Row {row} isn't in this import.",
    "row_already_imported": "Row {row} has already been imported. Change the record itself.",
    "edit_field_not_allowed": "{field} isn't part of a {kind} import.",
    "in_file_row": "row {row} of this file",
    "validated_summary": "{valid} rows ready, {invalid} to fix, {duplicate} already exist",
    "completed_summary": "{created} imported, {invalid} to fix, {duplicate} already exist",
    "kind_forbidden": "Your role can't import {kind}.",
}

IMPORT_KIND_LABELS: Final[dict[str, str]] = {
    "parties": "parties",
    "products": "products",
    "contacts": "contacts",
    "price_lists": "price lists",
    "open_orders": "open orders",
    "open_shipments": "open shipments",
    "open_invoices": "open invoices",
    "open_realisations": "open realisation entries",
    "open_lcs": "open letters of credit",
}

# What each import column holds: the template header and the label of a row error's field.
# Every header is one the deterministic mapper recognises (tests/services/imports/test_kinds.py).
IMPORT_FIELD_LABELS: Final[dict[str, str]] = {
    "legal_name": "Company name",
    "display_name": "Short name",
    "roles": "Party type",
    "country": "Country",
    "tax_id": "Tax ID",
    "email": "Email",
    "website": "Website",
    "phone": "Phone",
    "whatsapp": "WhatsApp",
    "contact_name": "Contact person",
    "address_line1": "Address",
    "address_line2": "Address line 2",
    "city": "City",
    "region": "State or region",
    "postal_code": "Postal code",
    "default_currency": "Currency",
    "payment_terms_days": "Credit days",
    "notes": "Notes",
    "sku": "SKU",
    "name": "Product name",
    "description": "Description",
    "category": "Category",
    "hs_code": "HS code",
    "unit": "Unit",
    "net_weight_per_unit": "Net weight",
    "weight_unit": "Weight unit",
    "origin_country": "Country of origin",
    "default_packing": "Packing",
    "is_dg": "Dangerous goods",
    "title": "Job title",
    "is_primary": "Primary contact",
    "buyer": "Buyer",
    "buyer_tax_id": "Buyer tax ID",
    "currency": "Currency",
    "incoterm": "Incoterm",
    "incoterm_place": "Incoterm place",
    "price_list_name": "Price list",
    "valid_from": "Valid from",
    "valid_to": "Valid to",
    "countries": "Countries",
    "moq": "MOQ",
    "unit_price": "Unit price",
    "price_breaks": "Quantity breaks",
    "active": "Active",
    "order_number": "Order number",
    "customer_po_number": "Buyer PO number",
    "customer_po_date": "Buyer PO date",
    "pi_number": "PI number",
    "pi_date": "PI date",
    "payment_term": "Payment term",
    "payment_method": "Payment method",
    "latest_ship_date": "Latest shipment date",
    "quantity": "Quantity",
    "shipped_quantity": "Shipped quantity",
    "shipment_number": "Shipment number",
    "trade_direction": "Direction",
    "mode": "Mode",
    "pol": "Port of loading",
    "pod": "Port of discharge",
    "destination_country": "Destination country",
    "etd": "ETD",
    "eta": "ETA",
    "container_numbers": "Container numbers",
    "bl_number": "BL number",
    "ops_state": "Operations status",
    "documents_state": "Documents status",
    "money_state": "Money status",
    "regulatory_state": "Customs status",
    "invoice_number": "Invoice number",
    "invoice_date": "Invoice date",
    "due_date": "Due date",
    "invoice_amount": "Invoice amount",
    "outstanding_amount": "Outstanding amount",
    "fx_rate": "Exchange rate",
    "fx_rate_date": "Rate date",
    "realised_amount": "Realised amount",
    "realised_on": "Realised on",
    "payment_reference": "Payment reference",
    "realisation_stage": "Realisation stage",
    "stage_reference": "Stage reference",
    "stage_date": "Stage date",
    "declaration_number": "Export declaration number",
    "declaration_date": "Export declaration date",
    "lc_number": "LC number",
    "applicant": "Applicant",
    "issuing_bank": "Issuing bank",
    "lc_amount": "LC amount",
    "tolerance_plus": "Tolerance plus %",
    "tolerance_minus": "Tolerance minus %",
    "issue_date": "Issue date",
    "expiry_date": "Expiry date",
    "expiry_place": "Expiry place",
    "presentation_days": "Presentation days",
    "partial_shipments": "Partial shipments",
    "drawn_amount": "Drawn amount",
    "settled_amount": "Settled amount",
    "lc_status": "LC status",
    "ignore": "Don't import",
}

# Template notes ("What to enter"), per import kind and field.
IMPORT_FIELD_NOTES: Final[dict[str, dict[str, str]]] = {
    "parties": {
        "legal_name": "The registered name, as it appears on invoices.",
        "display_name": "A shorter name used on screens. Optional.",
        "roles": (
            "Customer, supplier, forwarder, CHA, bank, carrier, insurer, notify party or "
            "consignee. Separate several with commas; blank means other."
        ),
        "country": "The country's name or 2-letter code, like Germany or DE.",
        "tax_id": "VAT, GSTIN, EIN, TRN or another tax number. Its type is worked out from the country.",
        "email": "The main contact's email. Its domain helps match incoming mail to this party.",
        "website": "Optional.",
        "phone": "With the country code (+49 30 1234567), or a local number of the party's country.",
        "whatsapp": "A WhatsApp number, written like a phone number.",
        "contact_name": "The main contact. Becomes the party's primary contact.",
        "address_line1": "Street and number. The address is kept when the city is filled too.",
        "address_line2": "Optional.",
        "city": "The city of the address.",
        "region": "State, province or emirate. Optional.",
        "postal_code": "Optional.",
        "default_currency": "3-letter code, like USD or EUR.",
        "payment_terms_days": "Whole days of credit, 0 to 365.",
        "notes": "Anything else worth keeping. Optional.",
    },
    "products": {
        "sku": "Your item code. Must be unique; spaces become hyphens.",
        "name": "The product name used on quotations and invoices.",
        "description": "Optional.",
        "category": "Food, chemicals, textiles, engineering, pharma… Anything else becomes other.",
        "hs_code": "The tariff code, 4 to 12 digits (dots and spaces are fine). Keep leading zeros.",
        "unit": "Unit of sale: kg, pcs, MT, litre, box… or a UN/ECE code like KGM. Blank means pieces.",
        "net_weight_per_unit": "Net weight of one unit, a number like 25 or 0.5.",
        "weight_unit": "Unit of the net weight. Blank means kg.",
        "origin_country": "The country's name or 2-letter code.",
        "default_packing": "How it's usually packed, like 25 kg bags. Optional.",
        "is_dg": "Yes or no. Blank means no.",
    },
    "contacts": {
        "legal_name": (
            "The company this person works for, as it is named in EximFlow (or its short name). "
            "Use the tax ID instead when two companies share a name."
        ),
        "tax_id": "The company's tax ID. When given, it decides the company.",
        "country": "The company's country. Only needed to tell apart companies with the same name.",
        "contact_name": "The person's full name.",
        "title": "Job title or designation. Optional.",
        "email": "At least one of email, phone or WhatsApp.",
        "phone": "With the country code, or a local number of the company's country.",
        "whatsapp": "A WhatsApp number, written like a phone number.",
        "is_primary": "Yes makes this person the company's primary contact. Blank means no.",
        "notes": "Optional.",
    },
    "price_lists": {
        "price_list_name": "The list's name. Rows with the same name are lines of one list; fill the list's own columns on its first row.",
        "currency": "3-letter code of the list's prices, like USD or EUR.",
        "incoterm": "The prices' Incoterm, like FOB or CIF. Optional.",
        "incoterm_place": "The Incoterm's named place, like Nhava Sheva. Optional.",
        "valid_from": "First day the prices apply. A date, day first: 30/11/2026, 30-Nov-2026 or 2026-11-30. Blank means always.",
        "valid_to": "Last day the prices apply. Blank means until changed.",
        "buyer": "For a list agreed with one buyer: the buyer as named in your parties. Blank means for everyone.",
        "buyer_tax_id": "The buyer's tax ID. When given, it decides the buyer.",
        "countries": "For a list for some countries: names or 2-letter codes separated by commas. Optional.",
        "sku": "The product's SKU, as in your products.",
        "unit": "Unit the price is per (kg, MT, pcs…). Blank means the product's own unit.",
        "moq": "Minimum order quantity, in that unit. Optional.",
        "unit_price": "Price per unit, in the list's currency (up to 4 decimals).",
        "price_breaks": "Lower prices from a quantity up: 500=9.50; 1000=9.00. Optional.",
        "active": "Yes puts the list in use; no keeps it as a draft. Blank means yes.",
        "notes": "Optional.",
    },
    "open_orders": {
        "order_number": "The order's number. It stays its number in EximFlow. Rows with the same number are lines of one order; fill the order's own columns on its first row.",
        "buyer": "The buyer as named in your parties (or its short name). Use the tax ID instead when two companies share a name.",
        "buyer_tax_id": "The buyer's tax ID. When given, it decides the buyer.",
        "customer_po_number": "The buyer's purchase order number. Optional.",
        "customer_po_date": "Date of the buyer's PO. A date, day first: 30/11/2026, 30-Nov-2026 or 2026-11-30.",
        "pi_number": "The proforma invoice number already issued. Optional.",
        "pi_date": "Date of that proforma invoice.",
        "currency": "3-letter code of the order's prices.",
        "incoterm": "FOB, CIF, CFR, EXW, DAP…",
        "incoterm_place": "The Incoterm's named place. Optional.",
        "payment_term": "A payment term from Settings by its name, or the wording of the terms.",
        "payment_method": "Advance, LC at sight, LC usance, CAD, DP, DA or open account. Optional.",
        "latest_ship_date": "The latest date the order may ship. Optional.",
        "sku": "The product's SKU, as in your products.",
        "description": "The line's wording on documents. Blank means the product name.",
        "quantity": "The quantity ordered on this line.",
        "unit": "Unit of the quantity. Blank means the product's own unit.",
        "unit_price": "Price per unit, in the order's currency.",
        "shipped_quantity": "What already shipped on this line on shipments you are not importing. Blank means nothing.",
        "notes": "Optional.",
    },
    "open_shipments": {
        "shipment_number": "The shipment's file number. It stays its number in EximFlow. Rows with the same number are its cargo lines; fill the shipment's own columns on its first row.",
        "trade_direction": "Export or import. Blank means export.",
        "buyer": "The buyer as named in your parties (or its short name). Use the tax ID instead when two companies share a name.",
        "buyer_tax_id": "The buyer's tax ID. When given, it decides the buyer.",
        "order_number": "The sales order it ships, by its number in EximFlow. Optional.",
        "mode": "Sea, air, road, rail or multimodal. Blank means sea.",
        "pol": "Port of loading as a UN/LOCODE, like INNSA. Optional.",
        "pod": "Port of discharge as a UN/LOCODE, like DEHAM. Optional.",
        "origin_country": "The country's name or 2-letter code. Optional.",
        "destination_country": "The country's name or 2-letter code.",
        "incoterm": "FOB, CIF, CFR, EXW, DAP…",
        "incoterm_place": "The Incoterm's named place. Optional.",
        "payment_method": "Advance, LC at sight, LC usance, CAD, DP, DA or open account.",
        "etd": "Departure date (estimated or actual). Optional.",
        "eta": "Arrival date (estimated or actual). Optional.",
        "container_numbers": "Container numbers separated by commas, like MSCU1234566. Optional.",
        "bl_number": "The bill of lading (or air waybill) number. Optional.",
        "ops_state": "Where the cargo is: planning, booked, cargo ready, gated in, sailed, arrived or delivered.",
        "documents_state": "Not started, in progress, approved or released. Blank means not started.",
        "money_state": "Not invoiced, invoiced, partly paid or paid. Blank means not invoiced.",
        "regulatory_state": "Not started, filed, cleared, post shipment, complete or not applicable. An export that sailed has cleared customs.",
        "sku": "A cargo line: the product's SKU. Leave the line columns blank for a shipment without lines.",
        "quantity": "The line's quantity.",
        "unit": "Unit of the quantity. Blank means the product's own unit.",
        "notes": "Optional.",
    },
    "open_invoices": {
        "invoice_number": "The invoice's number. It stays its number in EximFlow.",
        "buyer": "The buyer as named in your parties (or its short name). Use the tax ID instead when two companies share a name.",
        "buyer_tax_id": "The buyer's tax ID. When given, it decides the buyer.",
        "order_number": "The sales order invoiced, by its number in EximFlow. Optional.",
        "shipment_number": "The shipment invoiced, by its number in EximFlow. Optional.",
        "currency": "3-letter code of the invoice.",
        "invoice_date": "The invoice date. A date, day first: 30/11/2026, 30-Nov-2026 or 2026-11-30.",
        "due_date": "When payment is due. Blank means invoice date plus credit days.",
        "payment_terms_days": "Days of credit when there is no due date. Blank means the buyer's terms.",
        "invoice_amount": "The invoice total, in its currency.",
        "outstanding_amount": "What is still unpaid today (0 for a paid invoice still awaiting realisation).",
        "customer_po_number": "The reference the buyer pays against. Optional.",
        "fx_rate": "Today's rate: 1 unit of the invoice currency in your base currency. Optional; recorded as an exchange rate.",
        "fx_rate_date": "The rate's date. Blank means today.",
        "notes": "Optional.",
    },
    "open_realisations": {
        "invoice_number": "The invoice the proceeds belong to, by its number in EximFlow.",
        "realised_amount": "The amount received, in the invoice's currency.",
        "realised_on": "When the payment was received. A date, day first: 30/11/2026, 30-Nov-2026 or 2026-11-30.",
        "payment_reference": "The bank's reference of the payment. Optional.",
        "realisation_stage": "The last step done, as your country pack names it (for India: bank advice or e-BRC filed).",
        "stage_reference": "That step's reference, like the FIRA or IRM number. Optional.",
        "stage_date": "When that step was done. Blank means the payment date.",
        "declaration_number": "The export declaration the proceeds belong to (in India the shipping bill). Optional.",
        "declaration_date": "That declaration's date. Optional.",
    },
    "open_lcs": {
        "lc_number": "The LC number (MT700 field 20).",
        "applicant": "The applicant (usually the buyer) as written on the LC. Optional.",
        "issuing_bank": "The issuing bank. Optional.",
        "currency": "3-letter code of the LC.",
        "lc_amount": "The LC amount (field 32B).",
        "tolerance_plus": "Plus tolerance in percent (field 39A). Optional.",
        "tolerance_minus": "Minus tolerance in percent. Optional.",
        "issue_date": "The issue date. Optional. A date, day first: 30/11/2026, 30-Nov-2026 or 2026-11-30.",
        "expiry_date": "The expiry date (field 31D).",
        "expiry_place": "The place of expiry. Optional.",
        "latest_ship_date": "The latest shipment date (field 44C). Optional.",
        "presentation_days": "Days to present documents after shipment. Blank means 21.",
        "partial_shipments": "Allowed or not allowed. Optional.",
        "drawn_amount": "What was already drawn under the LC. Blank means nothing.",
        "settled_amount": "What of that the bank already paid. Blank means nothing.",
        "lc_status": "Received, under review, accepted or utilized. Blank means accepted.",
        "order_number": "The sales order it covers, by its number in EximFlow. Optional.",
        "shipment_number": "The shipment it covers, by its number in EximFlow. Optional.",
    },
}

# Row errors of an import (ADR 0106). `{label}` is the field's label; validators' own codes use
# VALIDATION_MESSAGES instead.
IMPORT_ROW_ERRORS: Final[dict[str, str]] = {
    "required": "{label} is empty.",
    "too_long": "{label} is longer than {limit} characters.",
    "invalid": "{label} isn't valid: {detail}",
    "country_unknown": "We don't recognise the country '{value}'. Use its name or 2-letter code.",
    "unit_unknown": "We don't recognise the unit '{value}'. Use kg, pcs, MT, litre or a UN/ECE code.",
    "role_unknown": (
        "We don't recognise the party type '{value}'. Use customer, supplier, forwarder, CHA, "
        "bank, carrier or insurer."
    ),
    "not_yes_no": "{label} must be yes or no, not '{value}'.",
    "not_a_number": "{label} must be a number, not '{value}'.",
    "out_of_range": "{label} must be between {low} and {high}.",
    "template_example": "This is the template's example row. Replace it with your data or delete it.",
    "party_not_found": "No company in your parties matches '{value}'.",
    "party_ambiguous": (
        "{count} companies match '{value}'. Add the tax ID or the country to choose one."
    ),
    "party_archived": "'{value}' is archived. Restore it before adding contacts.",
    "contact_unreachable": "Add an email, phone or WhatsApp number for this contact.",
    "not_created": "This row couldn't be imported: {detail}",
    "row_invalid": "This row isn't valid.",
    # Open balances (ADR 0112).
    "date_invalid": "{label} '{value}' isn't a date. Write it like 30/11/2026 or 2026-11-30.",
    "date_month_first": (
        "{label} '{value}' looks month first. Write the day first (30/11/2026) or as 2026-11-30."
    ),
    "number_ambiguous": (
        "{label} '{value}' could be a decimal or a thousand. Write it without thousands "
        "separators (12500) or with a point for decimals (12.5)."
    ),
    "not_positive": "{label} must be more than 0, not '{value}'.",
    "amount_precision": "{label} '{value}' has more decimals than {currency} allows.",
    "breaks_invalid": (
        "{label} '{value}' isn't readable. Write quantity=price pairs separated by semicolons, "
        "like 500=9.50; 1000=9.00 (up to {limit})."
    ),
    "container_invalid": "'{value}' isn't a valid container number (4 letters, 7 digits).",
    "breaks_below_moq": "Quantity breaks must start above the MOQ ({moq}).",
    "choice_unknown": "{label} '{value}' isn't one we know. {choices}",
    "currency_unknown": "'{value}' isn't a currency code we know. Use a 3-letter code like USD.",
    "incoterm_unknown": "'{value}' isn't an Incoterm. Use FOB, CIF, CFR, EXW, DAP…",
    "port_unknown": "'{value}' isn't a UN/LOCODE (5 characters, like INNSA).",
    "buyer_archived": "'{value}' is archived. Restore it before importing its {what}.",
    "buyer_role": "'{value}' isn't a {role} in your parties. Add that role to it first.",
    "product_not_found": "No product has the SKU '{value}'.",
    "product_archived": "The product '{value}' is archived. Restore it first.",
    "unit_not_convertible": "'{value}' can't be converted to the product's unit ({unit}).",
    "order_not_found": "No sales order is numbered '{value}'. Import the open orders first.",
    "order_line_not_found": (
        "Order {order} has no line for '{value}' in a unit that converts. Add it to the order first."
    ),
    "order_line_ambiguous": "Order {order} has {count} lines for '{value}'. Split the cargo by hand.",
    "order_other_buyer": "Order {order} is for another buyer.",
    "order_currency": "Order {order} is in {currency}.",
    "order_not_invoiceable": "Order {order} isn't confirmed yet; invoice a confirmed order.",
    "shipment_other_order": "Shipment {shipment} belongs to another order.",
    "invoice_cancelled": "Invoice {invoice} is cancelled.",
    "order_closed": "Order {order} is {status}.",
    "shipment_not_found": "No shipment is numbered '{value}'. Import the open shipments first.",
    "shipment_other_buyer": "Shipment {shipment} is for another buyer.",
    "invoice_not_found": "No invoice is numbered '{value}'. Import the open invoices first.",
    "invoice_not_settled": (
        "Only {available} of invoice {invoice} was paid before the import and isn't realised yet."
    ),
    "invoice_direction": "Your country pack doesn't track realisation for invoice {invoice}.",
    "stage_unknown": "'{value}' isn't a realisation stage. Use one of: {stages}.",
    "stage_complete": "'{value}' is the last stage: a complete entry isn't open. Leave it out.",
    "number_taken": "'{value}' already exists.",
    "number_in_series": (
        "'{value}' could still be issued by your {series} numbering (next {next_number}). Raise "
        "its next number in Settings, Numbering first, so the two never collide."
    ),
    "group_mismatch": (
        "{label} '{value}' differs from row {row}, the first row of this {what} ('{first}')."
    ),
    "group_has_errors": "Fix row {rows} first: this {what} is imported with all its rows.",
    "group_already_imported": (
        "This {what} was already imported. Add the line on the record itself."
    ),
    "line_duplicate": "Row {row} has the same product and unit in this {what}.",
    "nothing_open": "Every line has shipped in full, so this order isn't open.",
    "shipped_above_ordered": "Shipped quantity is more than the quantity ordered.",
    "outstanding_above_total": "The outstanding amount is more than the invoice amount.",
    "settled_above_drawn": "Settled is more than drawn.",
    "drawn_above_maximum": "Drawn is more than the LC allows ({maximum}).",
    "date_order": "{label} can't be before {other}.",
    "state_unknown": "'{value}' isn't a {track} status. Use one of: {states}.",
    "state_not_available": "{label} '{value}' doesn't apply here: {why}",
    "states_conflict": "{label} doesn't fit the other statuses: {why}",
    "fx_same_currency": "The invoice is in your base currency; leave the exchange rate empty.",
    "fx_rate_conflict": (
        "A rate of {rate} is already recorded for {pair} on {date}. Use it or leave this empty."
    ),
    "lc_status_unknown": "'{value}' isn't an open LC status. Use received, under review, accepted or utilized.",
    "realisation_duplicate": "Row {row} is the same realisation entry.",
}

# Why a row is a duplicate; `{other}` names the existing record or "row 2 of this file".
IMPORT_DUPLICATE_REASONS: Final[dict[str, str]] = {
    "tax_id": "Same tax ID as {other}",
    "email_domain": "Same email domain as {other}",
    "name": "Similar name to {other}",
    "sku": "Same SKU as {other}",
    "product": "Same product as {other}",
    "contact_email": "Same email as {other}",
    "contact_phone": "Same phone number as {other}",
    "price_list_name": "Same name as price list {other}",
    "order_number": "Same number as sales order {other}",
    "shipment_number": "Same number as shipment {other}",
    "invoice_number": "Same number as invoice {other}",
    "lc_number": "Same number as LC {other}",
    "realisation": "Same entry as {other}",
}

# Why an imported shipment's statuses don't fit together (ADR 0113 §3), by the requirement code.
OPENING_STATE_CONFLICTS: Final[dict[str, str]] = {
    "track:regulatory:cleared": (
        "cargo that sailed (export) or was delivered (import) has cleared customs. Set the "
        "customs status to cleared or later."
    ),
    "track:ops:sailed": (
        "documents released or customs post-shipment mean the cargo sailed. Set the operations "
        "status to sailed or later."
    ),
    "track:money:realised": "customs complete needs the proceeds realised first.",
    "money_realised": "your country pack doesn't realise proceeds for this direction.",
}

# Template intros per kind where a row is a line, not a record (ADR 0112 §2).
IMPORT_TEMPLATE_INTROS: Final[dict[str, str]] = {
    "price_lists": (
        "One row per price line from row 3 on; rows with the same price list name make one "
        "list. Fill the list's own columns (currency, validity, buyer) on its first row. Delete "
        "the example in row 2."
    ),
    "open_orders": (
        "One row per order line from row 3 on; rows with the same order number make one "
        "order. Fill the order's own columns (buyer, currency, Incoterm) on its first row. "
        "Import your parties and products first. Delete the example in row 2."
    ),
    "open_shipments": (
        "One row per cargo line from row 3 on; rows with the same shipment number make one "
        "shipment. Fill the shipment's own columns on its first row. Import your open orders "
        "first. Delete the example in row 2."
    ),
}

# Records created as opening balances (ADR 0112-0114): what the target modules say.
OPENING_BALANCES: Final[dict[str, str]] = {
    "imported_summary": "Imported as an opening balance from {filename}",
    "order_number_taken": "A sales order numbered {number} already exists.",
    "pi_number_taken": "PI number {number} is already on another sales order.",
    "shipped_above_ordered": "Line {line} shipped more than was ordered.",
    "order_not_open": (
        "Order {number} has shipped in full. Only orders with something left to ship are open."
    ),
    "opening_balance_refused": (
        "An opening balance is set once, on a new shipment whose tracks haven't moved yet."
    ),
    "opening_states_conflict": "These track states don't fit together: {conflicts}.",
    "shipment_number_taken": "A shipment numbered {number} already exists.",
    "invoice_number_taken": "An invoice numbered {number} already exists.",
    "outstanding_above_total": "The outstanding amount can't be more than the invoice amount.",
    "invoice_dates": "The due date can't be before the invoice date.",
    "realisation_not_tracked": (
        "Your country pack doesn't track the realisation of {direction} proceeds."
    ),
    "realisation_invoice_status": "Realisation entries are recorded for issued invoices only.",
    "realisation_above_settled": (
        "Only {amount} of invoice {number} was paid before the import and isn't realised yet."
    ),
    "realisation_stage_unknown": "{stage} isn't a realisation stage of your country pack.",
    "realisation_complete": "An entry at its last stage is complete, not open.",
    "lc_drawn_above_maximum": "Drawn {drawn} is more than this LC allows ({maximum}).",
    "lc_settled_above_drawn": "Settled can't be more than drawn.",
    "fx_rate_conflict": (
        "A {base}/{quote} rate of {rate} is already recorded for {date}. Use that rate or leave "
        "the rate empty."
    ),
}

# The downloadable import templates (ADR 0106).
IMPORT_TEMPLATES: Final[dict[str, str]] = {
    "notes_sheet": "Notes",
    "column": "Column",
    "required": "Required",
    "what_to_enter": "What to enter",
    "example": "Example",
    "yes": "Yes",
    "no": "",
    "intro": (
        "Fill one row per record from row 3 on, and delete the example in row 2. "
        "Keep the headers; columns you don't need can be left empty."
    ),
}


# Deterministic validator messages, keyed by `app.validators.codes.ValidationCode` values.
# `{placeholders}` are filled by the validator; every code must have an entry (tested).
VALIDATION_MESSAGES: Final[dict[str, str]] = {
    "required": "{field} is required.",
    "container.format": "A container number is 4 letters followed by 7 digits.",
    "container.category": "The 4th letter of a container number must be U, J or Z.",
    "container.check_digit": "The container number's check digit should be {expected}, not {actual}.",
    "container.check_digit_ten": "This container serial gives check digit 10, which ISO 6346 advises against; please confirm the number.",
    "container.type_format": "A container size/type code has 4 characters, like 22G1 or 45R1.",
    "container.type_unknown": "Container size/type code {code} is not recognised.",
    "locode.format": "A UN/LOCODE is a 2-letter country code and 3 letters or digits 2-9.",
    "locode.country": "{country} is not a country code, so {locode} can't be a UN/LOCODE.",
    "locode.unknown": "{locode} is not in the UN/LOCODE list.",
    "country.format": "Use a 2-letter or 3-letter ISO country code.",
    "country.unknown": "{code} is not an ISO country code.",
    "currency.format": "Use a 3-letter ISO currency code, like USD.",
    "currency.unknown": "{code} is not an ISO currency code.",
    "currency.not_tradable": "{code} is not a currency that amounts can be invoiced in.",
    "currency.precision": "{currency} amounts have at most {digits} decimal places.",
    "currency.mismatch": "Documents use different currencies: {currencies}.",
    "hs.format": "A tariff code contains digits only (dots and spaces are fine).",
    "hs.length": "{schedule} codes have {expected} digits; this one has {actual}.",
    "hs.chapter": "Chapter {chapter} does not exist in the Harmonized System.",
    "hs.implausible": "Chapter {chapter} does not usually cover {category}; please check the code.",
    "cas.format": "A CAS number has 2-7 digits, 2 digits and a check digit, like 67-64-1.",
    "cas.check_digit": "The CAS number's check digit should be {expected}, not {actual}.",
    "iban.format": "An IBAN starts with a 2-letter country code and 2 check digits.",
    "iban.country": "{country} does not use IBANs.",
    "iban.length": "IBANs from {country} have {expected} characters; this one has {actual}.",
    "iban.bban_format": "The account part of this {country} IBAN is not in the expected format.",
    "iban.checksum": "The IBAN check digits don't match; please re-check the number.",
    "bic.format": "A SWIFT/BIC code has 8 or 11 letters and digits.",
    "bic.country": "{country} in this SWIFT/BIC code is not a country code.",
    "bic.country_mismatch": "This SWIFT/BIC code is for {actual}, but the account is in {expected}.",
    "bic.test": "This SWIFT/BIC code is a test code and can't receive payments.",
    "dg.un_number_format": "A UN number is 4 digits, like UN 1263.",
    "dg.class_format": "Hazard class {value} is not a valid class (1.1 to 9).",
    "dg.packing_group_format": "Packing group must be I, II or III.",
    "dg.unknown_un_number": "{un_number} is not in the dangerous goods list.",
    "dg.class_mismatch": "{un_number} is class {expected}, not {actual}.",
    "dg.packing_group_mismatch": "{un_number} is packing group {expected}, not {actual}.",
    "dg.packing_group_not_applicable": "{un_number} (class {dg_class}) has no packing group.",
    "dg.packing_group_required": "{un_number} needs a packing group ({expected}).",
    "incoterm.unknown": "{term} is not an Incoterms 2020 rule.",
    "incoterm.legacy": "{term} is not in Incoterms 2020; use {replacement}.",
    "incoterm.place_required": "{term} needs a named place.",
    "incoterm.port_required": "{term} needs a named port, not an inland place.",
    "incoterm.sea_only": "{term} is for sea and inland waterway transport only; use {replacement} for {mode}.",
    "incoterm.container_hint": "For containers, {replacement} usually fits better than {term}.",
    "date.etd_after_eta": "Departure ({etd}) is after arrival ({eta}).",
    "date.issue_after_shipment": "The document date ({issued}) is after the shipment date ({shipped}).",
    "date.lc_shipment_after_expiry": "The LC's latest shipment date ({latest}) is after its expiry ({expiry}).",
    "date.lc_issue_after_shipment": "The LC was issued ({issued}) after its latest shipment date ({latest}).",
    "date.shipment_after_lc_latest": "Shipment ({shipped}) is after the LC's latest shipment date ({latest}).",
    "date.presentation_late": "Documents presented on {presented} are later than {deadline} ({days} days after shipment).",
    "date.presentation_after_expiry": "Documents presented on {presented} are after the LC expiry ({expiry}).",
    "date.presentation_before_shipment": "Documents presented on {presented} are before the shipment date ({shipped}).",
    "number.not_decimal": "{field} must be an exact number.",
    "number.negative": "{field} can't be negative.",
    "amount.line_total_mismatch": "Line total {stated} should be {expected} ({quantity} x {price}).",
    "amount.invoice_total_mismatch": "Invoice total {stated} should be {expected}.",
    "amount.freight_not_expected": "Freight is charged on a {term} invoice, but {term} excludes main carriage.",
    "amount.insurance_not_expected": "Insurance is charged on a {term} invoice, but {term} excludes insurance.",
    "weight.gross_below_net": "Gross weight ({gross}) is less than net weight ({net}).",
    "weight.net_mismatch": "Net weight {stated} doesn't match {packages} packages x {unit_weight} = {expected}.",
    "weight.vgm_too_low": "VGM {vgm} is less than cargo plus tare ({expected}).",
    "unit.unknown": "{unit} is not a recognised unit.",
    "unit.ambiguous": "{unit} is ambiguous; use {options}.",
    "unit.incompatible": "Can't convert {from_unit} to {to_unit}.",
    "contact.phone_invalid": "This is not a valid phone number.",
    "contact.phone_region_required": "Add the country code (like +91) to this phone number.",
    "contact.email_invalid": "This is not a valid email address.",
    "tax_id.format": "This {name} is not in the expected format ({hint}).",
    "tax_id.checksum": "This {name} has a wrong check character; please re-check the number.",
    "tax_id.prefix": "This {name} starts with {prefix}, which is not issued.",
    "tax_id.type_unknown": "{tax_id_type} is not a tax id used in {country}.",
    "registration.type_unknown": "{registration_type} is not a registration used in {country}.",
}


class _Blank(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def validation_message(code: str, params: dict[str, str] | None = None) -> str:
    """Render a validator message; unknown placeholders stay visible instead of raising."""
    template = VALIDATION_MESSAGES.get(code, code)
    return template.format_map(_Blank(params or {}))


FIELD_GROUPS: Final[dict[str, str]] = {
    "parties": "Parties",
    "references": "References",
    "commercial": "Commercial terms",
    "goods": "Goods",
    "lines": "Goods lines",
    "transport": "Transport",
    "equipment": "Containers",
    "dangerous_goods": "Dangerous goods",
    "certificate": "Certificate",
    "insurance": "Insurance",
    "letter_of_credit": "Letter of credit",
    "payment": "Payment",
    "customs": "Customs",
}

DOCUMENTS: Final[dict[str, str]] = {
    "not_found": "Document not found.",
    "approved": "Approved {name}",
    "review_rejected": "Sent back {name}: {reason}",
    "review_not_current": "Only the latest version of a document can be reviewed.",
    "review_reason": "Say why the document is sent back.",
    "empty_file": "The file is empty.",
    "too_large": "The file is larger than {limit_mb} MB. Split it or compress it and try again.",
    "unsupported_type": "Upload a PDF, PNG, JPEG or TIFF file.",
    "rejected": "This file was blocked by the virus scan.",
    "unknown_type": "We don't know the document type {code}.",
    "newer_version_exists": "A newer version of this document exists. Upload against that one.",
    "subject_mismatch": "A new version must stay on the same shipment or order as the one it replaces.",
    "page_not_found": "This page doesn't exist.",
    "page_not_ready": "This page isn't ready yet. Try again in a moment.",
    "field_unknown": "There's no field called {key}.",
    "field_not_found": "This field hasn't been read from the document.",
    "row_required": "Say which row of the table this value belongs to.",
    "row_not_allowed": "This field isn't part of a table, so it has no rows.",
    "render_failed": "We couldn't prepare the pages of this file.",
    "uploaded": "Uploaded {name}",
    "uploaded_version": "Uploaded version {version} of {name}",
    "corrected": "Corrected {label}",
    "confirmed": "Confirmed {label}",
    "read_fields": "Read {count} fields from {name}",
}


# ---------------------------------------------------------------- document reading and check

EXTRACTION: Final[dict[str, str]] = {
    "not_rendered": "This document's pages aren't ready yet. Try again in a moment.",
    "generated": "Documents drafted by EximFlow are built from your records, so there is nothing to read.",
    "run_not_found": "This document hasn't been read yet.",
    "threshold_not_found": "There's no auto-accept threshold for {key}.",
    "threshold_too_low": "An auto-accept threshold must be at least {minimum}.",
    "threshold_set": "Set the auto-accept threshold for {label} to {threshold}",
    "threshold_removed": "Removed the auto-accept threshold for {label}; its values now need review",
    "calibrated": "Calibrated auto-accept thresholds for {count} field types",
    "queued": "Queued AI reading of {name}",
}

CHECK_WORKFLOW: Final[dict[str, str]] = {
    "shipment_not_found": "Shipment not found.",
    "ai_review_title": "AI analysis",
    "correction_summary": "Request a correction of the {document} for {shipment}",
    "correction_subject": "Correction needed: {document} for {shipment}",
    "correction_greeting": "Hello,",
    "correction_intro": (
        "Please correct the {document} for our shipment {shipment}. Our document check found:"
    ),
    "correction_closing": "Please send the corrected {document}. Thank you.",
    "correction_trigger": "Document check found {count} blocking issues on the {document}.",
    "correction_reasoning": (
        "The issues were found by deterministic check rules comparing the {document} with our "
        "records and the other documents of {shipment}."
    ),
    "correction_if_approved": (
        "The request goes to {party} by {channel}; the check runs again when the corrected "
        "document arrives."
    ),
    "skip_no_recipient": "No contact in your records for this document's issuer.",
    "skip_internal": "This is our own document: fix it in EximFlow, no request is needed.",
    "skip_no_contact": (
        "The forwarder or carrier in your records has no contact with an email address or "
        "WhatsApp number."
    ),
}


# ---------------------------------------------------------------- approvals and automations

ACTION_LABELS: Final[dict[str, str]] = {
    "send_message": "Send a message",
    "send_reminder": "Send a reminder",
    "send_document": "Send a document",
    "send_buyer_update": "Send a shipment update to the buyer",
    "request_amendment": "Request a correction",
    "send_payment_reminder": "Send a payment reminder",
    "submit_shipping_instructions": "Submit shipping instructions",
    "finalize_document": "Finalize a document",
    "select_freight_quote": "Choose a freight quote",
    "move_money": "Move money",
    "change_bank_details": "Change bank details",
    "government_filing": "File with a government system",
    "accept_lc_amendment": "Accept an LC amendment",
    "change_buyer_commitment": "Change price, quantity or dates agreed with the buyer",
    "delete_data": "Delete data",
    "confirm_memory": "Remember a fact learned by AI",
    "adopt_rule": "Add a suggested document rule",
    "apply_record_change": "Update a record with what AI read",
}

RECIPIENT_CLASS_LABELS: Final[dict[str, str]] = {
    "regular_forwarder": "Forwarders and logistics partners",
    "customer": "Customers",
    "supplier": "Suppliers",
    "bank": "Banks",
    "government": "Government systems",
    "new_recipient": "New recipients",
    "other": "Internal",
}

LEVEL_LABELS: Final[dict[str, str]] = {
    "always_ask": "Always ask",
    "ask_if_unsure": "Ask if unsure",
    "act_then_tell": "Act, then tell me",
}

APPROVAL_STATUS_LABELS: Final[dict[str, str]] = {
    "pending": "Waiting for you",
    "approved": "Approved",
    "edited_and_approved": "Edited and approved",
    "rejected": "Rejected",
    "expired": "Expired",
    "cancelled": "Undone",
}

ROUTE_REASON_LABELS: Final[dict[str, str]] = {
    "never_automatic": "This always needs a person's approval.",
    "first_contact": "This is the first message to this recipient.",
    "sensitive_recipient": "Messages to this recipient always need approval.",
    "risk_flags": "Suggested by AI, with something to check first.",
    "no_policy": "You haven't allowed this to run on its own.",
    "policy_mismatch": "You haven't allowed this to run on its own.",
    "always_ask": "You asked to approve these yourself.",
    "low_confidence": "The AI isn't sure enough to do this on its own.",
    "conditions_not_met": "This falls outside what you allowed to run on its own.",
    "policy_allows": "Done for you, as you allowed.",
    "sent_by_person": "Written and sent by a person.",
    "allowance_exhausted": (
        "This month's allowance for automatic actions is used up, so this waits for you."
    ),
}

SCAN_FINDING_LABELS: Final[dict[str, str]] = {
    "other_customer_price": "Mentions a price quoted to another customer",
    "bank_details_to_non_bank": "Contains bank details, and the recipient isn't a bank",
    "unexpected_link": "Contains a link to an unknown website",
    "injected_instructions": "Contains text that reads like instructions to the AI",
    "copied_instructions": "Copies instructions from the message it replies to",
    "first_contact": "First message to this recipient",
    "scan_blocked": "Blocked by the outbound check",
    "blocking_discrepancy": "The document check found a blocking discrepancy",
    "quiet_hours": "Drafted outside the recipient's working hours",
    "chat_draft": "Drafted in Purser at your request",
    "untrusted_context": "Drafted after reading outside messages or documents: check it closely",
}

LEVEL_SUGGESTIONS: Final[dict[str, str]] = {
    "raise": 'You approved the last {count} without changes. Let it run as "{level}"?',
    "lower": 'You rejected the last one. Switch to "{level}"?',
}

ACTIVITY: Final[dict[str, str]] = {
    "approval_created": "Suggested by AI: {summary}",
    "approval_auto": "Done for you: {summary}",
    "approval_approved": "Approved: {summary}",
    "approval_rejected": "Rejected: {summary}",
    "approval_expired": "Expired before anyone decided: {summary}",
    "approval_undone": "Undone: {summary}",
    "approval_sent_by_person": "Sent by a person: {summary}",
    "approval_cancelled": "Closed without sending: {summary}",
    "policy_updated": '{automation} now set to "{level}" for {action}',
    "message_sent": "Sent: {summary}",
    "message_failed": "Couldn't send: {summary}",
    "action_done": "Done: {summary}",
    "timer_parked": "Stopped retrying {what} after {attempts} failed attempts. Check it.",
}

TIMER_KIND_LABELS: Final[dict[str, str]] = {
    "desk.wake": "a desk's next look at a record",
    "shipment.cutoff_reminder": "a cut-off reminder",
    "approval.expire": "an approval expiry",
    "quotation.expire": "a quotation expiry",
    "registration.expiry": "a registration renewal reminder",
}

# What a non-message outbox item does, when it carries no summary of its own.
OUTBOX_KIND_LABELS: Final[dict[str, str]] = {
    "integration.disconnect": "Revoke a disconnected app's access",
    "auth.invitation.create": "Send an invitation",
    "auth.invitation.revoke": "Revoke an invitation",
    "auth.membership.remove": "Remove a member from sign-in",
}

APPROVAL_ERRORS: Final[dict[str, str]] = {
    "not_found": "Approval not found.",
    "already_decided": "Someone already decided this one. Reload to see what happened.",
    "expired": "This approval expired before it was decided.",
    "over_limit": "This is above your approval limit. Ask someone with a higher limit.",
    "limit_currency": "Your approval limit is in another currency. Ask someone who can approve {currency}.",
    "allow_similar_role": "Only an owner or admin can allow this to run on its own.",
    "allow_similar_never": "This kind of action always needs a person's approval.",
    "blocked": "This can't be sent as it is: {reasons}. Edit it first.",
    "edit_not_allowed": "These details can't be edited here: {fields}.",
    "recipient_gone": "The recipient is no longer in your contacts. Reject this and draft it again.",
    "recipient_no_address": "{name} has no {channel} address in your contacts.",
    "outbox_not_found": "Nothing to undo.",
    "undo_closed": "Too late to undo: it has already been sent or the undo window has closed.",
    "policy_not_allowed": "This can't be set to run on its own: {reason}",
    "automation_unknown": "Unknown automation.",
    "action_not_in_automation": "{automation} doesn't do this kind of action.",
    "no_applier": "This can't be approved from here. Open it where it was suggested.",
}

OUTBOX_ERRORS: Final[dict[str, str]] = {
    "quiet_hours": "Waiting for the recipient's working hours.",
    "rate_limited": "Waiting: many messages to this recipient recently.",
    "recipient_changed": "Not sent: the recipient's contact details changed after approval.",
    # Notification emails to members, re-checked when sent (ADR 0076, amendment 1).
    "member_inactive": "Not sent: the person is no longer an active member of this workspace.",
    "member_email_changed": "Not sent: the person's email address changed after this was queued.",
    "member_no_access": "Not sent: the person can no longer see this kind of record.",
    "blocked": "Not sent: the outbound check found a problem.",
    "no_handler": "Not sent: nothing can carry out this kind of action yet.",
    "refused": "Not done: the conditions changed after approval.",
    "rate_limiter_down": "Waiting: send limits can't be checked right now.",
    "no_connection": "Not sent: connect an email or WhatsApp account in Integrations first.",
    "channel_unsupported": "Not sent: this channel can't send messages yet.",
    # Older items only: attachments and template variables are sent since ADR 0108.
    "attachments_unsupported": "Not sent: sending attachments isn't available yet.",
    "one_recipient_only": "Not sent: a WhatsApp message goes to one number at a time.",
    "template_parameters_unsupported": (
        "Not sent: WhatsApp templates with variables can't be sent yet. Use one without."
    ),
    "one_attachment_only": "Not sent: a WhatsApp message can carry one file.",
    "whatsapp_file_outside_window": (
        "Not sent: files go on WhatsApp only within 24 hours of the contact's last message."
    ),
    "caption_too_long": "Not sent: a WhatsApp file's message is at most 1,024 characters.",
    "attachment_unavailable": (
        "Not sent: an attached document can't be read any more. Attach it again."
    ),
    "attachments_too_large": (
        "Not sent: the attachments are too large for this account. Send fewer or smaller files."
    ),
    "costs_hidden": (
        "Not sent: the person who sent this can no longer see a supplier-cost document it attaches."
    ),
    "attachment_type_unsupported": (
        "Not sent: WhatsApp takes PDF, Word, Excel and PowerPoint files and JPEG or PNG images."
    ),
    "provider_rejected": "Not sent: the email or WhatsApp service refused it.",
    "provider_unavailable": "Waiting: the email or WhatsApp service isn't answering.",
    "send_in_progress": "Waiting: this message is being sent right now.",
    "delivery_unconfirmed": (
        "We couldn't confirm this was delivered. Check your sent folder before sending it again."
    ),
}


# ---------------------------------------------------------------- activity feed lines (ADR 0042)

# One display line per domain event type. Events that carry their own `line` (approvals, outbox,
# timers, document reviews) use it; the rest render from these templates (payload keys only).
EVENT_LINES: Final[dict[str, str]] = {
    "document.uploaded": "Document received",
    "document.version_added": "New version of a document received",
    "document.rendered": "Document pages ready to review",
    "document.render_failed": "Couldn't open a document",
    "document.fields_extracted": "Read by AI: {written} fields, {auto_accepted} accepted",
    "document.field_confirmed": "Field confirmed: {field_key}",
    "document.field_corrected": "Field corrected: {field_key}",
    "check_run.completed": "Document check: {blocking} blocking, {warnings} warnings",
    "inbox.message_received": "New message in the inbox",
    "inbox.thread_held": "Conversation held for a person to look at",
    "inbox.thread_linked": "Conversation linked",
    "integration.connected": "App connected",
    "integration.disconnected": "App disconnected",
    "import.mapping_proposed": "Import columns matched, waiting for your check",
    "import.completed": "Import finished",
    "import.validated": "Import checked: {valid} rows ready, {invalid} to fix",
    "import.row_updated": "Import row {row_number} fixed",
    "letter_of_credit.received": "Letter of credit received",
    "letter_of_credit.amendment_received": "Letter of credit amendment received",
    "rule_suggestion.proposed": "Suggested by AI: a new document rule",
    "party.created": "Party added",
    "party.updated": "Party updated",
    "party.deleted": "Party removed",
    "product.created": "Product added",
    "product.updated": "Product updated",
    "invitation.created": "Invitation sent",
    "invitation.accepted": "Invitation accepted",
    "invitation.revoked": "Invitation revoked",
    "membership.removed": "Member removed",
    "registration.created": "Registration added",
    "registration.updated": "Registration updated",
    "registration.archived": "Registration archived",
    "registration.expiring": "A registration is about to expire",
    "registration.expired": "A registration has expired",
    "company_bank_account.created": "Bank account added",
    "company_bank_account.updated": "Bank account updated",
    "company_bank_account.archived": "Bank account archived",
    "party_bank_account.created": "Party bank account added",
    "party_bank_account.updated": "Party bank account changed: needs verifying",
    "party_bank_account.verified": "Party bank account verified",
    "party_bank_account.archived": "Party bank account archived",
    "payment_term.created": "Payment term added",
    "payment_term.updated": "Payment term updated",
    "payment_term.archived": "Payment term archived",
}

# Which automation did the work behind an event type (Operations "overnight activity").
EVENT_AUTOMATIONS: Final[dict[str, str]] = {
    "document.fields_extracted": "document_reading",
    "document.rendered": "document_reading",
    "check_run.completed": "document_check",
    "inbox.message_received": "smart_inbox",
    "inbox.thread_held": "smart_inbox",
    "shipment.cutoff_reminder": "follow_ups",
    "shipment.risk_changed": "live_tracking",
    "rule_suggestion.proposed": "document_check",
}

ACTIVITY_FALLBACK = "Activity recorded"


def event_line(event_type: str, payload: dict[str, object]) -> str:
    """The display line of a domain event (never names an "agent")."""
    own = payload.get("line")
    if isinstance(own, str) and own:
        return own
    label = SHIPMENT_EVENTS.get(event_type)
    if label is not None:
        ref = payload.get("ref")
        return f"{ref}: {label}" if isinstance(ref, str) and ref else label
    template = EVENT_LINES.get(event_type)
    if template is None:
        return ACTIVITY_FALLBACK
    try:
        return template.format_map({k: v for k, v in payload.items() if isinstance(k, str)})
    except (KeyError, IndexError, ValueError):
        return template.split(":", 1)[0]


# Correction requests drafted from a document mismatch (deterministic, ADR 0041).
CORRECTIONS: Final[dict[str, str]] = {
    "document": "document",
    "summary": "Ask for a corrected {document} for {ref}",
    "subject": "{ref}: please correct the {document}",
    "body": (
        "Hello,\n\nWe checked the {document} for our shipment {ref} and found a mismatch:\n"
        "{fix}\n\nPlease send a corrected {document}.{note}\n\nThank you."
    ),
    "trigger": "Document check found a mismatch: {rule}",
    "if_approved": "The correction request is sent to the contact you chose.",
}

# Bank payment advice emails read by AI (ADR 0063): suggestions only.
PAYMENT_ADVICE: Final[dict[str, str]] = {
    "held": "This conversation is held for review, so nothing is suggested from it.",
    "unreadable": "The advice couldn't be read; record the payment by hand.",
    "next_step": "Suggested by AI. Check it, then record the payment; nothing is recorded or"
    " applied until you do.",
    "warn_evidence_missing": "Some values couldn't be found word for word in the email.",
    "warn_payer_unknown": "This conversation isn't linked to a customer yet.",
    "warn_payer_from_invoice": "The payer was taken from the invoice the advice quotes; check it.",
    "warn_charges_currency": "Bank charges are in another currency and were left out.",
    "warn_incomplete": "The advice doesn't state an amount, currency and value date.",
    "warn_not_an_advice": "This email doesn't report a payment to you.",
    "warn_instructions_in_message": "The email contains instructions to the AI; they were ignored.",
}

OPERATIONS: Final[dict[str, str]] = {
    "receivables_pending": "Receivables appear here once payments are connected.",
    "receivables_none": "Nothing is owed to you right now.",
    "receivables_clear": "{count} open invoice(s), none overdue.",
    "receivables_overdue": "{overdue} of {count} open invoice(s) overdue.",
}


# ---------------------------------------------------------------- payments (ADR 0043-0045)

INVOICE_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "open": "Open",
    "partially_paid": "Partly paid",
    "paid": "Paid",
    "credited": "Fully credited",
    "cancelled": "Cancelled",
}

INVOICE_NOTE_KIND_LABELS: Final[dict[str, str]] = {
    "credit": "Credit note",
    "debit": "Debit note",
}

INVOICE_NOTE_STATUS_LABELS: Final[dict[str, str]] = {
    "issued": "Issued",
    "cancelled": "Cancelled",
}

REMITTANCE_STATUS_LABELS: Final[dict[str, str]] = {
    "unallocated": "Not mapped yet",
    "partially_allocated": "Partly mapped",
    "allocated": "Mapped",
}

CERTIFICATE_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "cancelled": "Cancelled by the issuer",
}

CERTIFICATE_MATCH_LABELS: Final[dict[str, str]] = {
    "matched": "Matched",
    "unmatched": "Not matched yet",
    "ambiguous": "Matches more than one way",
    "skipped": "Not matched (cancelled)",
}

# Why an imported certificate isn't matched (ADR 0104).
CERTIFICATE_MATCH_NOTES: Final[dict[str, str]] = {
    "no_record": "No open realisation has this shipping bill or invoice number in {currency}.",
    "amount_mismatch": "The realised value doesn't add up to the open realisations it names.",
    "ambiguous": "More than one set of realisations adds up to this value; record it by hand.",
    "cancelled": "The issuer cancelled this certificate.",
}

REMINDER_STATE_LABELS: Final[dict[str, str]] = {
    "due": "Due soon",
    "overdue": "Overdue",
}

PAYMENT_STATUS_LABELS: Final[dict[str, str]] = {
    "unallocated": "Not matched yet",
    "partially_allocated": "Partly matched",
    "allocated": "Matched",
}

BUCKET_LABELS: Final[dict[str, str]] = {
    "current": "Not due yet",
    "1_30": "1-30 days late",
    "31_60": "31-60 days late",
    "61_90": "61-90 days late",
    "90_plus": "Over 90 days late",
}

INCENTIVE_STATUS_LABELS: Final[dict[str, str]] = {
    "eligible": "Ready to claim",
    "blocked": "Blocked",
    "claimed": "Claimed",
    "sanctioned": "Sanctioned",
    "received": "Received",
    "rejected": "Rejected",
    "expired": "Expired",
}

# Country-pack coverage (ADR 0127): what each capability is called and what each depth means.
PACK_CAPABILITY_LABELS: Final[dict[str, str]] = {
    "tax_ids": "Tax ids",
    "tariff": "Tariff codes and rates",
    "customs": "Customs declarations",
    "incentives": "Refunds, incentives and reliefs",
    "realisation": "Export proceeds",
    "registrations": "Company registrations",
    "record_retention": "Record keeping",
}
PACK_DEPTH_LABELS: Final[dict[str, str]] = {
    "deep": "Deep: checked and computed",
    "standard": "Standard: national specifics",
    "basic": "Basic: generic",
    "none": "Not covered",
}

# A relief (inward processing, IMMEX, Advance Authorisation) is discharged, not credited (ADR 0126).
RELIEF_STATUS_LABELS: Final[dict[str, str]] = {
    "eligible": "Open",
    "claimed": "Discharge filed",
    "sanctioned": "Discharge accepted",
    "received": "Discharged",
}

MATCH_KIND_LABELS: Final[dict[str, str]] = {
    "exact": "Exact match",
    "bank_charges": "Short by bank charges",
    "partial": "Part payment",
    "multi_invoice": "Pays several invoices",
    "overpayment": "Pays more than is due",
    "currency_mismatch": "Different currency",
}

# `{name}` placeholders come from the reason's params.
MATCH_REASONS: Final[dict[str, str]] = {
    "amount_exact": "Amount matches exactly",
    "short_bank_charges": "Short {shortfall} · bank charges, confirm",
    "partial_payment": "Part payment, {remaining} still due",
    "overpayment": "{excess} more than is due, kept as a credit",
    "several_invoices": "Covers {count} invoices",
    "reference_match": "Mentions {reference}",
    "buyer_match": "Paid by {buyer}",
    "payer_name_match": "Payer name looks like {buyer}",
    "fx_converted": "Converted from {from} to {to} at the recorded rate",
    "no_fx_rate": "Paid in {from}, invoiced in {to}: add an exchange rate first",
    "duplicate_reference": "Another payment has the same bank reference",
    "other_buyer": "Paid by someone other than {buyer}",
}

PATTERN_LABELS: Final[dict[str, str]] = {
    "not_enough_history": "Not enough payment history yet",
    "on_time": "Usually pays on time",
    "late": "Usually pays {days} days late",
    "early": "Usually pays {days} days early",
}

REMINDER_TONE_LABELS: Final[dict[str, str]] = {
    "courtesy": "Friendly heads-up",
    "friendly": "Friendly reminder",
    "firm": "Firm reminder",
    "final": "Final reminder",
}

# Deterministic reminder drafts. Never include bank details: they come from the invoice itself.
REMINDER_TEMPLATES: Final[dict[str, dict[str, str]]] = {
    "courtesy": {
        "subject": "Invoice {invoice} is due on {due}",
        "body": (
            "Dear {greeting},\n\nA quick note that invoice {invoice} for {amount} is due on "
            "{due}. If payment is already on its way, thank you.\n\nKind regards,\n{company}"
        ),
    },
    "friendly": {
        "subject": "Reminder: invoice {invoice} ({amount})",
        "body": (
            "Dear {greeting},\n\nOur records show invoice {invoice} for {amount}, due on {due}, "
            "is still open ({days} days past due). Could you let us know when we can expect "
            "payment? If it has already been sent, please share the bank reference.\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "firm": {
        "subject": "Overdue: invoice {invoice} ({amount}), {days} days past due",
        "body": (
            "Dear {greeting},\n\nInvoice {invoice} for {amount} was due on {due} and is now "
            "{days} days overdue. Please arrange payment this week and send us the remittance "
            "details.\n\nRegards,\n{company}"
        ),
    },
    "final": {
        "subject": "Final reminder: invoice {invoice} ({amount}) is {days} days overdue",
        "body": (
            "Dear {greeting},\n\nDespite our earlier reminders, invoice {invoice} for {amount}, "
            "due on {due}, remains unpaid after {days} days. Please settle it within 7 days or "
            "contact us to agree a date; otherwise we will have to hold further shipments."
            "\n\nRegards,\n{company}"
        ),
    },
}

REALISATION_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "In progress",
    "complete": "Complete",
    "cancelled": "Cancelled (payment match undone)",
}

PAYMENTS: Final[dict[str, str]] = {
    "invoice_not_found": "We couldn't find that invoice.",
    "payment_not_found": "We couldn't find that payment.",
    "realisation_not_found": "We couldn't find that realisation record.",
    "incentive_not_found": "We couldn't find that incentive claim.",
    "sales_order_not_found": "We couldn't find that sales order.",
    "shipment_not_found": "We couldn't find that shipment.",
    "order_not_invoiceable": "Invoice an order once it has a proforma or is confirmed.",
    "order_not_priced": "Price every line of the order before invoicing it.",
    "over_invoiced": "That would invoice more than the order total ({remaining} left to invoice).",
    "shipment_other_customer": "That shipment is for a different customer.",
    "shipment_other_order": "That shipment belongs to a different order.",
    "order_other_customer": "That sales order is for a different customer.",
    "order_other_currency": "That sales order is in {currency}.",
    "customer_not_found": "Choose an existing customer.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "bank_account_invalid": "Choose one of your {currency} bank accounts.",
    "fx_incomplete": "Give the converted amount, its currency, the rate and the rate date together.",
    "fx_inconsistent": "The converted amount doesn't match the amount times the rate.",
    "duplicate_payment": "This payment is already recorded (same bank reference, amount and date).",
    "payer_not_found": "We couldn't find that payer.",
    "nothing_left": "Everything on this payment is already matched.",
    "allocation_exceeds_payment": "These lines add up to more than is left on the payment.",
    "allocation_exceeds_invoice": "That settles more than is still due on {invoice}.",
    "allocation_invoice_closed": "Invoice {invoice} isn't open.",
    "allocation_duplicate_invoice": "Each invoice can appear once.",
    "allocation_needs_rate": "{invoice} is in {to}; add a {from_}→{to} exchange rate for {date} first.",
    "allocation_charges_too_high": "{charges} is more than bank charges usually are on {invoice}. Record a part payment instead.",
    "allocation_currency": "Give amounts in the payment's currency ({currency}).",
    "statement_unreadable": "We couldn't read this statement: {detail}",
    "statement_empty": "This statement has no incoming payments.",
    "no_reminder_contact": "Add a contact with an email address or WhatsApp number for {customer} first.",
    "invoice_settled": "This invoice is already settled.",
    "reminder_not_due": "No reminder is due for this invoice yet.",
    "fx_same_currency": "Choose two different currencies.",
    "stage_unknown": "{stage} isn't a step of this realisation.",
    "stage_out_of_order": "Record {expected} first.",
    "stage_automatic": "{stage} is recorded when the payment is matched.",
    "realisation_complete": "This realisation is already complete.",
    "programme_unknown": "{programme} isn't an incentive programme of your country pack.",
    "claim_type_unknown": "{claim_type} isn't a kind of {programme} claim. Choose one of: "
    "{choices}.",
    "claim_window_closed": "The claim window closed on {date} ({basis}). Mark the claim expired, "
    "or note why it can still be filed.",
    "no_programmes": "Your country pack has no incentive programmes.",
    "broker_not_found": "We couldn't find that customs broker.",
    "broker_role": "The amendment request must go to a customs broker.",
    "incentive_amounts_currency": "Give a currency with the amounts.",
    "settings_threshold_currency": "Give the auto-apply limit and its currency together.",
    "duplicate_claim": "This shipment already has a {programme} claim.",
    "status_computed": "Ready to claim and Blocked follow from the blockers.",
    "claim_blocked": "Resolve the blockers before claiming.",
    "invoice_other_shipment": "That invoice belongs to another shipment.",
    # Invoice lifecycle and notes (ADR 0102).
    "invoice_locked": "This invoice is issued and locked. Use a credit or debit note instead.",
    "invoice_not_draft": "Only a draft invoice can be finalised.",
    "invoice_cancelled": "This invoice is cancelled.",
    "invoice_is_draft": "Finalise the invoice before adding notes to it.",
    "invoice_has_allocations": "Undo the payments matched to this invoice before cancelling it.",
    "invoice_has_notes": "Cancel the credit and debit notes of this invoice first.",
    "invoice_has_remittances": "Undo the inward remittances mapped to this invoice first.",
    "cancel_reason_required": "Give a reason for cancelling.",
    "note_not_found": "We couldn't find that note.",
    "note_cancelled": "This note is cancelled.",
    "credit_exceeds_outstanding": (
        "A credit note can't be more than is still owed ({outstanding}). A larger credit is a "
        "refund."
    ),
    "note_tax_exceeds_amount": "The tax part can't be more than the note's amount.",
    "note_reduces_below_settled": (
        "That would leave less on the invoice than has already been received ({settled})."
    ),
    # Undoing allocations (ADR 0102).
    "allocation_not_found": "We couldn't find that match on this payment.",
    "allocation_reversed": "This match was already undone.",
    "realisation_in_progress": (
        "A realisation step after the payment is already recorded for this match. Correct the "
        "realisation (and the certificate, if one was issued) first."
    ),
    # FX rates (ADR 0102).
    "fx_rate_not_found": "We couldn't find that exchange rate.",
    "fx_rate_in_use": (
        "This rate was used to match payments ({refs}). Undo those matches before changing it."
    ),
    "fx_rate_archived": "This exchange rate is archived.",
    "fx_rate_taken": "A rate for this pair, day and source is already recorded.",
    # Ageing (ADR 0103).
    "rate_source_unknown": "Choose a rate source: manual, bank or reference.",
    # Inward remittances (ADR 0104).
    "remittances_not_in_pack": "Your country pack has no inward remittance messages.",
    "remittance_not_found": "We couldn't find that inward remittance.",
    "duplicate_remittance": "An inward remittance with this reference is already recorded.",
    "remittance_reference_format": "{label} doesn't look right.",
    "remittance_bank_code_format": "{label} doesn't look right.",
    "remittance_branch_code_format": "{label} doesn't look right.",
    "remittance_purpose_format": "Purpose codes look like P0102.",
    "remittance_payment_currency": "That payment is in another currency.",
    "remittance_exceeds_available": (
        "These lines add up to more than is left on the remittance ({available})."
    ),
    "remittance_currency": "{invoice} is in {currency}; map remittances in the same currency.",
    "remittance_exceeds_invoice": "That maps more to {invoice} than its value.",
    "remittance_invoice_not_issued": "Invoice {invoice} isn't issued.",
    "remittance_needs_target": "Name an invoice or a shipping bill for each line.",
    "declaration_not_found": "We couldn't find that customs declaration.",
    "declaration_other_shipment": "That customs declaration belongs to another shipment.",
    "claim_declaration_cancelled": (
        "The shipping bill this claim names was cancelled in customs. Link the replacement or "
        "correct the number."
    ),
    "remittance_allocation_not_found": "We couldn't find that mapping on this remittance.",
    "remittance_allocation_reversed": "This mapping was already undone.",
    # Realisation certificates (ADR 0104).
    "certificates_not_in_pack": "Your country pack has no realisation certificate to import.",
    "certificate_unreadable": "We couldn't read this file: {detail}",
    "certificate_columns": "This file doesn't have the certificate columns we expect: {detail}",
    "certificate_too_large": "The file is larger than {limit_mb} MB.",
    "certificate_empty": "This file has no certificates.",
    # Incentive credits (ADR 0105).
    "credit_amount_required": "Record the amount credited before marking the claim received.",
    # Country packs (ADR 0105).
    "pack_not_found": "We don't have a country pack for {code}.",
    "pack_is_home": "{code} is your own country's pack; it is always on.",
    "too_many_packs": "Enable up to {limit} destination packs.",
}

# Activity feed lines (domain events).
PAYMENT_EVENTS: Final[dict[str, str]] = {
    "invoice.issued": "Invoice issued",
    "invoice.imported": "Invoice imported as an opening balance",
    "realisation.imported": "Realisation entry imported as an opening balance",
    "invoice.paid": "Invoice paid",
    "invoice.overdue": "Invoice overdue",
    "payment.recorded": "Payment recorded",
    "payment.allocated": "Payment matched to invoices",
    "payment.auto_allocated": "Payment matched for you",
    "payment.reminder_drafted": "Payment reminder drafted",
    "realisation.stage_recorded": "Realisation step recorded",
    "incentive.recorded": "Incentive claim recorded",
    "incentive.blocked": "Incentive claim blocked",
    "incentive.amendment_drafted": "Amendment request drafted for the customs broker",
    "invoice.drafted": "Invoice drafted",
    "invoice.updated": "Draft invoice changed",
    "invoice.cancelled": "Invoice cancelled",
    "invoice.credited": "Invoice settled by credit notes",
    "invoice.reopened": "Invoice reopened",
    "invoice_note.issued": "Credit or debit note issued",
    "invoice_note.updated": "Credit or debit note changed",
    "invoice_note.cancelled": "Credit or debit note cancelled",
    "payment.allocation_reversed": "Payment match undone",
    "fx_rate.updated": "Exchange rate corrected",
    "fx_rate.archived": "Exchange rate archived",
    "remittance.recorded": "Inward remittance recorded",
    "remittance.allocated": "Inward remittance mapped",
    "remittance.allocation_reversed": "Inward remittance mapping undone",
    "certificates.imported": "Realisation certificates imported",
    "realisation.certified": "Realisation completed by its certificate",
    "realisation.cancelled": "Realisation cancelled",
    "workspace.country_packs_changed": "Country packs changed",
    "money.customs_refreshed": "Claims and realisations updated from customs",
}

APPROVAL_REASONING: Final[dict[str, str]] = {
    "reminder_trigger": "Invoice {invoice} for {amount} is {days} days past due.",
    "reminder_trigger_due": "Invoice {invoice} for {amount} is due on {due}.",
    "reminder_reasoning": "{tone}: {count} earlier reminder(s). {pattern}.",
    "reminder_if_approved": "The reminder is sent to {customer}.",
    "amendment_trigger": "{programme} claim for {declaration} is blocked: {blockers}",
    "amendment_reasoning": "The customs broker must correct the declaration before the claim can go ahead.",
    "amendment_if_approved": "The correction request is sent to {broker}. Nothing is filed for you.",
    "amendment_subject": "Correction needed: {declaration} ({programme})",
    "amendment_body": (
        "Dear {greeting},\n\nFor our {programme} claim on {declaration} (shipment {shipment}), "
        "please correct the following:\n{items}\n\nPlease send us the amended declaration "
        "once filed.\n\nKind regards,\n{company}"
    ),
}


# ---------------------------------------------------------------- Smart inbox + Orders AI analysis

INTENT_LABELS: Final[dict[str, str]] = {
    "rfq": "New enquiry (RFQ)",
    "purchase_order": "Purchase order",
    "booking_confirmation": "Booking confirmation",
    "bl_draft": "BL draft",
    "certificate": "Certificate",
    "payment_advice": "Payment advice",
    "query": "Question",
    "commitment": "Promise",
    "complaint": "Complaint",
    "other": "Other",
}

INTAKE: Final[dict[str, str]] = {
    "status_completed": "Read by AI",
    "status_needs_review": "AI couldn't read this one: please check it",
    "status_deferred": "AI reading is queued and will retry shortly",
    "status_held": "Held for review: AI suggestions are paused",
    "link_auto_linked": "Linked by AI",
    "link_needs_linking": "Needs linking",
    "link_already_linked": "Already linked",
    "link_not_linked_held": "Not linked: conversation is held",
    "action_acknowledge": "Send an acknowledgement",
    "action_clarify": "Ask the buyer to fill the gaps",
    "action_quotation": "Send the draft quotation",
    "action_follow_up": "Follow up on the promise",
    "action_reply": "Reply",
    "action_review_attachments": "Check the attached documents",
    "action_link": "Choose the shipment or order",
    "action_record_payment": "Check the suggested payment",
    "no_recipient": "No contact on record for this sender: add one to draft replies",
    "analysis_not_found": "This conversation hasn't been read by AI yet.",
    "draft_failed": "AI couldn't draft this reply. Try a different instruction, or write it yourself.",
    "draft_deferred": "AI drafting is busy right now. Try again in a minute.",
    "thread_held": "This conversation is held for review. Release it before drafting replies.",
    "no_party": "Link this conversation to a customer or supplier before drafting replies.",
    "reply_summary": "Reply to {party}",
    "reply_trigger": "You asked AI to draft a reply",
    "reply_reasoning": "Drafted by AI from your instruction and the conversation",
    "reply_if_approved": "The reply is sent to {contact} from your connected mailbox",
    "ack_summary": "Acknowledge {intent} from {party}",
    "ack_trigger": "New message from {party}: {summary}",
    "ack_reasoning": "Suggested by AI: a short acknowledgement keeps the buyer informed",
    "ack_if_approved": "An acknowledgement is sent to {contact}",
    "follow_up_summary": "Follow up with {party}: {promise}",
    "follow_up_trigger": "{party} promised: {promise} (due {due})",
    "follow_up_reasoning": "Nothing has arrived in this conversation since the promised time",
    "follow_up_if_approved": "A polite reminder is sent to {contact}",
    "clarify_summary": "Ask {party} about {fields}",
    "clarify_trigger": "Requirement {ref} doesn't say: {fields}",
    "clarify_reasoning": "Suggested by AI: these details are needed to quote accurately",
    "quotation_summary": "Send quotation {ref} to {party}",
    "quotation_trigger": "Requirement {ref} from {party}",
    "quotation_reasoning": "Drafted from the requirement with last prices to this buyer and current costs",
    "quotation_if_approved": "The quotation is sent to {contact}",
    "requirement_not_analysed": "This requirement hasn't been analysed by AI yet.",
    "requirement_notes": "Created by AI from a message received on {date}",
}

INTAKE_TEMPLATES: Final[dict[str, str]] = {
    "greeting": "Dear {name},",
    "signoff": "Best regards",
    "ack_purchase_order": (
        "Thank you for your purchase order{ref}. We have received it and will confirm the "
        "details shortly."
    ),
    "ack_complaint": (
        "Thank you for letting us know. We are sorry for the trouble and are looking into it now; "
        "we will come back to you with an update shortly."
    ),
    "ack_payment_advice": (
        "Thank you for the payment advice. We will confirm once the funds are received."
    ),
    "follow_up": (
        "Just following up on your message: {promise}. Could you let us know when we can expect it?"
    ),
    "clarify_intro": (
        "Thank you for your enquiry{ref}. To prepare an accurate quotation, could you please "
        "confirm the following:"
    ),
    "clarify_outro": "We will send the quotation as soon as we have these details.",
    "quotation": (
        "Thank you for your enquiry. Please find our quotation {ref} below.\n\n{lines}\n\n"
        "Incoterm: {incoterm}\nPayment terms: {payment}\nValid until: {valid}\n"
    ),
    "quotation_line": "- {description}: {quantity} {unit} at {price} {currency} per {unit}",
    "quotation_line_unpriced": "- {description}: {quantity} {unit} (price to follow)",
}

REQUIREMENT_FIELD_QUESTIONS: Final[dict[str, str]] = {
    "product": "the exact product you need",
    "grade": "the grade or specification",
    "quantity": "the quantity, with its unit",
    "packing": "the packing you prefer",
    "incoterm": "the delivery terms (Incoterm) and place",
    "delivery_window": "when you need the goods shipped",
    "payment_terms": "your payment terms",
    "documents_requested": "the documents you need with the shipment",
    "destination": "the destination port or city",
    "currency": "the currency for the quotation",
}

TERM_DEVIATIONS: Final[dict[str, str]] = {
    "payment_days": "{requested} days requested vs usual {usual} days",
    "payment_method": "Payment by {requested} requested vs usual {usual}",
    "incoterm": "{requested} requested vs usual {usual}",
    "currency": "Prices in {requested} requested vs usual {usual}",
    "credit_limit": "Open orders {exposure} {currency} already use the {limit} {currency} credit limit",
}

LINK_SIGNALS: Final[dict[str, str]] = {
    "internal_reference": "Our reference is mentioned",
    "container": "Container number matches",
    "booking": "Booking number matches",
    "bill_of_lading": "BL number matches",
    "purchase_order": "PO number matches",
    "invoice": "Invoice number matches",
    "same_party": "Same customer",
    "other_party": "Belongs to another customer",
    "product": "Same product",
    "active": "Open",
    "closed": "Closed or cancelled",
}


# ---------------------------------------------------------------- document drafting (ADR 0052-0053)

COMPOSE: Final[dict[str, str]] = {
    "subject_required": "Choose the shipment or the sales order this document is for.",
    "one_subject": "Choose either a shipment or a sales order, not both.",
    "shipment_required": "A {name} is drafted for a shipment.",
    "shipment_not_found": "Shipment not found.",
    "sales_order_not_found": "Sales order not found.",
    "quotation_not_found": "Quotation not found.",
    "purchase_order_not_found": "Purchase order not found.",
    "record_not_priced": "The {kind} isn't fully priced yet: {missing}.",
    "record_no_lines": "Add lines to the {kind} first.",
    "wrong_subject": "A {name} is drafted from its {subject}.",
    "costs_hidden": "Your role can't see what we pay suppliers.",
    "no_lines": "Add the goods to the shipment first.",
    "no_pi_number": "Issue the proforma invoice number on the sales order first.",
    "not_priced": "The sales order isn't fully priced yet: {missing}.",
    "no_lc": "This shipment has no letter of credit.",
    "no_booking": "Record the booking first.",
    "no_containers": "Add the containers first.",
    "no_dg": "None of the goods on this shipment are dangerous goods.",
    "mixed_currency": "The goods are valued in more than one currency.",
    "unvalued_lines": "Give every line of the shipment a value first.",
    "no_certificate_statements": (
        "There is nothing for this beneficiary certificate to certify: the letter of credit"
        " (46A, 47A) asks for no statement and the buyer's document requirements give no"
        " wording for it. Add the wording to the buyer's requirements, or link the letter of"
        " credit to the shipment."
    ),
    "template_language": (
        "This template prints in '{template_language}', not '{language}'. Pick a template in"
        " that language or leave the language out."
    ),
    "language_unavailable": (
        "Documents can't be printed in '{language}' yet. Available: {available}."
    ),
    "template_not_found": "Template not found.",
    "template_wrong_type": "This template is for a {template_type}, not a {doc_type}.",
    "template_inactive": "This template is switched off.",
    "template_exists": "A template with this type, variant and language already exists.",
    "template_invalid": "The template can't be used: {reason}",
    "template_disagrees": "The template doesn't print these values exactly as in your records: {keys}.",
    "logo_invalid": "The logo must be an uploaded PNG or JPEG of at most {limit_kb} KB.",
    "pdf_failed": "The PDF couldn't be produced. Try again later.",
    "html_only": "Saved as an HTML draft: PDF rendering isn't set up on this server.",
    "stored": "Drafted {name} (version {version})",
    "generated_not_found": "Generated document not found.",
    "no_export": "This document can't be exported as {format}.",
    "summary": "Finalize {name} {number}",
    "trigger": "{name} {number} was drafted from your records.",
    "reasoning": "Every value comes from your master data; the document check ran on the shipment.",
    "reasoning_blocked": "The document check found {count} blocking discrepancy(ies): {rules}. Fix or accept them first.",
    "if_approved": "The document is marked as issued.",
    "blocked": "This document can't be finalized while the document check shows a blocking discrepancy: {rules}.",
    "superseded": "A newer version of this document exists. Finalize that one.",
    "issued": "Issued {name} {number}",
    "ai_quote_used": "Goods description as per the letter of credit (45A), suggested by AI.",
    "ai_quote_rejected": "AI suggestion ignored: the quoted text isn't in the letter of credit.",
    "ai_unavailable": "AI suggestion unavailable; drafted from your records only.",
}

# The consistency view (DOC-09, ADR 0125): column names and the fields FIELD_LABELS lacks.
CONSISTENCY: Final[dict[str, dict[str, str]]] = {
    "columns": {
        "MASTER": "Shipment record",
        "BOOKING": "Booking",
        "LC": "Letter of credit",
        "EXPORT_DECL": "Export declaration",
        "BL_DRAFT": "Bill of lading (draft)",
        "SWB": "Sea waybill",
    },
    "fields": {
        "buyer.name": "buyer",
        "booking.number": "booking number",
        "transport.awb_number": "air waybill number",
        "transport.bl_issue_date": "BL issue date",
        "customs.declaration_number": "declaration number",
        "customs.declaration_date": "declaration date",
        "customs.value": "declared value",
    },
}

FOLLOW_UPS: Final[dict[str, str]] = {
    "not_found": "Follow-up not found.",
    "not_open": "This follow-up is already {status}.",
    "snooze_range": "Snooze for between 1 hour and {days} days.",
    "snooze_one": "Give either a time or a number of hours.",
    "cutoff_title": "{cutoff} for {ref}",
    "missing_title": "{document} for {ref}",
    "commitment_title": "{item} promised for {ref}",
    "commitment_ref": "our recent correspondence",
    "commitment_documents": "documents",
    "commitment_update": "update",
    "owner_notified": "Follow-up needs you: {title}. {count} reminder(s) sent, no answer yet.",
    "no_recipient": "Follow-up needs you: nobody in your contacts to ask about {title}.",
    "suggest_call": "Consider calling {name}{phone} about {title}.",
    "task_owner": "Chase {title}",
    "task_call": "Call {name} about {title}",
    "opened": "Follow-up started: {title}",
    "snoozed": "Follow-up snoozed until {until}: {title}",
    "stopped": "Follow-up stopped: {title}",
    "resolved": "Follow-up done: {title}",
    "step": "Follow-ups: {step} for {title}",
    "reason_memory": "{fact} (confirmed)",
    "reason_contact_preferred": "{name} prefers {channel}",
    "reason_party_preferred": "{party} prefers {channel}",
    "reason_primary": "{name} is the main contact",
    "reason_only_address": "{name} has a {channel} address",
    "reason_tone": "tone {tone}: {relationship}, {count} earlier reminder(s)",
    "reason_language": "writing in {language}",
    "trigger": "{title}: due {due}.",
    "if_approved": "The reminder is sent to {name} by {channel}.",
}

FOLLOW_UP_STEP_LABELS: Final[dict[str, str]] = {
    "reminder": "Send a reminder",
    "firmer": "Send a firmer reminder",
    "notify_owner": "Tell the owner",
    "suggest_call": "Suggest a call",
}

FOLLOW_UP_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "snoozed": "Snoozed",
    "stopped": "Stopped",
    "resolved": "Done",
}

# Reminder messages per language. Placeholders: name, item, ref, due, sender. Keys: greeting
# (+ _warm), one line per follow-up kind, one ask per tone, sign-off and the subject line.
FOLLOW_UP_MESSAGES: Final[dict[str, dict[str, str]]] = {
    "en": {
        "subject": "{item} for {ref}",
        "greeting": "Dear {name},",
        "greeting_warm": "Hello {name},",
        "cutoff": "The {item} cut-off for {ref} is {due}.",
        "missing_document": "We are still waiting for the {item} for {ref}.",
        "commitment": "You let us know that the {item} for {ref} would be ready by {due}.",
        "ask_warm": "Could you please send it when you can? Thank you!",
        "ask_neutral": "Could you please send it, or tell us when we will have it?",
        "ask_firm": "We need it to keep the shipment on schedule. Please send it today or tell us when it will be ready.",
        "ask_urgent": "This is now urgent: without it the shipment may be delayed. Please send it as soon as possible.",
        "sign_off": "Best regards,\n{sender}",
    },
    "es": {
        "subject": "{item} para {ref}",
        "greeting": "Estimado/a {name}:",
        "greeting_warm": "Hola {name}:",
        "cutoff": "El cierre de {item} para {ref} es el {due}.",
        "missing_document": "Seguimos esperando el documento {item} para {ref}.",
        "commitment": "Nos indicó que {item} para {ref} estaría listo el {due}.",
        "ask_warm": "¿Podría enviárnoslo cuando pueda? ¡Gracias!",
        "ask_neutral": "¿Podría enviárnoslo o indicarnos cuándo lo tendremos?",
        "ask_firm": "Lo necesitamos para mantener el embarque en plazo. Envíelo hoy o díganos cuándo estará listo.",
        "ask_urgent": "Ahora es urgente: sin él el embarque puede retrasarse. Envíelo lo antes posible.",
        "sign_off": "Saludos cordiales,\n{sender}",
    },
    "de": {
        "subject": "{item} für {ref}",
        "greeting": "Sehr geehrte/r {name},",
        "greeting_warm": "Hallo {name},",
        "cutoff": "Der {item}-Annahmeschluss für {ref} ist am {due}.",
        "missing_document": "Wir warten noch auf {item} für {ref}.",
        "commitment": "Sie hatten uns mitgeteilt, dass {item} für {ref} bis {due} fertig ist.",
        "ask_warm": "Könnten Sie es uns bitte schicken, sobald es geht? Vielen Dank!",
        "ask_neutral": "Könnten Sie es uns bitte schicken oder sagen, wann wir es erhalten?",
        "ask_firm": "Wir brauchen es, damit die Sendung im Zeitplan bleibt. Bitte schicken Sie es heute oder nennen Sie uns einen Termin.",
        "ask_urgent": "Das ist jetzt dringend: ohne es kann sich die Sendung verzögern. Bitte schicken Sie es so schnell wie möglich.",
        "sign_off": "Mit freundlichen Grüßen\n{sender}",
    },
    "fr": {
        "subject": "{item} pour {ref}",
        "greeting": "Bonjour {name},",
        "greeting_warm": "Bonjour {name},",
        "cutoff": "La date limite {item} pour {ref} est le {due}.",
        "missing_document": "Nous attendons toujours le document {item} pour {ref}.",
        "commitment": "Vous nous aviez indiqué que {item} pour {ref} serait prêt le {due}.",
        "ask_warm": "Pourriez-vous nous l'envoyer dès que possible ? Merci !",
        "ask_neutral": "Pourriez-vous nous l'envoyer ou nous dire quand nous l'aurons ?",
        "ask_firm": "Nous en avons besoin pour tenir le planning de l'expédition. Merci de l'envoyer aujourd'hui ou de nous donner une date.",
        "ask_urgent": "C'est maintenant urgent : sans ce document l'expédition risque d'être retardée. Merci de l'envoyer au plus vite.",
        "sign_off": "Cordialement,\n{sender}",
    },
}


# ---------------------------------------------------------------- live tracking (ADR 0055-0056)

TRACKING: Final[dict[str, str]] = {
    "not_configured": "Live tracking isn't set up for this workspace yet.",
    "provider_unknown": "That tracking provider isn't available.",
    "subscription_not_found": "Tracking subscription not found.",
    "container_not_on_shipment": "That container isn't on this shipment.",
    "ref_required": "Give the container, booking or bill of lading number to track.",
    "already_stopped": "Tracking for this number has already stopped.",
    "webhook_invalid": "Invalid webhook signature.",
    "webhook_unusable": "The webhook body couldn't be read.",
    "exception_not_found": "Exception not found.",
    "exception_closed": "This exception has already been handled.",
    "option_unknown": "That recovery option isn't one of the proposed ones.",
    "exception_kind_unsupported": "Recovery plans can't be made for this kind of problem yet.",
}

TRACKING_STATUS_LABELS: Final[dict[str, str]] = {
    "pending": "Starting",
    "awaiting": "Waiting for the carrier",
    "active": "Tracking",
    "failed": "Couldn't track",
    "stopping": "Stopping",
    "stopped": "Stopped",
}

# DCSA Track & Trace event codes, as shown on the tracking timeline.
TRACKING_EVENT_LABELS: Final[dict[str, str]] = {
    "ARRI": "Vessel arrived",
    "DEPA": "Vessel departed",
    "LOAD": "Loaded on vessel",
    "DISC": "Discharged from vessel",
    "GTIN": "Gated in",
    "GTOT": "Gated out",
    "STUF": "Stuffed",
    "STRP": "Stripped",
    "PICK": "Picked up",
    "DROP": "Delivered",
    "INSP": "Inspected",
    "RSEA": "Resealed",
    "RMVD": "Removed",
    "RECE": "Received",
    "CONF": "Confirmed",
    "ISSU": "Issued",
    "PENU": "Pending update",
    "REJE": "Rejected",
    "CANC": "Cancelled",
}

TRACKING_ALERTS: Final[dict[str, str]] = {
    "departed": "{ref} sailed from {location}",
    "arrived": "{ref} arrived at {location}",
    "rolled": "{ref}: cargo moved to another vessel ({vessel}) — check the plan",
    "etd_slip": "{ref}: departure moved {hours} h later",
    "eta_slip": "{ref}: arrival moved {hours} h later",
    "transshipment_delay": "{ref}: waiting at {location} for {days} days",
    "sailed_before_clearance": "{ref} sailed but export clearance isn't recorded",
    "free_days_expiring": "{ref}: free time at destination ends in {hours} h",
    "free_days_expired": "{ref}: free time at destination has ended — charges are accruing",
}

TRACKING_ALERT_DETAILS: Final[dict[str, str]] = {
    "rolled": "Booked on {booked} but tracking shows {vessel}. Open the exception plan to choose"
    " how to recover.",
    "etd_slip": "The carrier now expects departure at {to} UTC (was {from_} UTC).",
    "eta_slip": "The carrier now expects arrival at {to} UTC (was {from_} UTC).",
    "transshipment_delay": "The container arrived at {location} on {since} UTC and hasn't moved"
    " on since.",
    "sailed_before_clearance": "Record the export clearance so Operations can move to Sailed.",
    "free_days_expiring": "Container {container}: free time ends {at} UTC. Arrange pickup or"
    " return.",
    "free_days_expired": "Container {container}: free time ended {at} UTC.",
}

BUYER_UPDATES: Final[dict[str, str]] = {
    "subject": "Shipment {ref}: {headline}",
    "greeting": "Dear {name},",
    "departed": "Your shipment {ref} has sailed from {location} on {vessel}. Expected arrival:"
    " {eta}.",
    "arrived": "Your shipment {ref} has arrived at {location}.",
    "rolled": "The carrier has moved your shipment {ref} to a later vessel ({vessel}). We are"
    " working on the best way to recover the time and will confirm the new schedule shortly.",
    "eta_slip": "The carrier has updated the arrival of your shipment {ref}: it is now expected"
    " on {eta} (previously {previous}).",
    "transshipment_delay": "Your shipment {ref} is waiting for its connecting vessel at"
    " {location}. We are following up with the carrier and will update you.",
    "closing": "Kind regards,",
    "headline_departed": "sailed",
    "headline_arrived": "arrived",
    "headline_rolled": "change of vessel",
    "headline_eta_slip": "new arrival date",
    "headline_transshipment_delay": "transshipment delay",
    "unknown": "not yet known",
}

TRACKING_REASONING: Final[dict[str, str]] = {
    "trigger": "Live tracking: {alert}",
    "reasoning": "The carrier's tracking data changed in a way the buyer should know about.",
    "if_approved": "The update is sent to {name}.",
}

# ---------------------------------------------------------------- freight quotes (ADR 0057)

FREIGHT: Final[dict[str, str]] = {
    "quote_not_found": "Freight quote not found.",
    "provider_not_found": "Choose a forwarder or carrier from your parties.",
    "provider_wrong_role": "That party isn't a forwarder or a shipping line.",
    "no_providers": "No forwarders or shipping lines with an email contact were found.",
    "no_contact": "{name} has no contact with an email address.",
    "not_received": "This quote hasn't been received yet.",
    "already_booked": "A booking has already been requested for this quote.",
    "expired": "This quote has expired.",
    "currency_mismatch": "All charges must be in the quote currency or a listed currency.",
    "parse_not_a_quote": "The message doesn't look like a freight quote.",
    "parse_failed": "The quote couldn't be read; enter it by hand.",
    "request_subject": "Rate request: {origin} to {destination}, {count} x {equipment}",
    "request_body": "Dear {name},\n\nPlease quote your best rate for {count} x {equipment} from"
    " {origin} to {destination}{when}. Please include ocean freight, all surcharges (BAF, CAF,"
    " PSS ...), origin and destination local charges, free days at destination, transit time and"
    " validity.\n\nKind regards,",
    "request_when": ", cargo ready around {date}",
    "booking_subject": "Booking request: {origin} to {destination}, {count} x {equipment}",
    "booking_body": "Dear {name},\n\nWe accept your quote of {quoted} for {count} x {equipment}"
    " from {origin} to {destination} (valid until {valid}). Please confirm the booking and send"
    " the booking confirmation with cut-offs.\n\nKind regards,",
    "request_reasoning": "A rate is needed for this lane and equipment.",
    "booking_reasoning": "This quote was chosen for the shipment.",
    "if_request_approved": "The rate request is sent to {name}.",
    "if_booking_approved": "The booking request is sent to {name}.",
    "select_summary": "Choose {name}'s quote for {lane}",
    "select_trigger": "Quote from {name} for {lane} recommended for booking.",
    "if_select_approved": "The quote from {name} is marked as chosen and a booking request to"
    " them is drafted for your approval.",
    "selected": "Quote from {name} chosen; booking request drafted",
}

FREIGHT_REASONS: Final[dict[str, str]] = {
    "cheapest": "Lowest landed cost: {amount} {currency}",
    "fastest": "Fastest transit: {days} days",
    "most_free_days": "Most free days at destination: {days}",
    "best_value": "Best value after valuing free days: {amount} {currency}",
    "expired": "Expired on {date}",
    "no_total": "No landed cost: some charges are missing",
    "mixed_currency": "Charges in several currencies; no exchange rate is assumed",
    "other_currency": "Quoted in {currency}; compared quotes are in {target}",
    "no_ocean_freight": "No ocean freight line",
    "needs_review": "Read by AI and not yet checked by a person",
}

# ---------------------------------------------------------------- exception plans (ADR 0057)

EXCEPTION_SUMMARIES: Final[dict[str, str]] = {
    "rolled_container": "{ref}: cargo rolled from {booked} to {vessel}",
    "missed_cutoff": "{ref}: {cutoff} missed",
    "transshipment_delay": "{ref}: stuck at {location}",
    "eta_slip": "{ref}: arrival {hours} h later than planned",
}

RECOVERY_OPTIONS: Final[dict[str, str]] = {
    "next_sailing": "Accept the next sailing",
    "rebook_other_carrier": "Rebook with {provider}",
    "priority_loading": "Ask the carrier for priority loading",
    "late_acceptance": "Ask the carrier to accept the cargo late",
    "inform_buyer": "Tell the buyer the new date",
    "expedite_on_arrival": "Speed up clearance and delivery on arrival",
    "monitor": "Watch and check again in {hours} h",
}

RECOVERY_DETAILS: Final[dict[str, str]] = {
    "next_sailing": "Stay with the carrier on its next vessel. No extra freight; arrival moves"
    " by about {days} day(s).",
    "rebook_other_carrier": "Book the cheapest valid alternative quote ({amount}). Arrival moves"
    " by about {days} day(s).",
    "priority_loading": "Ask the carrier to load on the earliest vessel with priority. Usually a"
    " fee; the delay may be avoided.",
    "late_acceptance": "Ask the carrier to accept late gate-in or documents. A late fee is"
    " common; if refused, the cargo rolls.",
    "inform_buyer": "Share the new arrival date with the buyer now.",
    "expedite_on_arrival": "Pre-arrange customs clearance and the delivery appointment to win"
    " back time at destination.",
    "monitor": "No action yet; check again later.",
}

RECOVERY_TASKS: Final[dict[str, str]] = {
    "next_sailing": "Confirm the new vessel and cut-offs for {ref}",
    "rebook_other_carrier": "Rebook {ref} with {provider} and cancel the old booking",
    "priority_loading": "Follow up on priority loading for {ref}",
    "late_acceptance": "Follow up on late acceptance for {ref}",
    "inform_buyer": "Check the buyer acknowledged the new date for {ref}",
    "expedite_on_arrival": "Arrange clearance and delivery for {ref} before arrival",
    "monitor": "Check tracking again for {ref}",
    "follow_up": "Follow up on the recovery plan for {ref}",
}

# Template wording used when no AI wording is available.
RECOVERY_MESSAGES: Final[dict[str, str]] = {
    "carrier_subject": "{ref}: {topic}",
    "buyer_subject": "Shipment {ref}: schedule update",
    "next_sailing_carrier": "Dear {name},\n\nPlease confirm the next available vessel for"
    " booking {booking}, with the new cut-offs.\n\nKind regards,",
    "rebook_other_carrier_carrier": "Dear {name},\n\nPlease cancel booking {booking}; we are"
    " moving this cargo to another carrier.\n\nKind regards,",
    "rebook_other_carrier_provider": "Dear {name},\n\nWe would like to book {count} x"
    " {equipment} from {origin} to {destination} on your quote. Please confirm the earliest"
    " sailing.\n\nKind regards,",
    "priority_loading_carrier": "Dear {name},\n\nOur cargo on booking {booking} was not"
    " loaded as planned. Please load it with priority on the earliest vessel and confirm any"
    " charge.\n\nKind regards,",
    "late_acceptance_carrier": "Dear {name},\n\nWe will miss the cut-off for booking"
    " {booking}. Please confirm whether you can accept the cargo late, and any fee.\n\nKind"
    " regards,",
    "expedite_on_arrival_carrier": "Dear {name},\n\nPlease help us arrange early release and"
    " delivery for booking {booking} on arrival.\n\nKind regards,",
    "buyer": "Dear {name},\n\nThere is a change to the schedule of shipment {ref}. The new"
    " expected arrival is {eta}. We will keep you updated.\n\nKind regards,",
    "topic_next_sailing": "next sailing",
    "topic_rebook_other_carrier": "booking change",
    "topic_priority_loading": "priority loading request",
    "topic_late_acceptance": "late acceptance request",
    "topic_expedite_on_arrival": "arrival arrangements",
    "reasoning_trigger": "Recovery plan: {summary}",
    "reasoning": "A person chose this recovery option.",
    "if_approved": "The message is sent to {name}.",
}

BUYER_IMPACT_LABELS: Final[dict[str, str]] = {
    "none": "No change for the buyer",
    "minor": "Small delay for the buyer",
    "major": "Significant delay for the buyer",
}


# ---------------------------------------------------------------- Purser, memory, skills

PURSER: Final[dict[str, str]] = {
    "tool_denied": "This isn't available to you in Purser.",
    "tool_blocked_untrusted": (
        "Not run: this answer already read messages or documents from outside the company, so "
        "Purser can't take further steps in it. Ask again in a new message."
    ),
    "not_found": "No such record in this workspace.",
    "draft_waiting": "Drafted and waiting in Approvals: {summary}",
    "memory_waiting": "Suggested for your team to confirm: {text}",
    "rule_waiting": "Suggested rule waiting in Approvals: {title}",
    "no_contact": "{name} has no contact with an {channel} address. Add one in Parties first.",
    "no_prices": "No prices on record for these products yet. Add a quotation first.",
    "price_missing": "Price needed",
    "conversation_not_found": "Conversation not found.",
    "conversation_title": "New conversation",
    "skill_not_active": "That skill has no active version.",
    "trigger": "Asked in Purser: {question}",
    "if_approved_message": "The message is sent to {name}.",
    "if_approved_document": "The {kind} is finalized and kept with your documents.",
    "if_approved_quotation": "The quotation is issued to {name}.",
    "if_approved_rule": "The rule is added to a draft of the rule pack for review.",
    "if_approved_memory": "AI uses this fact in drafts and answers, and cites it.",
    "tool_started": "Looking up {label}",
    "earlier_answer": "Earlier answer (based on messages or documents from outside the company)",
    # --- #51 archive and restore conversations ---
    "conversation_archived": "This conversation is archived. Restore it to keep asking.",
    "conversation_archived_summary": "Archived a Purser conversation",
    "conversation_restored_summary": "Restored a Purser conversation",
}

PURSER_TOOL_LABELS: Final[dict[str, str]] = {
    "search_shipments": "shipments",
    "get_shipment": "the shipment",
    "list_cutoffs": "cut-offs",
    "get_party": "the party",
    "query_metrics": "the numbers",
    "get_receivables": "receivables",
    "get_tracking": "tracking",
    "search_documents": "documents",
    "search_messages": "messages",
    "draft_message": "a draft message",
    "draft_document": "a draft document",
    "draft_quotation": "a draft quotation",
    "propose_rule": "a suggested rule",
    "propose_memory": "a fact to remember",
}

# Modules that aren't part of this workspace yet: tools say so plainly.
PURSER_NOT_AVAILABLE: Final[dict[str, str]] = {
    "receivables": "Payments isn't set up in this workspace yet, so receivables aren't available.",
    "tracking": "Live tracking isn't set up in this workspace yet.",
    "incentives": "Incentive claims aren't available yet: they arrive with Payments.",
    "freight_quotes": "Freight quote comparison isn't available yet: it arrives with Freight quotes.",
}

PURSER_STOPPED: Final[dict[str, str]] = {
    "step_limit": "I stopped here: this needed more steps than I take in one answer. Ask a narrower question.",
    "turn_budget": "I stopped here to keep this answer within its AI budget.",
    "tenant_budget": "I stopped here: today's AI budget for your workspace is used up.",
    "rate_limited": "I'm getting a lot of requests right now. Try again in a minute.",
    "providers_unavailable": "AI is temporarily unavailable. Try again in a minute.",
    "no_answer": "I couldn't put an answer together. Try rephrasing.",
}

MEMORY: Final[dict[str, str]] = {
    "not_found": "Memory not found.",
    "not_proposed": "Only a suggested fact can be confirmed or rejected.",
    "scope_needs_id": "Say which {scope} this is about.",
    "scope_mismatch": "This kind of memory doesn't take that reference.",
    "scope_unknown": "That {scope} doesn't exist.",
    "all_parties": "Across all parties",
    "learned_notify": "{party} wants {value} as {field} — from {count} of your corrections",
    "learned_edit": "{party}: you changed “{before}” to “{after}” in {count} of your corrections",
    "learned_discrepancy": "{rule} on shipments to {country} — fixed {count} times",
    "contradiction": "Two confirmed facts disagree: {a} / {b}. Keep one.",
    "proposed": "Learned from your history: {text}",
    "confirmed": "Confirmed: {text}",
    "rejected": "Rejected: {text}",
    "expired": "Expired: {text}",
}

SKILLS: Final[dict[str, str]] = {
    "not_found": "Skill not found.",
    "version_not_found": "Skill version not found.",
    "name_taken": "A skill with that name already exists.",
    "unknown_tools": "These aren't Purser tools: {tools}.",
    "unknown_suite": "Unknown eval suite: {suite}.",
    "eval_required": "This version hasn't passed its eval suite. Run the evals first.",
    "eval_stale": "This version changed after its evals ran. Run them again.",
    "already_active": "This version is already active.",
    "no_previous": "There's no earlier version that passed its evals to roll back to.",
    "activated": "Skill {name} now uses version {version}",
    "rolled_back": "Skill {name} rolled back to version {version}",
}


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *TRACK_LABELS.values(),
        *(label for states in TRACK_STATE_LABELS.values() for label in states.values()),
        *PHASE_LABELS.values(),
        *TRACK_SOURCE_LABELS.values(),
        *RISK_LABELS.values(),
        *CUTOFF_LABELS.values(),
        *MILESTONE_LABELS.values(),
        *CALENDAR_LABELS.values(),
        *SHIPMENT_EVENTS.values(),
        *SHIPMENT.values(),
        *RISK_REASONS.values(),
        *REMINDERS.values(),
        *REQUIRED_DOC_STATUS_LABELS.values(),
        *_REQUIREMENT_LABELS.values(),
        *PRICING.values(),
        *ORDER_STATUS_LABELS.values(),
        *ORDERS.values(),
        *DOCUMENT_TYPES.values(),
        *SOURCE_LABELS.values(),
        *FIELD_LABELS.values(),
        *RULES.values(),
        *RULE_PACKS.values(),
        *CHECKS.values(),
        *LETTERS_OF_CREDIT.values(),
        *VALIDATION_MESSAGES.values(),
        *FIELD_GROUPS.values(),
        *DOCUMENTS.values(),
        *EXTRACTION.values(),
        *CHECK_WORKFLOW.values(),
        *ACTION_LABELS.values(),
        *RECIPIENT_CLASS_LABELS.values(),
        *LEVEL_LABELS.values(),
        *APPROVAL_STATUS_LABELS.values(),
        *ROUTE_REASON_LABELS.values(),
        *SCAN_FINDING_LABELS.values(),
        *LEVEL_SUGGESTIONS.values(),
        *ACTIVITY.values(),
        *APPROVAL_ERRORS.values(),
        *OUTBOX_ERRORS.values(),
        *OUTBOX_KIND_LABELS.values(),
        *TIMER_KIND_LABELS.values(),
        *EVENT_LINES.values(),
        ACTIVITY_FALLBACK,
        *OPERATIONS.values(),
        *CORRECTIONS.values(),
        *INTEGRATIONS.values(),
        *RISK.values(),
        *INBOX.values(),
        *IMPORTS.values(),
        *IMPORT_FIELD_LABELS.values(),
        *(note for notes in IMPORT_FIELD_NOTES.values() for note in notes.values()),
        *IMPORT_ROW_ERRORS.values(),
        *IMPORT_DUPLICATE_REASONS.values(),
        *IMPORT_TEMPLATES.values(),
        *IMPORT_TEMPLATE_INTROS.values(),
        *IMPORT_KIND_LABELS.values(),
        *OPENING_STATE_CONFLICTS.values(),
        *OPENING_BALANCES.values(),
        *INVOICE_STATUS_LABELS.values(),
        *PAYMENT_STATUS_LABELS.values(),
        *BUCKET_LABELS.values(),
        *INCENTIVE_STATUS_LABELS.values(),
        *RELIEF_STATUS_LABELS.values(),
        *PACK_CAPABILITY_LABELS.values(),
        *PACK_DEPTH_LABELS.values(),
        *MATCH_KIND_LABELS.values(),
        *MATCH_REASONS.values(),
        *PATTERN_LABELS.values(),
        *REMINDER_TONE_LABELS.values(),
        *(t for tpl in REMINDER_TEMPLATES.values() for t in tpl.values()),
        *REALISATION_STATUS_LABELS.values(),
        *PAYMENTS.values(),
        *PAYMENT_EVENTS.values(),
        *APPROVAL_REASONING.values(),
        *INTENT_LABELS.values(),
        *INTAKE.values(),
        *INTAKE_TEMPLATES.values(),
        *REQUIREMENT_FIELD_QUESTIONS.values(),
        *TERM_DEVIATIONS.values(),
        *LINK_SIGNALS.values(),
        *COMPOSE.values(),
        *FOLLOW_UPS.values(),
        *FOLLOW_UP_STEP_LABELS.values(),
        *FOLLOW_UP_STATUS_LABELS.values(),
        *(v for lang in FOLLOW_UP_MESSAGES.values() for v in lang.values()),
        *TRACKING.values(),
        *TRACKING_STATUS_LABELS.values(),
        *TRACKING_EVENT_LABELS.values(),
        *TRACKING_ALERTS.values(),
        *TRACKING_ALERT_DETAILS.values(),
        *BUYER_UPDATES.values(),
        *TRACKING_REASONING.values(),
        *FREIGHT.values(),
        *FREIGHT_REASONS.values(),
        *EXCEPTION_SUMMARIES.values(),
        *RECOVERY_OPTIONS.values(),
        *RECOVERY_DETAILS.values(),
        *RECOVERY_TASKS.values(),
        *RECOVERY_MESSAGES.values(),
        *BUYER_IMPACT_LABELS.values(),
        *PURSER.values(),
        *PURSER_TOOL_LABELS.values(),
        *PURSER_NOT_AVAILABLE.values(),
        *PURSER_STOPPED.values(),
        *MEMORY.values(),
        *SKILLS.values(),
        *ROLE_LABELS.values(),
        *ROLE_DESCRIPTIONS.values(),
        *PERMISSION_LABELS.values(),
        *ACCESS.values(),
        *COMPANY.values(),
        *SETUP.values(),
        *ONBOARDING_STEPS.values(),
        *ONBOARDING_STEP_HINTS.values(),
        *BANK.values(),
        *PAYMENT_TERMS.values(),
        *TALLY.values(),
        *TALLY_SYNC_ERRORS.values(),
        *TALLY_SYNC_KIND_LABELS.values(),
        *TALLY_SYNC_STATUS_LABELS.values(),
        *TALLY_MAPPING_LABELS.values(),
        *TALLY_NARRATIONS.values(),
    ]


# HTTP hardening (ADR 0066).
SECURITY: Final[dict[str, str]] = {
    "too_many_requests": "Too many requests. Try again in {seconds} seconds.",
    "too_many_sign_in_failures": "Too many failed sign-in attempts. Try again in {seconds} seconds.",
}

# Workspace export and deletion (ADR 0068).
DATA_RIGHTS: Final[dict[str, str]] = {
    "owner_only": "Only the workspace owner can export or delete the workspace.",
    "confirmation_mismatch": "Type the workspace name exactly as shown to confirm.",
    "delete_already_scheduled": "Deletion of this workspace is already scheduled.",
    "nothing_to_cancel": "Deletion has already started and can't be cancelled.",
    "delete_not_scheduled": "No deletion of this workspace is scheduled.",
    "export_running": "An export is already being prepared.",
    "request_not_found": "We couldn't find that request.",
    "export_not_ready": "The export isn't ready yet.",
    "export_expired": "This export has expired. Start a new one.",
    "workspace_deleted": "This workspace has been deleted.",
}

# Access and company setup (phase C0, ADR 0077-0079).
ROLE_LABELS: Final[dict[str, str]] = {
    "owner": "Owner",
    "admin": "Admin",
    "sales": "Sales",
    "operations": "Operations",
    "purchasing": "Purchasing",
    "finance": "Finance",
    "viewer": "Viewer",
}

ROLE_DESCRIPTIONS: Final[dict[str, str]] = {
    "owner": "Everything, including billing, workspace export and deletion.",
    "admin": "Runs the workspace: settings, users, automations. Doesn't move money or see full "
    "bank numbers.",
    "sales": "Enquiries, quotations, sales orders and the documents that go with them.",
    "operations": "Shipments, bookings, documents and customs.",
    "purchasing": "Suppliers, purchase orders and supplier bank details (verified by finance).",
    "finance": "Invoices, payments, bank accounts, approvals of money and bank-detail checks.",
    "viewer": "Reads everything they're shown; changes nothing.",
}

PERMISSION_LABELS: Final[dict[str, str]] = {
    "tenant:read": "See the workspace",
    "tenant:manage": "Manage the workspace",
    "members:manage": "Invite and manage users",
    "audit:read": "Read the audit log",
    "master:read": "See parties and products",
    "master:write": "Change parties and products",
    "trade:read": "See orders and shipments",
    "trade:write": "Change orders and shipments",
    "documents:write": "Create and change documents",
    "approvals:decide": "Approve or reject actions",
    "automations:manage": "Configure automations",
    "finance:read": "See invoices, payments and costs",
    "finance:write": "Record payments and change money settings",
    "integrations:manage": "Connect email, WhatsApp and other services",
    "settings:manage": "Change company settings",
    "workspace:data": "Export or delete the workspace",
    "bank:reveal": "See full bank account numbers",
    "bank:write": "Add and change party bank accounts",
    "bank:verify": "Verify party bank accounts",
    "records:archived": "See and restore archived records",
    "documents:finalize": "Finalise documents",
    "screening:decide": "Clear or confirm sanctions screening matches",
    "screening:authorise": "Authorise a trade with a confirmed sanctions match",
}

ACCESS: Final[dict[str, str]] = {
    "invitation_not_found": "Invitation not found.",
    "invitation_open": "{email} already has an open invitation.",
    "already_member": "{email} is already a member of this workspace.",
    "invitation_closed": "This invitation is already {status}.",
    "owner_invite_owner_only": "Only an owner can invite another owner.",
    "invited": "Invited {email} as {role}",
    "invitation_revoked": "Revoked the invitation for {email}",
    "invitation_lapsed": "Invitation for {email} closed ({status}) before inviting again",
    "invitation_accepted": "{email} joined as {role}",
    "member_not_found": "Member not found.",
    "last_owner": "A workspace needs at least one owner.",
    "remove_owner_owner_only": "Only an owner can remove another owner.",
    "remove_self": "You can't remove yourself. Ask another owner or admin.",
    "member_removed": "Removed {name} from the workspace",
    "profile_updated": "Profile updated",
    "signature_updated": "Signature updated",
    "timezone_invalid": "{value} is not a time zone we know (use an IANA name like Asia/Kolkata).",
    "limits_updated": "Approval limits updated",
    "role_limit_duplicate": "Set one limit per role ({role} appears twice).",
    "below_margin_floor": "The margin of {margin}% is below the workspace's floor of {floor}%. "
    "Raise the price or ask an owner to lower the floor.",
    "payment_threshold_owner": "Payments of {amount} or more need the owner's approval.",
    "role_limit_owner": "Owners approve without a limit.",
    "not_linked": "This workspace isn't linked to a sign-in organization yet, so invitations "
    "can't be sent.",
    "invitation_revoked_join": "{email} joined through a revoked invitation; access stays off",
}

COMPANY: Final[dict[str, str]] = {
    "updated": "Company details updated",
    "logo_updated": "Logo updated",
    "letterhead_updated": "Letterhead updated",
    "image_too_large": "The image is larger than {limit_kb} KB.",
    "image_not_image": "Upload a PNG or JPEG image.",
    "image_size": "The image must be between {min} and {max} pixels on each side.",
    "image_rejected": "The image was rejected by the security scan.",
    "signatory_member_unknown": "Signatory {name} isn't a member of this workspace.",
    "signatory_default_one": "Mark exactly one signatory as the default.",
    "registration_not_found": "Registration not found.",
    "registration_invalid": "{message}",
    "registration_duplicate": "This {name} is already recorded.",
    "registration_single": "Only one live {name} can be recorded. Archive the old one first.",
    "registration_dates": "The expiry date can't be before the start date.",
    "registration_expiry_required": "{name} expires: add its expiry date.",
    "registration_document_not_found": "The linked document wasn't found.",
    "registration_added": "Added {name} {number}",
    "registration_updated": "Updated {name} {number}",
    "registration_archived": "Archived {name} {number}",
    "registration_expiring_task": "Renew {name} {number} (expires {date})",
    "registration_expired_task": "{name} {number} expired on {date}: renew it",
    "registration_expiring_detail": "Registrations that lapse can stop exports and incentive "
    "claims. Upload the renewed certificate and update the expiry date.",
    "tax_id_type_unknown": "{type} is not a tax id used in {country}. Use one of: {allowed}.",
    "tax_id_invalid": "{type}: {message}",
    "tax_ids_invalid": "{count} tax ids need attention.",
}

BANK: Final[dict[str, str]] = {
    "account_not_found": "Bank account not found.",
    "number_required": "Add the account number or the IBAN.",
    "account_number_invalid": "An account number has 4 to 34 letters and digits.",
    "ifsc_invalid": "An IFSC has 11 characters: 4 letters, a zero, then 6 letters or digits.",
    "iban_invalid": "This IBAN is not valid: {message}",
    "swift_invalid": "This SWIFT/BIC is not valid (8 or 11 characters: bank, country, location).",
    "added": "Added bank account {label}",
    "updated": "Updated bank account {label}",
    "archived": "Archived bank account {label}",
    "default_set": "{label} is now the default {currency} account",
    "verified": "Verified bank account {label} ({method})",
    "verification_reset": "Bank details changed: {label} needs verifying again",
    "verify_permission": "Only finance or an owner can verify bank accounts.",
    "verify_second_person": "Someone other than the person who entered or last changed these "
    "bank details must verify them.",
    "already_verified": "This bank account is already verified.",
    "archived_account": "This bank account is archived.",
    "payee_not_verified": "The supplier's bank account {label} isn't verified. A second person "
    "must verify it before money can go to it.",
    "payee_recently_changed": "The supplier's bank account {label} changed less than {hours} "
    "hours ago. Wait, and confirm the change by phone, before paying.",
    "payee_missing": "Choose the supplier's verified bank account for this payment.",
    "payee_wrong_party": "That bank account belongs to another party.",
    "change_approval_reasoning": "Bank details are never changed or trusted automatically.",
}

PAYMENT_TERMS: Final[dict[str, str]] = {
    "not_found": "Payment term not found.",
    "name_taken": "A payment term called {name} already exists.",
    "in_use": "{count} parties use this payment term as their default. Change them first.",
    "percent": "Each part of a payment term needs a percentage between 0 and 100.",
    "days_required": "LC usance, D/A and open account need a number of days.",
    "days_not_allowed": "LC at sight and D/P are paid on presentation: remove the days.",
    "label_required": "Describe each milestone.",
    "total": "The parts of a payment term must add up to 100%.",
    "empty": "Add at least one part to the payment term.",
    "added": "Added payment term {name}",
    "updated": "Updated payment term {name}",
    "archived": "Archived payment term {name}",
    "archived_term": "Payment term {name} is archived; pick another.",
}

# Shared record framework: files, tasks, comments, history, notifications, exports, search and
# archiving on every record (ADRs 0074-0076).
RECORDS: Final[dict[str, str]] = {
    "untitled": "Untitled record",
    "no_access": "You don't have access to this kind of record.",
    "subject_not_found": "We couldn't find that record.",
    "subject_archived": "This record is archived. Restore it first.",
    "subject_pair": "Set the record type and id together.",
}

SUBJECT_LABELS: Final[dict[str, str]] = {
    "party": "Party",
    "product": "Product",
    "requirement": "Enquiry",
    "quotation": "Quotation",
    "sales_order": "Sales order",
    "purchase_order": "Purchase order",
    "shipment": "Shipment",
    "document": "Document",
    "letter_of_credit": "Letter of credit",
    "invoice": "Invoice",
    "payment": "Payment",
    "message_thread": "Conversation",
    "task": "Task",
    "contact": "Contact",
    "address": "Address",
    "rule_pack": "Rule pack",
    "document_template": "Template",
    "saved_view": "Saved view",
    "company_registration": "Registration",
    # Parts of a container that keep it from being removed (ADR 0090).
    "container_content": "Cargo in the container",
    "packing_list_package": "Packing-list packages",
    "vgm_declaration": "VGM declaration",
    "invoice_note": "Credit or debit note",
    "inward_remittance": "Inward remittance",
    "realisation_certificate": "Realisation certificate",
    "price_list": "Price list",
}

ARCHIVE: Final[dict[str, str]] = {
    "blocked": "This is still used by open work. Finish or cancel it first.",
    "not_archived": "This record isn't archived.",
    "admins_only": "Only workspace admins can see archived records.",
    "sku_taken": "Another product already uses this SKU. Change one of them first.",
    "code_taken": "Another rule pack already uses this code. Change one of them first.",
    "template_taken": "Another template already has this type, variant and language.",
}

TASKS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that task.",
    "item_not_found": "We couldn't find that checklist item.",
    "too_many_items": "A checklist can have up to {limit} items.",
    "assignee_not_member": "The assignee must be an active member of this workspace.",
    "remind_in_past": "Pick a reminder time in the future.",
    "not_a_record": "Tasks can't be added to a task.",
    "reminder_title": "Reminder: {title}",
    "reminder_body": "Due {due}",
    "reminder_body_no_due": "No due date",
}

TASK_PRIORITY_LABELS: Final[dict[str, str]] = {
    "low": "Low",
    "normal": "Normal",
    "high": "High",
    "urgent": "Urgent",
}

TASK_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "in_progress": "In progress",
    "waiting_external": "Waiting on someone else",
    "blocked": "Blocked",
    "done": "Done",
    "cancelled": "Cancelled",
}

COMMENTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that comment.",
    "not_author": "Only the person who wrote a comment can edit it.",
    "cannot_remove": "Only the author or a workspace admin can remove a comment.",
    "mention_not_member": "You can only mention active members of this workspace.",
    "empty": "Write something first.",
}

FILES: Final[dict[str, str]] = {
    "link_not_found": "We couldn't find that file on this record.",
    "already_linked": "This file is already on that record.",
    "document_not_found": "We couldn't find that document.",
    "from_document": "Attached to the record",
}

INTERACTIONS: Final[dict[str, str]] = {
    "contact_not_found": "We couldn't find that contact.",
    "future": "An interaction can't be logged more than a day ahead.",
}

INTERACTION_KIND_LABELS: Final[dict[str, str]] = {
    "call": "Call",
    "meeting": "Meeting",
    "visit": "Visit",
    "email": "Email",
    "whatsapp": "WhatsApp",
    "follow_up": "Follow-up",
    "note": "Note",
}

NOTIFICATIONS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that notification.",
    "unknown_kind": "Unknown notification type: {kind}.",
    "digest_subject": "EximFlow: {count} updates for you",
    "digest_intro": "Here is what happened since your last summary:",
    "digest_line": "- {title}",
    "email_footer": "Change which emails you get in Settings > Profile > Notifications.",
    "preferences_updated": "Notification preferences updated",
}

NOTIFICATION_KIND_LABELS: Final[dict[str, str]] = {
    "task_assigned": "Task assigned to you",
    "task_reminder": "Task reminders",
    "mention": "Mentions",
    "approval_waiting": "Approvals waiting for you",
    "cutoff_near": "Cut-offs coming up",
    "payment_overdue": "Overdue payments",
    "shipment_alert": "Shipment alerts",
    "export_ready": "Exports ready",
    "ai_allowance": "AI allowances",
    "expiry_reminder": "KYC files and registrations expiring",
    "integration_failed": "Integrations that stopped working",
}

# Titles and bodies of notifications, by kind. Placeholders: {actor}, {record}, {title} ...
NOTIFICATION_TEXT: Final[dict[str, dict[str, str]]] = {
    "task_assigned": {"title": "{actor} assigned you a task", "body": "{title} · {record}"},
    "task_reminder": {"title": "Reminder: {title}", "body": "{record} · {due}"},
    "mention": {"title": "{actor} mentioned you", "body": "{record}: {excerpt}"},
    "approval_waiting": {"title": "Approval waiting: {summary}", "body": "{record}"},
    "cutoff_near": {"title": "{record}: {cutoff} in {hours} hours", "body": "{cutoff_at}"},
    "payment_overdue": {"title": "Invoice {record} is overdue", "body": "{label}"},
    "shipment_alert": {"title": "{record}: {alert}", "body": ""},
    "export_ready": {"title": "Your export is ready", "body": "{resource}: {rows} rows"},
    "ai_allowance": {"title": "{meter}: {state}", "body": "{used} of {included} {unit} · {next}"},
    "integration_failed": {"title": "{integration} stopped working", "body": "{detail}"},
}

# Shipment alerts when a person changes the shipment's status (ADR 0071), with the reason when
# one was given (holding and cancelling need one).
SHIPMENT_STATUS_ALERTS: Final[dict[str, str]] = {
    "on_hold": "Put on hold",
    "open": "Resumed",
    "cancelled": "Cancelled",
    "closed": "Closed",
}
SHIPMENT_STATUS_ALERT_REASON = "{alert}: {reason}"

NOTIFICATION_ACTOR_FALLBACK = "Someone"
NOTIFICATION_AI_ACTOR = "EximFlow AI"

EXPORTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that export.",
    "unknown_column": "These columns can't be exported: {columns}.",
    "unknown_filter": "These filters don't apply to this list: {filters}.",
    "too_many_rows": "This export has {rows} rows; the limit is {limit}. Narrow the filters.",
    "no_rows": "Nothing matches these filters.",
    "failed": "The export couldn't be created. Try again.",
    "not_ready": "The export isn't ready yet.",
    "expired": "This export has expired. Start a new one.",
}

EXPORT_RESOURCE_LABELS: Final[dict[str, str]] = {
    "parties": "Parties",
    "products": "Products",
    "shipments": "Shipments",
    "quotations": "Quotations",
    "sales_orders": "Sales orders",
    "invoices": "Invoices",
    "price_lists": "Price lists",
    "report": "Report",
}

EXPORT_COLUMNS: Final[dict[str, str]] = {
    "id": "ID",
    "ref": "Number",
    "legal_name": "Legal name",
    "display_name": "Trade name",
    "roles": "Roles",
    "country": "Country",
    "default_currency": "Currency",
    "payment_terms_days": "Payment terms (days)",
    "credit_limit_amount": "Credit limit",
    "credit_limit_currency": "Credit limit currency",
    "website": "Website",
    "is_active": "Active",
    "sku": "SKU",
    "name": "Name",
    "description": "Description",
    "category": "Category",
    "hs_code": "HS code",
    "unit": "Unit",
    "net_weight_per_unit": "Net weight per unit",
    "weight_unit": "Weight unit",
    "origin_country": "Country of origin",
    "is_dg": "Dangerous goods",
    "trade_direction": "Direction",
    "customer": "Customer",
    "phase": "Phase",
    "ops_state": "Operations",
    "documents_state": "Documents",
    "money_state": "Money",
    "regulatory_state": "Regulatory",
    "mode": "Mode",
    "pol": "Port of loading",
    "pod": "Port of discharge",
    "destination_country": "Destination country",
    "incoterm": "Incoterm",
    "incoterm_place": "Incoterm place",
    "etd": "ETD",
    "eta": "ETA",
    "value_amount": "Value",
    "value_currency": "Value currency",
    "risk_level": "Risk",
    "status": "Status",
    "currency": "Currency",
    "total_amount": "Total",
    "valid_until": "Valid until",
    "pi_number": "PI number",
    "customer_po_number": "Customer PO",
    "order_date": "Order date",
    "issue_date": "Issue date",
    "due_date": "Due date",
    "outstanding_amount": "Outstanding",
    "kind": "Kind",
    "created_at": "Created",
    # Products and price lists (ADRs 0082, 0083).
    "customs_description": "Customs description",
    "technical_name": "Technical name",
    "cas_number": "CAS number",
    "grade": "Grade",
    "valid_from": "Valid from",
    "valid_to": "Valid to",
    "countries": "Countries",
}

# ---------------------------------------------------------------- reports (RPT-01…09, ADR 0109)

REPORTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that report.",
    "not_available": "This report doesn't apply to your workspace's country.",
    "no_access": "Your role can't open this report.",
    "unknown_filter": "These filters don't apply to this report: {filters}.",
    "unknown_group": "This report can't be grouped by {group}.",
    "unknown_sort": "This report can't be sorted by {sort}.",
    "filters_json": "Filters must be a JSON object.",
    "filters_too_large": "The filters are too large.",
    "filter_id": "{filter}: give the record's id.",
    "filter_code": "{filter}: give a valid code.",
    "filter_option": "{filter}: choose from the listed options.",
    "filter_flag": "{filter}: use true or false.",
    "filter_text": "{filter}: use at most 200 characters.",
    "filter_dates": "{filter}: give from and to dates (YYYY-MM-DD), from on or before to.",
    "bad_cursor": "This page link is no longer valid. Reload the report.",
    "pdf_too_many_rows": (
        "A PDF of this report would have {rows} rows; the limit is {limit}. "
        "Narrow the filters or export to Excel."
    ),
    "columns_hidden": "Your role can't export these columns: {columns}.",
    "export_hidden": "This export has columns your role can no longer see.",
    "export_refused": (
        "The export was stopped: the person who asked for it can no longer run this report."
    ),
    "missing_rates": (
        "Base-currency figures are blank for {currencies}: record a rate (Settings > FX rates)."
    ),
    "total": "Total",
    "subtotal": "Subtotal",
    "none": "(none)",
    "about_sheet": "About",
    "generated": "Generated",
    "as_of": "As of",
    "time_zone": "Times in",
    "base_currency": "Base currency",
    "filters": "Filters",
    "group_by": "Grouped by",
    "sort": "Sorted by",
    "rates": "Exchange rates used",
    "rate_line": "1 {currency} = {rate} {base} ({date}, {source})",
    "no_filters": "None",
    "rows": "Rows",
    "customs_currency_value": "{value} (customs currency)",
    "yes": "Yes",
    "no": "No",
    "report": "Report",
    "workspace": "Workspace",
    # --- #603 saved view state, groups only
    "unknown_view_column": "These columns aren't in this report: {columns}.",
    "group_by_required": "Choose a grouping to get group totals.",
    "too_many_groups": (
        "This grouping has more than {max} groups. Narrow the filters or choose another grouping."
    ),
    # --- end #603
}

REPORT_TITLES: Final[dict[str, str]] = {
    "order-book": "Order book",
    "shipment-register": "Shipment register",
    "pending-documents": "Pending documents",
    "receivables-ageing": "Receivables ageing",
    "realisation-pending": "Realisation pending",
    "incentives-pending": "Incentives pending",
    "export-register": "Export register",
}

REPORT_DESCRIPTIONS: Final[dict[str, str]] = {
    "order-book": (
        "Open sales-order lines: ordered, shipped and balance quantity and value, "
        "and how late they are against the latest ship date."
    ),
    "shipment-register": (
        "Every shipment with its status tracks, dates, ports, parties, booking and BL."
    ),
    "pending-documents": (
        "Required documents not yet approved or waived on open shipments, by owner and due date."
    ),
    "receivables-ageing": (
        "Open invoices by how late they are, in the invoice currency and the base currency."
    ),
    "realisation-pending": (
        "Export invoices whose proceeds aren't fully received or certified yet, by deadline."
    ),
    "incentives-pending": "Open incentive claims by programme, status and amount.",
    "export-register": (
        "Every export invoice with its customs declaration, port, buyer, HS codes, value, "
        "transport document and realisation."
    ),
}

REPORT_COLUMNS: Final[dict[str, str]] = {
    "order_ref": "Order",
    "customer": "Customer",
    "customer_po": "Customer PO",
    "order_status": "Order status",
    "line_no": "Line",
    "product": "Product",
    "sku": "SKU",
    "unit": "Unit",
    "ordered_qty": "Ordered",
    "cancelled_qty": "Cancelled",
    "shipped_qty": "Shipped",
    "balance_qty": "Balance",
    "unconverted_units": "Units not converted",
    "currency": "Currency",
    "unit_price": "Unit price",
    "balance_value": "Balance value",
    "balance_value_base": "Balance value (base)",
    "latest_ship_date": "Ship by",
    "days_late": "Days late",
    "supplier": "Supplier",
    "unit_cost": "Unit cost",
    "balance_cost": "Balance cost",
    "margin_pct": "Margin %",
    "shipment_ref": "Shipment",
    "trade_direction": "Direction",
    "consignee": "Consignee",
    "status": "Status",
    "phase": "Phase",
    "ops_state": "Operations",
    "documents_state": "Documents",
    "money_state": "Money",
    "regulatory_state": "Regulatory",
    "mode": "Mode",
    "pol": "Port of loading",
    "pod": "Port of discharge",
    "destination_country": "Destination",
    "incoterm": "Incoterm",
    "etd": "ETD",
    "eta": "ETA",
    "forwarder": "Forwarder",
    "carrier": "Carrier",
    "customs_broker": "Customs broker",
    "booking_number": "Booking",
    "vessel": "Vessel",
    "voyage": "Voyage",
    "bl_number": "BL / AWB",
    "containers": "Containers",
    "risk_level": "Risk",
    "delay_hours": "Delay (hours)",
    "value_currency": "Value currency",
    "value": "Value",
    "owner": "Owner",
    "document": "Document",
    "document_type": "Document type",
    "provider": "Provided by",
    "stage": "Needed by",
    "level": "Level",
    "due_at": "Due",
    "overdue": "Overdue",
    "days_to_due": "Days to due",
    "doc_cutoff": "Documents cut-off",
    "note": "Note",
    "invoice_ref": "Invoice",
    "customer_country": "Country",
    "issue_date": "Invoice date",
    "due_date": "Due date",
    "days_overdue": "Days overdue",
    "bucket": "Ageing",
    "outstanding": "Outstanding",
    "bucket_current": "Not due yet",
    "bucket_1_30": "1-30 days",
    "bucket_31_60": "31-60 days",
    "bucket_61_90": "61-90 days",
    "bucket_90_plus": "Over 90 days",
    "lc_secured": "Under LC",
    "outstanding_base": "Outstanding (base)",
    "base_rate": "Rate to base",
    "base_rate_date": "Rate date",
    "invoice_date": "Invoice date",
    "declaration_number": "Declaration number",
    "declaration_date": "Declaration date",
    "port": "Customs office",
    "invoice_value": "Invoice value",
    "received": "Received",
    "awaiting_certificate": "Awaiting certificate",
    "deadline": "Deadline",
    "days_left": "Days left",
    "progress": "Realisation",
    "programme": "Programme",
    "blockers": "Blockers",
    "blocker": "First blocker",
    "expected": "Expected",
    "claimed": "Claimed",
    "pending": "Pending",
    "claim_deadline": "Claim by",
    "scrip_ref": "Credit reference",
    "broker": "Customs broker",
    "buyer_country": "Buyer country",
    "cleared_on": "Cleared on",
    "hs_codes": "HS codes",
    "fob_currency": "Declared currency",
    "fob_value": "Declared value",
    "fob_base_currency": "Customs currency",
    "fob_base": "Declared value (customs currency)",
    "fob_rate": "Customs exchange rate",
    "bl_date": "BL date",
    "realised": "Realised",
    "realisation": "Realisation",
    "certificate_number": "Realisation certificate",
    "certificate_date": "Certificate date",
}

REPORT_FILTERS: Final[dict[str, str]] = {
    "customer_id": "Customer",
    "product_id": "Product",
    "supplier_id": "Supplier",
    "shipment_id": "Shipment",
    "owner_id": "Owner",
    "currency": "Currency",
    "order_status": "Order status",
    "latest_ship_date": "Ship by",
    "late_only": "Late only",
    "trade_direction": "Direction",
    "status": "Status",
    "phase": "Phase",
    "ops_state": "Operations",
    "documents_state": "Documents",
    "money_state": "Money",
    "regulatory_state": "Regulatory",
    "mode": "Mode",
    "pol": "Port of loading",
    "pod": "Port of discharge",
    "destination_country": "Destination",
    "etd": "ETD",
    "eta": "ETA",
    "risk_level": "Risk",
    "provider": "Provided by",
    "stage": "Needed by",
    "level": "Level",
    "overdue_only": "Overdue only",
    "due_at": "Due",
    "bucket": "Ageing",
    "due_date": "Due date",
    "lc_secured": "Under LC only",
    "rate_source": "Rate source",
    "progress": "Realisation",
    "deadline": "Deadline",
    "invoice_date": "Invoice date",
    "programme": "Programme",
    "claim_deadline": "Claim by",
    "blocked_only": "Blocked only",
    "declaration_date": "Declaration date",
    "port": "Customs office",
    "realisation": "Realisation",
    "missing_declaration": "Without a customs declaration",
    "q": "Search",
}

REPORT_GROUPS: Final[dict[str, str]] = {
    "customer": "Customer",
    "product": "Product",
    "order": "Order",
    "currency": "Currency",
    "ship_month": "Ship-by month",
    "order_status": "Order status",
    "supplier": "Supplier",
    "phase": "Phase",
    "status": "Status",
    "ops_state": "Operations",
    "documents_state": "Documents",
    "money_state": "Money",
    "regulatory_state": "Regulatory",
    "pol": "Port of loading",
    "pod": "Port of discharge",
    "destination_country": "Destination",
    "etd_month": "ETD month",
    "risk_level": "Risk",
    "mode": "Mode",
    "forwarder": "Forwarder",
    "carrier": "Carrier",
    "owner": "Owner",
    "shipment": "Shipment",
    "provider": "Provided by",
    "stage": "Needed by",
    "document_type": "Document",
    "bucket": "Ageing",
    "due_month": "Due month",
    "customer_country": "Country",
    "progress": "Realisation",
    "deadline_month": "Deadline month",
    "port": "Customs office",
    "programme": "Programme",
    "invoice_month": "Invoice month",
    "realisation": "Realisation",
}

REPORT_OPTIONS: Final[dict[str, dict[str, str]]] = {
    "trade_direction": {"export": "Export", "import": "Import"},
    "mode": {
        "sea": "Sea",
        "air": "Air",
        "road": "Road",
        "rail": "Rail",
        "multimodal": "Multimodal",
    },
    "provider": {
        "us": "Us",
        "supplier": "Supplier",
        "buyer": "Buyer",
        "forwarder": "Forwarder",
        "carrier": "Carrier",
        "broker": "Customs broker",
        "authority": "Authority",
        "inspection_agency": "Inspection agency",
        "insurer": "Insurer",
        "bank": "Bank",
    },
    "stage": {
        "planning": "Planning",
        "booking": "Booking",
        "docs": "Documents",
        "customs": "Customs",
        "at_sea": "Sailing",
        "arrived": "Arrival",
        "payment": "Payment",
    },
    "level": {"mandatory": "Mandatory", "conditional": "Conditional"},
    "progress": {
        "not_received": "Nothing received",
        "part_received": "Part received",
        "awaiting_certificate": "Awaiting certificate",
        "complete": "Complete",
    },
    "rate_source": {"reference": "Reference", "bank": "Bank", "manual": "Manual"},
}

SEARCH: Final[dict[str, str]] = {
    "too_short": "Type at least 2 characters.",
    "no_match": "Nothing has that number.",
}

MATCHED_ON_LABELS: Final[dict[str, str]] = {
    "ref": "Number",
    "name": "Name",
    "trade_name": "Trade name",
    "sku": "SKU",
    "pi_number": "PI number",
    "customer_po_number": "Customer PO",
    "booking_number": "Booking number",
    "container_number": "Container number",
    "bl_number": "BL number",
    "transport_document_number": "BL / AWB number",
    "doc_number": "Document number",
    "lc_number": "LC number",
    "buyer_reference": "Buyer reference",
    "bank_reference": "Bank reference",
}

# History (W-06): field labels for audit changes not named elsewhere.
HISTORY_FIELD_LABELS: Final[dict[str, str]] = {
    "archived_at": "Archived",
    "assignee_user_id": "Assignee",
    "due_at": "Due",
    "remind_at": "Reminder",
    "priority": "Priority",
    "status": "Status",
    "title": "Title",
    "detail": "Details",
    "label": "Label",
    "body": "Text",
    "legal_name": "Legal name",
    "display_name": "Trade name",
    "name": "Name",
    "email": "Email",
    "phone": "Phone",
    "is_primary": "Primary",
    "is_default": "Default",
    "kind": "Kind",
    "line1": "Address line 1",
    "line2": "Address line 2",
    "city": "City",
    "region": "Region",
    "postal_code": "Postal code",
    "country": "Country",
}

RECORD_EVENT_LINES: Final[dict[str, str]] = {
    "task.created": "Task added: {title}",
    "task.updated": "Task updated: {title}",
    "task.archived": "Task removed: {title}",
    "task.restored": "Task restored: {title}",
    "task.reminder_due": "Task reminder: {title}",
    "comment.created": "Comment added",
    "comment.updated": "Comment edited",
    "comment.archived": "Comment removed",
    "file.linked": "File attached: {file_name}",
    "file.unlinked": "File removed: {file_name}",
    "file.updated": "File label changed: {file_name}",
    "interaction.logged": "Logged: {kind_label}",
    "export.requested": "Export requested: {resource_label}",
    "export.completed": "Export ready: {resource_label}",
    "export.failed": "Export failed: {resource_label}",
    "party.archived": "Party archived",
    "party.restored": "Party restored",
    "product.archived": "Product archived",
    "product.restored": "Product restored",
    "contact.archived": "Contact archived",
    "contact.restored": "Contact restored",
    "rule_pack.archived": "Rule pack archived",
    "rule_pack.restored": "Rule pack restored",
    "document_template.archived": "Template archived",
    "document_template.restored": "Template restored",
}
EVENT_LINES.update(RECORD_EVENT_LINES)


# ---------------------------------------------------------------- documents as records (ADR 0094/0095)

DOCUMENT_RECORDS: Final[dict[str, str]] = {
    "locked": "This document is finalised. Revise it to make a new version.",
    "not_current": "A newer version of this document exists. Open the latest one.",
    "generated_field": (
        "This is a generated document: change {fields} through its data or its record."
    ),
    "duplicate": "This record already has a current {name}. Archive or replace that one first.",
    "link_missing": "We couldn't find the {what} to link this document to.",
    "issuer_missing": "We couldn't find that issuer among your parties.",
    "updated": "Changed the details of {name}",
    "archived": "Archived {name}",
    "archived_cancel": "The document was archived.",
    "queued_message": "A message waiting to be sent attaches this document. Undo it or wait.",
    "subject_conflict": "Choose either a record (subject) or a shipment, order or purchase order.",
    "finalized": "Finalised {name} {number}",
    "finalize_received_blocked": "Resolve or accept the blocking findings first: {rules}.",
    "revised": "Revised {name} {number} (version {version}): {reason}",
    "revise_upload": (
        "This document was received, not generated. Upload the corrected file as a new version."
    ),
    "revise_not_final": "Only a finalised document is revised. Edit this draft's data instead.",
    "not_generated": "Only documents generated here have data behind them.",
    "data_saved": "Changed the data of {name} {number}",
    "override_path": "{path} can't be changed here.",
    "override_unknown": "{path} isn't part of this document's data.",
    "override_invalid": "These values don't fit the document: {paths}.",
    "override_reverted": "Back to master data",
    "against_other": "Compare versions of the same document.",
    "against_missing": "This document has no earlier version to compare with.",
    "dropped_overrides": "Dropped changes that no longer apply: {paths}.",
}

# ---------------------------------------------------------------- messages from records (ADR 0096)

MESSAGES: Final[dict[str, str]] = {
    "sent_by_person": "Sent by a person",
    "first_contact": (
        "This is the first message to {names}. Confirm that you want to write to them."
    ),
    "contact_missing": "That contact isn't one of {party}'s contacts.",
    "party_missing": "We couldn't find that party.",
    "no_address": "{name} has no {channel} in your contacts.",
    "whatsapp_one": "A WhatsApp message goes to one contact at a time.",
    "whatsapp_one_file": "A WhatsApp message carries one file. Send the others by email.",
    "whatsapp_window_file": (
        "{name} hasn't written to you on WhatsApp in the last 24 hours, so files can't be sent "
        "there now. Send them by email."
    ),
    "whatsapp_file_type": (
        "WhatsApp takes PDF, Word, Excel and PowerPoint files and JPEG or PNG images. Send "
        "{name} by email."
    ),
    "whatsapp_file_too_large": "{name} is too large for WhatsApp ({limit_mb} MB at most).",
    "whatsapp_caption": "With a file, a WhatsApp message is at most {limit} characters.",
    "whatsapp_window": (
        "{name} hasn't written to you on WhatsApp in the last 24 hours. Use a message template "
        "that WhatsApp has approved."
    ),
    "whatsapp_no_subject": "WhatsApp messages have no subject.",
    "attachment_missing": "We couldn't find one of the attached documents.",
    "attachment_superseded": "{name} has a newer version. Attach the latest one.",
    "attachment_archived": "{name} is archived and can't be sent.",
    "attachments_too_large": "The attachments are larger than {limit_mb} MB in total.",
    "body_required": "Write the message or choose a template.",
    "missing_fields": "The message still needs: {fields}.",
    "send_at_past": "Choose a time in the future.",
    "send_at_far": "Messages can be scheduled up to {days} days ahead.",
    "template_channel": "This template is for {channel} messages.",
    "summary_record": "{channel} to {party} from {record}",
    "summary": "{channel} to {party}",
    "trigger": "{name} wrote this message from {record}.",
    "reasoning": "Written and checked by a person; sent from the record.",
    "if_approved": "It goes to {contacts} after the undo window.",
    "queued": "Queued a message to {party}",
    "thread_no_party": "Link this conversation to a party first, so the reply goes to its contacts.",
    "thread_no_contact": "None of {party}'s contacts can be reached on {channel}.",
    "reply_subject": "Re: {subject}",
    "log_subject_kind": "The communication log covers records, not {kind}.",
    "channel_email": "Email",
    "channel_whatsapp": "WhatsApp",
    "bad_cursor": "This page link is no longer valid. Reload the list.",
}

MESSAGE_STATUS_LABELS: Final[dict[str, str]] = {
    "scheduled": "Scheduled",
    "queued": "Waiting to send",
    "sending": "Sending",
    "sent": "Sent",
    "failed": "Not sent",
    "cancelled": "Undone",
    "received": "Received",
}

MESSAGE_TEMPLATES: Final[dict[str, str]] = {
    "not_found": "Message template not found.",
    "name_taken": "Another message template already has this name.",
    "invalid": "The template can't be used: {reason}",
    "unknown_fields": "These merge fields don't exist: {fields}.",
    "whatsapp_needs_language": "Give the WhatsApp template's language too.",
    "email_only_subject": "Only email templates have a subject.",
    "wrong_subject": "This template is for {kinds}.",
    "created": "Added message template {name}",
    "updated": "Changed message template {name}",
    "archived": "Archived message template {name}",
    "missing": "[missing: {field}]",
}

MESSAGE_PURPOSE_LABELS: Final[dict[str, str]] = {
    "quote_cover": "Quotation cover",
    "si_to_forwarder": "Shipping instructions to forwarder",
    "shipment_advice": "Shipment advice",
    "payment_reminder": "Payment reminder",
    "document_cover": "Documents cover",
    "general": "General",
}

INBOX_ACTIONS: Final[dict[str, str]] = {
    "assignee_not_member": "Assign the conversation to an active member who can see it.",
    "assigned": "Assigned the conversation to {name}",
    "unassigned": "Unassigned the conversation",
    "archived": "Archived the conversation",
    "unarchived": "Moved the conversation back to the inbox",
    "read": "Marked the conversation as read",
    "unread": "Marked the conversation as unread",
    "attachment_not_found": "Attachment not found.",
    "attachment_not_stored": "This attachment hasn't been downloaded yet. Try again shortly.",
    "attachment_risky": "This attachment was flagged as unsafe and can't be saved.",
    "attachment_saved": "Saved {name} from a message",
}
# ---------------------------------------------------------------- customs, LC and bank (C4)

SUBJECT_LABELS.update(
    {"customs_declaration": "Customs declaration", "bank_submission": "Bank submission"}
)
MATCHED_ON_LABELS.update({"declaration_number": "Declaration number"})

# Declaration validation (ADR 0098). Pack-specific messages live in the pack.
CUSTOMS_ISSUES: Final[dict[str, str]] = {
    "line_duplicate": "Two lines have the same line number.",
    "number_and_date": "Give the declaration number and its date together.",
    "number_format": "{label} doesn't look right: {hint}.",
    "number_unusual": "{label} is unusual ({hint}); check it against the filed copy.",
    "office_required": "{label} is needed once the declaration is filed.",
    "office_format": "{label} doesn't look right: {hint}.",
    "rate_required": "Give the exchange rate used on the declaration.",
    "base_value_mismatch": (
        "Value times rate is {expected} {currency}; the value in {currency} doesn't match."
    ),
    "lines_total_mismatch": "The lines add up to {total}; the declaration says {value}.",
    "field_unknown": "{key} isn't a field of this declaration.",
    "field_required": "{label} is required.",
    "field_invalid": "{label} must be {hint}.",
}

CUSTOMS: Final[dict[str, str]] = {
    # customs job and checklist (CUS-02/03)
    "job_saved": "{ref}: customs broker job saved",
    "document_not_found": "One of those documents doesn't exist in this workspace.",
    "broker_not_found": "Choose a customs broker from your parties.",
    "broker_role": "That party isn't marked as a customs broker; add the role to it first.",
    "checklist_source": "Upload the checklist file or choose a document we already hold (one).",
    "checklist_duplicate": "This file is already checklist version {version}.",
    "checklist_added": "{ref}: customs checklist version {version} received",
    "checklist_not_found": "Checklist version not found.",
    "checklist_decided": "This checklist version has already been decided.",
    "checklist_not_latest": "A newer checklist version exists; review that one.",
    "checklist_approved": "{ref}: customs checklist version {version} approved",
    "checklist_returned": (
        "{ref}: customs checklist version {version} returned with {count} correction(s)"
    ),
    # declarations (CUS-01/04/05)
    "declaration_not_found": "Customs declaration not found.",
    "shipment_not_found": "Choose a shipment from this workspace.",
    "declaration_type_unknown": "{code} isn't a declaration type for {country}.",
    "declaration_direction": "A {name} isn't used on {direction} shipments.",
    "declaration_invalid": "Some fields of the {name} need attention.",
    "number_taken": "Declaration {number} of that date is already recorded.",
    "product_not_found": "One of those products doesn't exist in this workspace.",
    "declaration_added": "{label} recorded for {ref}",
    "declaration_updated": "{label} updated ({ref})",
    "declaration_cleared": (
        "This declaration is cleared: its number, date and type can't change. Record an "
        "amendment instead."
    ),
    "declaration_cancelled_closed": "This declaration is cancelled and can't be changed.",
    "declaration_not_filed": "Record the declaration's number and date before its events.",
    "event_kind_unknown": "{kind} isn't an event of a {name}.",
    "event_ref_required": "Give the {label}.",
    "event_before_declaration": "The event can't be dated before the declaration.",
    "event_before_clearance": "The goods can't exit before customs cleared them.",
    "event_in_future": "The event can't be dated in the future.",
    "already_cleared": "Clearance is already recorded for this declaration.",
    "not_cleared": "Record the clearance before the exit.",
    "already_exited": "The exit is already recorded for this declaration.",
    "event_recorded": "{event}: {label} ({ref})",
    "cancel_after_clearance": (
        "A cleared declaration can't be cancelled here; record an amendment with customs."
    ),
    "declaration_cancelled": "{label} cancelled: {reason}",
}
_REQUIREMENT_LABELS.update(
    {
        "customs:filed": "a customs declaration filed",
        "customs:cleared": "customs clearance recorded on the declaration",
        "bank:lodged": "the documents lodged with a bank",
    }
)

LC_STATUS_LABELS: Final[dict[str, str]] = {
    "draft_received": "Draft received",
    "received": "Received",
    "under_review": "Under review",
    "amendment_requested": "Amendment requested",
    "accepted": "Accepted",
    "utilized": "Utilised",
    "expired": "Expired",
    "closed": "Closed",
    "cancelled": "Cancelled",
}

LC_LIFECYCLE: Final[dict[str, str]] = {
    "updated": "LC {number}: terms edited",
    "moved": "LC {number}: {status}",
    "lc_closed": "LC {number} is {status}; it can't be changed.",
    "dates": "The latest shipment and issue dates can't be after the expiry date.",
    "illegal_transition": "An LC that is {status} can't move to {to}.",
    "reason_required": "Give a reason to cancel the LC.",
    "has_drawings": "Bank submissions are drawn under this LC; cancel or refuse them first.",
    "open_drawings": (
        "Bank submissions under this LC are still open; settle or refuse them before closing."
    ),
    "not_expired": "This LC hasn't reached its expiry date yet.",
    "clause_unknown": "These clauses aren't on this LC: {keys}.",
    "clause_twice": "Each clause can be decided once.",
    "amend_needs_wording": "Say what the clause should say (or why) when asking for an amendment.",
    "risk_needs_comment": "Say why the risk is acceptable.",
    "scrutiny_saved": (
        "LC {number}: scrutiny saved ({ok} OK, {amend} to amend, {accept_risk} risk accepted)"
    ),
    "link_target_not_found": "Choose a sales order or shipment from this workspace.",
    "link_exists": "This LC is already linked to that record.",
    "link_not_found": "Link not found.",
    "link_in_use": (
        "Bank submissions under this LC cover that shipment; cancel or refuse them first."
    ),
    "linked": "LC {number}: linked to a {kind}",
    "unlinked": "LC {number}: unlinked from a {kind}",
}

LC_SCRUTINY_FLAGS: Final[dict[str, str]] = {
    "soft_clause": "Controlled by the applicant (a soft clause): consider an amendment",
    "presentation_period_short": "Presentation period shorter than 21 days (UCP 600 art. 14(c))",
    "presentation_window_short": (
        "Less time between the latest shipment date and expiry than the presentation period"
    ),
    "expiry_passed": "The expiry date has passed",
    "latest_shipment_passed": "The latest shipment date has passed",
    "transhipment_prohibited": "Transhipment not allowed: check the routing with the carrier",
}

BANK_ROUTE_LABELS: Final[dict[str, str]] = {
    "lc": "Under LC",
    "dp": "D/P (documents against payment)",
    "da": "D/A (documents against acceptance)",
    "direct": "Direct to buyer",
}

BANK_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "submitted": "Submitted to bank",
    "forwarded": "Forwarded by bank",
    "accepted": "Accepted",
    "settled": "Settled",
    "refused": "Refused",
    "cancelled": "Cancelled",
}

DISCREPANCY_RESOLUTION_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "waiver_sought": "Waiver sought",
    "corrected": "Corrected",
    "waived": "Waived",
    "refused": "Refused",
}

BANK_SUBMISSIONS: Final[dict[str, str]] = {
    "not_found": "Bank submission not found.",
    "created": "Bank submission {ref} recorded ({route})",
    "updated": "Bank submission {ref} updated",
    "moved": "Bank submission {ref}: {status}",
    "accepted": "Bank submission {ref}: accepted, matures {maturity}",
    "locked": (
        "This bill is with the bank: only its reference, the counterparty bank, notes and "
        "documents can change."
    ),
    "required": "{field} can be changed but not removed.",
    "illegal_transition": "A bill that is {status} can't move to {to}.",
    "use_acceptance": "Record the acceptance with its date and maturity.",
    "reason_required": "Give a reason.",
    "date_required": "Give the date.",
    "future_date": "The date can't be in the future.",
    "acceptance_not_applicable": (
        "Only usance bills (D/A, or a tenor after sight) that are with the bank are accepted."
    ),
    "acceptance_before_submission": "The bill can't be accepted before it was submitted.",
    "open_discrepancies": "{count} discrepancy(ies) are still open; resolve them first.",
    "bank_not_found": "Choose the bank from your parties.",
    "bank_role": "That party isn't marked as a bank; add the role to it first.",
    "drawee_not_found": "Choose the drawee from your parties.",
    "account_not_found": "Choose one of the company's bank accounts.",
    "shipment_not_found": "Choose shipments from this workspace.",
    "document_not_found": "One of those documents doesn't exist in this workspace.",
    "document_twice": "Each document once.",
    "lc_not_found": "Choose a letter of credit from this workspace.",
    "lc_currency": "A bill under this LC is drawn in {currency}.",
    "lc_amount_exceeded": "This LC has {available} {currency} left to draw.",
    "discrepancy_not_found": "Discrepancy not found.",
    "discrepancy_not_presented": (
        "Discrepancies are recorded once the documents are with the bank."
    ),
    "discrepancy_before_submission": "A discrepancy can't be dated before the submission.",
    "discrepancy_added": "Bank submission {ref}: discrepancy recorded",
    "discrepancy_updated": "Bank submission {ref}: discrepancy {status}",
    "discrepancy_resolved": "This discrepancy is resolved and can't change.",
    "fee_currency": "A discrepancy fee needs its currency (and a currency its amount).",
    "resolved_before_raised": "A discrepancy can't be resolved before it was raised.",
    "resolved_on_open": "An open discrepancy has no resolution date.",
    "presented_after_expiry": "Presented after the LC expired on {expiry} (UCP 600 art. 6(e)).",
    "late_presentation": (
        "Presented later than {days} days after shipment ({deadline}, UCP 600 art. 14(c))."
    ),
    "maturity_task": "{ref} matures today: check the proceeds with the bank",
    "maturity_detail": "The bill was accepted; follow up with the bank if the proceeds aren't in.",
}
TIMER_KIND_LABELS.update({"bank_submission.maturity": "a bank bill reaching maturity"})

# Sanctions and denied-party screening (ADRs 0234, 0235).
SCREENING: Final[dict[str, str]] = {
    "unresolved": (
        "{names} may match a sanctions or denied-party list. An owner or finance person must "
        "review the match and clear or confirm it with a reason before you {action}."
    ),
    "confirmed_hold": (
        "{names} is confirmed as a match on a sanctions or denied-party list. You can't "
        "{action} unless an owner authorises the trade with its licence or legal basis."
    ),
    "action_confirm_order": "confirm this order",
    "action_finalize_document": "finalise this document",
    "action_finalize_invoice": "finalise this invoice",
    "match_not_found": "Screening match not found.",
    "screening_not_found": "Screening not found.",
    "match_superseded": (
        "A newer screening of this party replaced this match. Review the party's latest screening."
    ),
    "reason_short": "Give a reason of at least {min} characters; it is kept with the decision.",
    "no_lists": "No sanctions list is loaded yet, so nothing was screened.",
    "screened_clear": "Screened {name} against {lists}: no match",
    "screened_hits": "Screened {name} against {lists}: {count} possible match(es) to review",
    "decided_cleared": "Cleared {list} entry {ref} ({listed}) for {name}: {reason}",
    "decided_confirmed": "Confirmed {list} entry {ref} ({listed}) as {name}: {reason}",
    "decided_authorised": (
        "Authorised trade with {name}, confirmed as {list} entry {ref} ({listed}), under "
        "{reference}: {reason}"
    ),
    "authorise_owner_only": "Only an owner can authorise a trade with a confirmed listed party.",
    "authorisation_reference_required": (
        "Name the licence, general licence or legal basis that permits this trade."
    ),
    "check_official": (
        "Lists are copies of the publishers' files. Check the official publication before "
        "acting on a match."
    ),
}
TIMER_KIND_LABELS.update({"screening.rescreen": "a sanctions re-screen after a list update"})
EVENT_LINES.update(
    {
        "party.screened": "Sanctions screening: {match_count} possible match(es)",
        "screening_match.decided": "Sanctions match {decision}",
    }
)

# Workspace setup (ADRs 0119-0120): tax-id review, onboarding, two-factor policy, screening.
SETUP: Final[dict[str, str]] = {
    "tax_ids_flagged": "Tax ids flagged for review: {types}",
    "tax_ids_rechecked": "Tax ids rechecked",
    "onboarding_step_unknown": "{step} is not an onboarding step.",
    "onboarding_step_required": "{label} can't be skipped: documents need the company's details.",
    "onboarding_step_incomplete": "{label} isn't finished yet: {missing}",
    "onboarding_completed": "Onboarding step completed: {label}",
    "onboarding_skipped": "Onboarding step skipped: {label}",
    "two_factor_required": (
        "This workspace requires two-factor sign-in. Turn on two-factor authentication in your "
        "account security settings, then sign in again."
    ),
    "two_factor_enable_first": (
        "Turn on two-factor authentication for your own account and sign in with it before "
        "requiring it for everyone."
    ),
    "security_updated": "Sign-in security changed",
    "sso_note": (
        "Single sign-on (SAML or OIDC) is set up for your company's email domain by EximFlow "
        "support in the sign-in provider; contact support to connect your identity provider."
    ),
    "jurisdiction_restricted": (
        "EximFlow can't be offered to companies in {jurisdiction} because of international "
        "sanctions. If this is wrong, contact support."
    ),
    "jurisdiction_review": "Workspace flagged for a sanctions review: {jurisdiction}",
    "workspace_refused": (
        "This workspace couldn't be opened because of international sanctions. If this is wrong, "
        "contact support."
    ),
}

ONBOARDING_STEPS: Final[dict[str, str]] = {
    "company": "Company details",
    "registrations": "Registrations",
    "bank": "Bank account",
    "team": "Team",
    "data_import": "Import data",
    "channels": "Email and WhatsApp",
    "trade_lanes": "Trade lanes",
}

# What a step still needs (shown when it isn't done, and in 409 onboarding_step_incomplete).
ONBOARDING_STEP_HINTS: Final[dict[str, str]] = {
    "company.legal_name": "add the company's legal name",
    "company.address": "add the registered address",
    "company.country": "choose the company's country",
    "company.currency": "choose the base currency",
    "registrations": "add at least one registration (tax id, export licence...)",
    "bank": "add the bank account buyers pay into",
    "team": "invite a colleague",
    "data_import": "import or add your parties and products",
    "channels": "connect an email or WhatsApp account",
    "trade_lanes": "install the document rules for your trade lanes",
}

EVENT_LINES.update(
    {
        "party.tax_ids_flagged": "Tax ids flagged for review",
        "onboarding.step_completed": "Onboarding: {label} done",
        "onboarding.step_skipped": "Onboarding: {label} skipped",
        "workspace.security_updated": "Sign-in security changed",
    }
)
# ---------------------------------------------------------------- desks (ADR 0210 §4, ADR 0211)

DESK_NAMES: Final[dict[str, str]] = {
    "documentation": "Documentation desk",
    "logistics": "Logistics desk",
    "collections": "Collections desk",
    "sales": "Sales desk",
}

DESK_CASE_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Working",
    "paused": "Paused",
    "closed": "Closed",
}

DESK_TURN_STATUS_LABELS: Final[dict[str, str]] = {
    "completed": "Done",
    "stale": "Record changed meanwhile: planned again",
    "deferred": "Waiting to try again",
    "failed": "Something went wrong",
    "skipped": "Nothing done",
    "needs_review": "Needs a person to look",
}

DESK_TRIGGER_LABELS: Final[dict[str, str]] = {
    "opened": "Record created",
    "event": "Something changed on the record",
    "timer": "Planned check",
    "person": "Asked by a person",
    "replan": "Planned again after a change",
    "handoff": "Handed over by another desk",
}

DESK_PROVENANCE_LABELS: Final[dict[str, str]] = {
    "person": "Entered by a person",
    "master_data": "From your master data",
    "deterministic": "Worked out from your records",
    "external_system": "From a carrier or bank system",
    "ai_trusted_input": "Suggested by AI from your records",
    "ai_untrusted_input": "Read by AI from an outside message or document",
}

DESK_OUTCOME_LABELS: Final[dict[str, str]] = {
    "done": "Done",
    "unchanged": "Already done",
    "proposed": "Sent to Approvals",
    "enqueued": "Started",
    "waiting": "Waiting",
    "deferred": "Later",
    "not_selected": "Not now",
    "refused": "Refused",
    "failed": "Failed",
    "rolled_back": "Undone: the record changed meanwhile",
}

DESK_REASONS: Final[dict[str, str]] = {
    "daily_cap": "Reached today's limit of {limit} looks at this record; it continues tomorrow.",
    "paused": "Paused by a person.",
    "closed": "Nothing left to do on this record.",
    "feature_off": "This desk is turned off.",
    "desk_unavailable": "This desk isn't available here.",
    "over_budget": "This record's AI budget for the month is used up; working in the default order.",
    "snapshot_too_large": "Too much to weigh at once; working in the default order.",
    "no_selector": "Working in the default order.",
    "stale_record": "The record changed while AI was planning; it planned again.",
    "unknown_candidate": "AI picked a step that wasn't offered; nothing was done.",
    "duplicate_choice": "AI picked the same step twice; nothing was done.",
    "two_for_one_item": "AI picked two steps for one item; nothing was done.",
    "deferred_past_deadline": "AI tried to put a step off past its deadline; nothing was done.",
    "no_valid_output": "AI's answer couldn't be used; nothing was done.",
    "providers_unavailable": "AI couldn't be reached; it tries again shortly.",
    "plan_failed": "Something went wrong while planning; it tries again on the next change.",
}

DESK_ERRORS: Final[dict[str, str]] = {
    "not_found": "Nothing found for this desk and record.",
    "command_not_allowed": "AI isn't allowed to make this change.",
    "command_refused_line": "{actor} was refused: {command}",
    "bad_command": "AI asked for a change that isn't valid.",
    "version_unknown": "AI tried to change a record it hadn't read.",
    "stale_record": "The record changed after AI read it. AI will look again.",
    "record_changed": "The record changed after AI suggested this. Reject it; AI suggests again "
    "if it's still needed.",
    "record_change_not_allowed": "AI can't suggest this kind of change.",
    "already_paused": "AI is already paused on this record.",
    "not_paused": "AI isn't paused on this record.",
    "closed": "Nothing is left for AI on this record.",
    "desk_unavailable": "This desk isn't available in this workspace.",
    "handoff_to_itself": "A desk can't hand work to itself.",
}

DESK_ACTIVITY: Final[dict[str, str]] = {
    "opened": "{desk} started working on this record",
    "paused": "{desk} paused",
    "resumed": "{desk} resumed",
    "woken": "{desk} asked to look now",
    "closed": "{desk} finished: nothing left to do",
    "turn": "{desk}: {status}",
    "handoff": "{source} handed this to the {target}",
}
# ---------------------------------------------------------------- money gaps (ADR 0121-0123)

MONEY: Final[dict[str, str]] = {
    # Advances against orders (ADR 0121).
    "advance_not_found": "We couldn't find that advance.",
    "advance_order_not_agreed": (
        "Hold an advance for an order once its proforma is issued or it is confirmed (not a "
        "draft, closed or cancelled order)."
    ),
    "advance_other_customer": "This payment came from another customer than the order's.",
    "advance_exceeds_payment": "That is more than is left on the payment ({left}).",
    "advance_proforma_invalid": "Choose an issued proforma invoice of this order.",
    "advance_proforma_currency": "Proforma {invoice} is in {currency}; answer it with a {currency} advance.",
    "advance_proforma_exceeds": "That is more than is still due on proforma {invoice}.",
    "proforma_takes_advance": (
        "{invoice} is a proforma invoice: hold the payment as an advance for its order instead."
    ),
    "advance_released": "This advance was released.",
    "advance_nothing_left": "Everything on this advance is already applied.",
    "advance_exceeds_left": "These lines add up to more than is left on the advance ({left}).",
    "advance_other_order": (
        "{invoice} belongs to another order. Release the advance and hold it for that order "
        "instead."
    ),
    "advance_needs_commercial": "Apply an advance to commercial invoices; {invoice} is a proforma.",
    "advance_applied": "Undo the applications of this advance before releasing it.",
    "application_not_found": "We couldn't find that application of the advance.",
    "application_reversed": "This application is already undone.",
    "use_advance_undo": "Undo this application from its advance.",
    # Payments out (ADR 0122).
    "outgoing_payment_not_found": "We couldn't find that payment.",
    "payee_not_found": "Choose the payee from your parties.",
    "payee_role": (
        "Payments out go to suppliers and service providers; {party} is only on the buyer side."
    ),
    "purchase_order_not_found": "Choose a purchase order from this workspace.",
    "purchase_order_not_issued": (
        "Pay against a purchase order once it is issued (not a draft or cancelled order)."
    ),
    "payee_not_supplier": "That purchase order is with another supplier.",
    "exceeds_purchase_order": (
        "That would pay more than the purchase order total ({left} left to pay)."
    ),
    "outgoing_payment_locked": (
        "This payment is recorded: only its notes and references can change. Cancel it and "
        "record it again to change the rest."
    ),
    "outgoing_payment_cancelled": "This payment is cancelled.",
    "outgoing_illegal_transition": "A {status} payment can't become {to}.",
    "nothing_changed": "Nothing to change.",
    "party_not_found": "We couldn't find that party.",
    # Realised FX (ADR 0123).
    "range_order": "The start date must be on or before the end date.",
    "range_too_large": "Too many matches in that period; choose a shorter one.",
}

MONEY_LABELS: Final[dict[str, str]] = {
    "no_shipment": "Not on a shipment",
    "payment_of": "Payment of {date}",
}

ADVANCE_STATUS_LABELS: Final[dict[str, str]] = {
    "held": "Held",
    "partially_applied": "Partly applied",
    "applied": "Applied",
    "released": "Released",
}

OUTGOING_PAYMENT_STATUS_LABELS: Final[dict[str, str]] = {
    "drafted": "Draft",
    "recorded": "Recorded",
    "cancelled": "Cancelled",
}

OUTGOING_PAYMENT_KIND_LABELS: Final[dict[str, str]] = {
    "advance": "Advance",
    "payment": "Payment",
}

OUTGOING_PAYMENT_METHOD_LABELS: Final[dict[str, str]] = {
    "bank_transfer": "Bank transfer",
    "cheque": "Cheque",
    "card": "Card",
    "cash": "Cash",
    "other": "Other",
}

STATEMENT_LINE_LABELS: Final[dict[str, str]] = {
    "invoice": "Invoice {ref}",
    "debit_note": "Debit note {ref}",
    "credit_note": "Credit note {ref}",
    "receipt": "Payment received for {ref}",
    "bank_charges": "Bank charges allowed on {ref}",
    "advance_received": "Advance received for {ref}",
    "advance_applied": "Advance applied to {ref}",
    "unmatched_receipt": "Payment received, not yet matched",
}

FX_BASIS_LABELS: Final[dict[str, str]] = {
    "base": "Base currency",
    "stored": "Rate the invoice was booked at",
    "rate_table": "Recorded exchange rate",
    "bank_conversion": "The bank's conversion",
}

REALISED_FX_STATUS_LABELS: Final[dict[str, str]] = {
    "computed": "Computed",
    "booked_rate_missing": "Add the rate on the invoice date",
    "realised_rate_missing": "Add the rate on the payment date",
}

REALISED_FX_KIND_LABELS: Final[dict[str, str]] = {
    "receipt": "Payment",
    "advance": "Advance applied (no gain or loss)",
}

DASHBOARD_PERIOD_LABELS: Final[dict[str, str]] = {
    "month": "This month",
    "quarter": "This quarter",
    "year": "This financial year",
}

PROCEEDS_SOURCE_LABELS: Final[dict[str, str]] = {
    "invoice": "Not paid yet",
    "realisation": "Paid; realisation not complete",
}

ALERT_SEVERITY_LABELS: Final[dict[str, str]] = {
    "critical": "Act now",
    "warning": "Needs attention",
    "info": "For information",
}

ALERTS: Final[dict[str, str]] = {
    "overdue_90_plus": "{count} invoice(s) more than 90 days overdue",
    "overdue": "{count} invoice(s) overdue",
    "shipment_blocking": "{ref}: {reason}",
    "shipment_blocking_no_reason": "{ref} is blocked",
    "proceeds_deadline_passed": "{count} export(s) past the deadline to realise proceeds",
    "proceeds_deadline_near": "{count} export(s) must realise proceeds within {days} days",
    "approvals_waiting": "{count} approval(s) waiting more than a day",
    "fx_rates_missing": "Add exchange rates to {base} for {currencies} to see totals in {base}",
    "receipts_unmatched": "{count} payment(s) received but not matched to invoices",
    "advance_on_closed_order": "{count} advance(s) held on closed or cancelled orders",
}

PAYMENT_EVENTS.update(
    {
        "advance.held": "Payment held as an advance for an order",
        "advance.applied": "Advance applied to invoices",
        "advance.application_reversed": "Advance application undone",
        "advance.released": "Advance released",
        "outgoing_payment.drafted": "Payment out drafted",
        "outgoing_payment.updated": "Payment out changed",
        "outgoing_payment.recorded": "Payment out recorded",
        "outgoing_payment.cancelled": "Payment out cancelled",
    }
)
SUBJECT_LABELS.update({"outgoing_payment": "Payment out"})


# ---------------------------------------------------------------- sell extras (ADRs 0136-0138)

SUBJECT_LABELS.update({"sample": "Sample"})
MATCHED_ON_LABELS.update({"tracking_number": "Tracking number"})
DOCUMENT_TYPES.update({"LC_TERMS": "LC terms sheet"})
TIMER_KIND_LABELS.update({"sample.feedback_due": "asking a buyer for feedback on a sample"})
LC_SCRUTINY_FLAGS.update(
    {
        "terms_sheet_deviation": "Differs from the terms sheet we sent the buyer",
        "not_in_terms_sheet": "Not in the terms sheet we sent the buyer: check we can comply",
    }
)

# One line per difference between a buyer's PO and the quotation (ADR 0136).
BUYER_PO_DIFFERENCES: Final[dict[str, str]] = {
    "currency": "The PO is in {ordered}; we quoted in {quoted}.",
    "incoterm": "The PO says {ordered}; we quoted {quoted}.",
    "payment_method": "The PO's payment method is {ordered}; we quoted {quoted}.",
    "incoterm_place": "The PO names the place as “{ordered}”; we quoted “{quoted}”.",
    "payment_terms": "The PO's payment terms read “{ordered}”; we quoted “{quoted}”.",
    "ship_date_new": "The PO asks for shipment by {ordered}; the order has no latest date yet.",
    "ship_date_earlier": "The PO asks for shipment by {ordered}, before the order's {quoted}.",
    "partial_shipment_allowed": "The PO doesn't allow partial shipments; the order does.",
    "transhipment_allowed": "The PO doesn't allow transhipment; the order does.",
    "line_not_quoted": "PO line {n} isn't on {ref}.",
    "line_not_ordered": "Quoted line {q} ({description}) isn't on the PO.",
    "matched_by_position": "PO line {n} names no product or code; it was matched to line {q} by position.",
    "line_product": "PO line {n} names a different product from quoted line {q}.",
    "unit_incompatible": "PO line {n} is in {ordered}, which can't be compared with {quoted}.",
    "unit_converted": "PO line {n} is in {ordered}; compared with the quoted {quoted} after conversion.",
    "quantity": "PO line {n} orders {ordered}; we quoted {quoted}.",
    "price_lower": "PO line {n} pays {ordered}, less than the quoted {quoted}.",
    "price_higher": "PO line {n} pays {ordered}, more than the quoted {quoted}.",
    "line_amount": "PO line {n}'s amount isn't the quantity times the price ({expected}).",
    "total": "The PO's total isn't the sum of its lines ({expected}).",
    "document_not_planned": "The PO asks for “{name}”, which isn't among the documents planned.",
    "document_unknown": "The PO asks for “{name}”: check what it is and that we can provide it.",
    "marking": "The PO gives marking instructions: follow them on the packing.",
    "quotation_expired": "The PO is dated after the quotation's validity ({until}).",
}

BUYER_PO_DECISION_LABELS: Final[dict[str, str]] = {
    "pending": "Waiting for a decision",
    "accepted": "Accepted as in the PO",
    "rejected": "Buyer asked to amend the PO",
}

BUYER_PO: Final[dict[str, str]] = {
    "not_found": "Buyer PO not found.",
    "none": "No buyer PO has been captured on this order.",
    "superseded": "A newer capture of the buyer's PO replaced this one.",
    "order_closed": "The sales order is {status}: its buyer PO can't change.",
    "document_not_found": "That document isn't on this sales order.",
    "document_archived": "That document is archived.",
    "document_not_ready": "The document is still being prepared. Try again in a moment.",
    "document_no_text": "No text could be read from this document. Type the PO's terms instead.",
    "read_failed": "The PO couldn't be read. Type its terms instead.",
    "not_a_po": "This document doesn't look like a purchase order.",
    "difference_unknown": "Difference {id} isn't on this buyer PO.",
    "difference_resolved": "That difference no longer applies.",
    "difference_info": "Information only: no decision is needed for this difference.",
    "difference_twice": "Decide each difference once.",
    "reject_needs_note": "Say what the buyer must change.",
    "differences_open": (
        "The buyer's PO differs from the quotation: decide each difference before confirming "
        "({pending} waiting, {rejected} sent back to the buyer)."
    ),
    "not_reviewed": "The PO was read by AI: check its values before confirming the order.",
    "product_unknown": "Line {n}: that product isn't in your catalogue.",
    "lines_twice": "Each PO line number can be used once.",
    "captured": "Buyer PO {po} captured on sales order {ref} (revision {rev})",
    "read_by_ai": "Buyer PO read by AI on sales order {ref} (revision {rev})",
    "updated": "Buyer PO on sales order {ref} corrected (revision {rev})",
    "decided": "Sales order {ref}: {accepted} PO differences accepted, {rejected} sent back",
}

SAMPLES: Final[dict[str, str]] = {
    "not_found": "Sample not found.",
    "customer_not_found": "Choose a customer from your parties.",
    "not_a_customer": "{name} isn't marked as a customer.",
    "requirement_not_found": "That enquiry isn't in this workspace.",
    "requirement_other_customer": "That enquiry is from another customer.",
    "product_not_found": "Line {n}: that product isn't in your catalogue.",
    "bad_transition": "A {current} sample can't become {target}.",
    "reason_required": "Give a reason for cancelling the sample.",
    "not_editable": "A {status} sample can't change its request or lines.",
    "not_a_draft": "Only a requested sample can be archived. Cancel it instead, with a reason.",
    "dispatch_status": "Only a requested or prepared sample can be dispatched.",
    "dispatch_future": "The dispatch date can't be in the future.",
    "dispatch_before_request": "The dispatch date can't be before the request.",
    "feedback_due_before_dispatch": "Ask for feedback after the sample is dispatched.",
    "feedback_status": "Feedback is recorded on a dispatched sample.",
    "feedback_before_dispatch": "Feedback can't be dated before the dispatch.",
    "feedback_future": "The feedback date can't be in the future.",
    "feedback_needs_notes": "Say why the buyer rejected the sample.",
    "required_before_request": "The required-by date can't be before the request.",
    "convert_status": "Only a sample the buyer approved becomes a quotation.",
    "convert_line_unknown": "Line {line} isn't on this sample.",
    "convert_needs_product": "Line {line} has no catalogued product to quote.",
    "costs_currency": "Give the currency of the sample's costs.",
    "created": "Sample {ref} requested",
    "updated": "Sample {ref} updated",
    "moved": "Sample {ref}: {status}",
    "dispatched": "Sample {ref} dispatched by {courier} ({tracking})",
    "feedback": "Sample {ref}: buyer feedback {outcome}",
    "converted": "Sample {ref} converted to quotation {quotation}",
    "archived": "Sample {ref} archived",
    "feedback_task": "Ask {customer} for feedback on sample {ref}",
    "feedback_detail": "Sample {ref} was dispatched on {dispatched}; no feedback recorded yet.",
}

SAMPLE_STATUS_LABELS: Final[dict[str, str]] = {
    "requested": "Requested",
    "prepared": "Prepared",
    "dispatched": "Dispatched",
    "approved": "Approved by the buyer",
    "rejected": "Rejected by the buyer",
    "converted": "Converted to a quotation",
    "cancelled": "Cancelled",
}

LC_TERMS: Final[dict[str, str]] = {
    "not_found": "LC terms sheet not found.",
    "not_priced": "Price the sales order before preparing LC terms ({missing}).",
    "order_closed": "The sales order is {status}: no LC terms can be prepared.",
    "not_draft": "Only a draft terms sheet can be edited. Prepare a new revision instead.",
    "already_sent": "This terms sheet is already marked as sent.",
    "superseded": "A newer terms sheet replaced this one.",
    "sent_before_created": "A terms sheet can't be sent before it was prepared.",
    "expiry_before_shipment": "The expiry date must be after the latest shipment date.",
    "none_for_lc": "No LC terms sheet is linked to this letter of credit's orders.",
    "created": "LC terms sheet {ref} (revision {rev}) prepared for sales order {order}",
    "updated": "LC terms sheet {ref} (revision {rev}) edited",
    "sent": "LC terms sheet {ref} (revision {rev}) marked as sent",
    "default_expiry_place": "In {country}, at the counters of the nominated bank",
    "default_available": "Any bank, by negotiation",
    "default_confirmation": "May add",
    "default_charges": (
        "All bank charges outside the issuing bank's country for the applicant's account"
    ),
    "default_rules": "UCP latest version",
    "any_port_in": "Any port in {country}",
    "condition_third_party": "Third-party documents acceptable, except drafts and invoices.",
    "condition_dated_before": "Documents dated before the LC issue date are acceptable.",
    "condition_short_form": "Short-form and blank-back bills of lading are acceptable.",
}

LC_TERMS_FIELD_LABELS: Final[dict[str, str]] = {
    "32B": "Currency and amount",
    "39A": "Amount tolerance",
    "31D": "Expiry date and place",
    "40E": "Applicable rules",
    "41A": "Available with / by",
    "42C": "Drafts at",
    "43P": "Partial shipments",
    "43T": "Transhipment",
    "44E": "Port of loading",
    "44F": "Port of discharge",
    "44C": "Latest shipment date",
    "45A": "Description of goods",
    "46A": "Documents required",
    "47A": "Additional conditions",
    "48": "Presentation period",
    "49": "Confirmation",
    "71D": "Charges",
}

# One line per deviation of a received LC from our terms sheet (ADR 0137).
LC_TERMS_DEVIATIONS: Final[dict[str, str]] = {
    "currency": "The LC is in {found}; the terms sheet asked for {expected}.",
    "amount": "The LC is for {found}, less than the {expected} on the terms sheet.",
    "tolerance": "The LC's tolerance is {found}; the terms sheet asked for {expected}.",
    "expiry_date": "The LC expires on {found}, before the {expected} on the terms sheet.",
    "expiry_place": "The LC expires “{found}”; the terms sheet asked for “{expected}”.",
    "latest_shipment_date": (
        "The latest shipment date is {found}, before the {expected} on the terms sheet."
    ),
    "presentation_days": (
        "The LC allows {found} days to present; the terms sheet asked for {expected}."
    ),
    "partial_shipments": "The LC says partial shipments are {found}; the terms sheet: {expected}.",
    "transhipment": "The LC says transhipment is {found}; the terms sheet: {expected}.",
    "port_of_loading": "Port of loading “{found}”; the terms sheet: “{expected}”.",
    "port_of_discharge": "Port of discharge “{found}”; the terms sheet: “{expected}”.",
    "draft_terms": "Drafts at “{found}”; the terms sheet: “{expected}”.",
    "available_with_by": "Available “{found}”; the terms sheet: “{expected}”.",
    "goods_description": "The goods description differs from the terms sheet.",
    "document_not_in_sheet": "The LC asks for a document the terms sheet didn't offer.",
}


# ---------------------------------------------------------------- buying and stock (ADRs 0139-0141)

SUBJECT_LABELS.update(
    {"goods_receipt": "Goods receipt", "lot": "Lot", "vendor_bill": "Supplier bill"}
)
MATCHED_ON_LABELS.update(
    {
        "delivery_reference": "Delivery reference",
        "batch_number": "Batch number",
        "supplier_bill_number": "Supplier bill number",
    }
)
TIMER_KIND_LABELS.update({"lot.expiry": "a lot expiry alert"})

BUYING: Final[dict[str, str]] = {
    # Import purchase orders (ADR 0139 §1)
    "origin_required": (
        "An import needs the country the goods come from: set it, or the supplier's country."
    ),
    "destination_required": (
        "An import needs the country the goods go to: set it, or the workspace's country."
    ),
    "not_an_import": "An import comes from another country: origin and destination are the same.",
    "incoterm_required": "Set the Incoterm before issuing an import purchase order.",
    "only_imports": "Requirements are listed for import purchase orders.",
    "duty_currency": "Expected duty needs an amount and its currency together.",
    "po_has_receipts": (
        "Goods were received against this purchase order; reverse the receipts first."
    ),
    "po_has_bills": "This purchase order has supplier bills; cancel them first.",
    # Goods receipts (ADR 0139 §2-3)
    "receipt_not_found": "Goods receipt not found.",
    "po_not_found": "Choose a purchase order from this workspace.",
    "po_not_receivable": "Goods are received against an issued, open purchase order.",
    "po_line_not_found": "Line {n}: choose a line of this purchase order.",
    "quantities_dont_add_up": "Line {n}: received must equal accepted plus rejected.",
    "rejection_reason": "Line {n}: say why goods were rejected.",
    "unit_not_convertible": "{from_unit} doesn't convert to {to_unit} for this product.",
    "quantity_not_exact": (
        "{quantity} {from_unit} isn't a whole number of 0.0001 {to_unit}; enter it in {to_unit}."
    ),
    "over_receipt": (
        "Line {n}: {received} {unit} would be accepted against {ordered} ordered "
        "(allowance {pct}%)."
    ),
    "future_date": "The date can't be in the future.",
    "location_required": "Choose the warehouse location the goods went to.",
    "container_not_found": "Choose a container of a live shipment in this workspace.",
    "expired_on_receipt": (
        "Line {n}: these goods expired on {date}; record them as rejected, not accepted."
    ),
    "already_reversed": "This goods receipt was reversed already.",
    "receipt_reversed": "This goods receipt was reversed; it can't change.",
    "lots_in_use": "Lots from this receipt are allocated or have moved: {refs}.",
    "receipt_billed": (
        "An approved supplier bill covers these goods ({refs}); cancel or reopen it first."
    ),
    "receipt_posted": "Goods receipt {ref} posted against {po}",
    "receipt_updated": "Goods receipt {ref} updated",
    "receipt_reversed_summary": "Goods receipt {ref} reversed: {reason}",
    # Lots and stock (ADR 0140)
    "lot_not_found": "Lot not found.",
    "product_not_found": "Choose a product from this workspace.",
    "supplier_not_found": "Choose a supplier from this workspace.",
    "dates_in_order": "The manufacture date can't be after the expiry date.",
    "lot_reversed": "This lot's receipt was reversed; it can't change.",
    "lot_on_hold": "Lot {ref} is on hold: {reason}",
    "lot_expired": "Lot {ref} expired on {date}.",
    "hold_reason": "Say why the lot is on hold.",
    "insufficient_stock": "Lot {ref} has {available} {unit} free.",
    "allocation_not_found": "Allocation not found on this lot.",
    "allocation_not_active": "This allocation was released or used up already.",
    "allocation_too_large": "The allocation has {remaining} {unit} left to issue.",
    "target_required": "Allocate to one sales-order line or one shipment line.",
    "order_line_not_found": "Choose a line of a sales order in this workspace.",
    "shipment_line_not_found": "Choose a line of a live shipment in this workspace.",
    "order_not_open": "Stock is allocated to open orders (not shipped, closed or cancelled).",
    "shipment_not_open": "Stock is allocated to live shipments (not closed or cancelled).",
    "product_mismatch": "This lot is {lot_product}; the line is for another product.",
    "over_allocation": ("The line needs {needed} {unit}; {allocated} {unit} is allocated already."),
    "target_unit": "The line's unit {unit} doesn't convert to the lot's unit {lot_unit}.",
    "movement_quantity": "Issues and write-offs are positive; an adjustment can't be zero.",
    "negative_stock": "Lot {ref} has {available} {unit} free; it can't go below zero.",
    "allocation_for_issue": "Only an issue is recorded against an allocation.",
    "lot_created": "Lot {ref} recorded: {quantity} {unit}",
    "lot_updated": "Lot {ref} updated",
    "allocated": "Lot {ref}: {quantity} {unit} allocated to {target}",
    "released": "Lot {ref}: allocation to {target} released",
    "moved": "Lot {ref}: {kind} {quantity} {unit}",
    "expiring_task": "Lot {ref} ({product}) expires on {date}",
    "expired_task": "Lot {ref} ({product}) expired on {date}",
    "expiry_detail": "Use, sell or write off what is left ({quantity} {unit} on hand).",
    "fefo_quantity": "Give the quantity to cover.",
    # Supplier bills (ADR 0141)
    "bill_not_found": "Supplier bill not found.",
    "po_not_billable": "Bills are recorded against an issued, non-cancelled purchase order.",
    "supplier_mismatch": "The bill's supplier must be the purchase order's.",
    "currency_mismatch": "This purchase order is in {currency}; bill it in {currency}.",
    "duplicate_bill": "Bill {number} from this supplier is recorded already ({ref}).",
    "bill_line_not_found": "Line {n}: choose a line of this purchase order.",
    "too_precise": "Line {n}: {currency} amounts have {digits} decimals at most.",
    "amount_too_precise": "{field}: {currency} amounts have {digits} decimals at most.",
    "bill_not_draft": "Only a draft bill can be changed; reopen it first.",
    "bill_mismatch": "This bill doesn't match its purchase order: give a reason to approve it.",
    "bill_settled": "Payments are recorded against this bill; it can't change.",
    "bill_cancelled": "This bill was cancelled.",
    "bill_transition": "A {status} bill can't move to {to}.",
    "reason_required": "Give a reason.",
    "bill_created": "Supplier bill {ref} ({number}) recorded: {status}",
    "bill_updated": "Supplier bill {ref} updated: {status}",
    "bill_matched": "Supplier bill {ref} matched: {status}",
    "bill_moved": "Supplier bill {ref}: {from_} → {to}",
    "settings_changed": "Purchasing settings changed",
}

RECEIPT_STATUS_LABELS: Final[dict[str, str]] = {
    "not_received": "Not received",
    "partially_received": "Partly received",
    "received": "Received",
}
LOT_STATUS_LABELS: Final[dict[str, str]] = {
    "available": "Available",
    "on_hold": "On hold",
    "reversed": "Reversed",
}
EXPIRY_STATE_LABELS: Final[dict[str, str]] = {
    "no_expiry": "No expiry",
    "ok": "In date",
    "expiring": "Expiring soon",
    "expired": "Expired",
}
MOVEMENT_LABELS: Final[dict[str, str]] = {
    "receipt": "Received",
    "receipt_reversal": "Receipt reversed",
    "opening": "Opening stock",
    "issue": "Issued",
    "adjustment": "Adjusted",
    "write_off": "Written off",
}
MATCH_STATUS_LABELS: Final[dict[str, str]] = {
    "matched": "Matched",
    "within_tolerance": "Within tolerance",
    "mismatch": "Mismatch",
}
MATCH_ISSUE_LABELS: Final[dict[str, str]] = {
    "price_over": "Billed above the order price",
    "price_under": "Billed below the order price",
    "qty_over_ordered": "Billed more than ordered",
    "qty_over_received": "Billed more than was accepted",
    "not_received": "Nothing accepted yet",
    "unit_not_convertible": "Unit doesn't convert to the order's",
    "no_price_on_order": "The order line has no price",
    "charges_over": "Charges above the order's",
    "stated_total_differs": "The supplier's total differs from the lines",
}
VENDOR_BILL_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "approved": "Approved",
    "partially_paid": "Partly paid",
    "paid": "Paid",
    "cancelled": "Cancelled",
}
FEFO_SKIP_LABELS: Final[dict[str, str]] = {
    "on_hold": "On hold",
    "expired": "Expired",
    "expires_too_soon": "Expires before the date needed",
    "nothing_free": "Nothing free",
}


# ---------------------------------------------------------------- product quality (P1, ADRs 0133-0135)

SUBJECT_LABELS.update(
    {
        "product_certificate": "Product certificate",
        "inspection": "Quality check",
        "product_spec": "Specification",
    }
)
MATCHED_ON_LABELS.update(
    {"certificate_number": "Certificate number", "batch_number": "Batch number"}
)
DOCUMENT_TYPES.update(
    {
        "KOSHER_CERT": "Kosher certificate",
        "ISO_CERT": "ISO management system certificate",
        "ORGANIC_CERT": "Organic certificate",
        "FDA_REG": "FDA registration",
        "CE_DOC": "CE declaration of conformity",
        "MSDS": "Safety data sheet",
    }
)
TIMER_KIND_LABELS.update({"product_certificate.expiry": "a product certificate renewal reminder"})
EVENT_LINES.update(
    {
        "product.spec_added": "Specification added",
        "product.spec_updated": "Specification updated",
        "product.spec_activated": "Specification put in force",
        "product.spec_archived": "Specification archived",
        "product.certificate_added": "Certificate added",
        "product.certificate_updated": "Certificate updated",
        "product.certificate_archived": "Certificate archived",
        "product_certificate.expiring": "A product certificate is about to expire",
        "product_certificate.expired": "A product certificate has expired",
        "product.supplier_added": "Supplier added to a product",
        "product.supplier_updated": "Product supplier updated",
        "product.supplier_archived": "Supplier removed from a product",
        "inspection.created": "Quality check recorded",
        "inspection.updated": "Quality check updated",
        "inspection.completed": "Quality check completed",
        "inspection.cancelled": "Quality check cancelled",
        "inspection.results_read": "Supplier certificate of analysis read by AI",
    }
)

CERTIFICATE_TYPE_LABELS: Final[dict[str, str]] = {
    "halal": "Halal",
    "kosher": "Kosher",
    "gmp": "GMP",
    "iso": "ISO",
    "organic": "Organic",
    "reach_registration": "REACH registration",
    "fda_registration": "FDA registration",
    "kc": "KC certification",
    "ce": "CE declaration",
    "sds": "Safety data sheet",
    "other": "Other certificate",
}
PRODUCT_CERTIFICATE_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Valid",
    "expiring": "Expiring soon",
    "expired": "Expired",
    "not_yet_valid": "Not yet valid",
}
SUPPLIER_APPROVAL_LABELS: Final[dict[str, str]] = {
    "pending": "Awaiting approval",
    "approved": "Approved",
    "conditional": "Approved with conditions",
    "suspended": "Suspended",
    "rejected": "Rejected",
}
SPEC_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "active": "In force",
    "superseded": "Superseded",
}
INSPECTION_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "In progress",
    "completed": "Completed",
    "cancelled": "Cancelled",
}
INSPECTION_OUTCOME_LABELS: Final[dict[str, str]] = {
    "pass": "Passed",
    "fail": "Failed",
    "incomplete": "Incomplete",
}
RESULT_OUTCOME_LABELS: Final[dict[str, str]] = {
    "pass": "Within specification",
    "fail": "Out of specification",
    "reported": "Reported",
    "not_evaluated": "Needs a decision",
}
# Why a result failed or couldn't be judged (ADR 0133 §3).
RESULT_REASONS: Final[dict[str, str]] = {
    "below_min": "Below the minimum.",
    "above_max": "Above the maximum.",
    "not_accepted": "Not one of the accepted answers.",
    "unreadable": "Not a number we can read (write it like 0.05 or < 0.05).",
    "unit_conflict": "The value's unit and the unit given don't match.",
    "unit_not_convertible": "This unit doesn't convert to the specification's unit.",
    "straddles_limit": "The reported range lies on both sides of a limit.",
}

QUALITY: Final[dict[str, str]] = {
    # specifications
    "spec_not_found": "Specification not found.",
    "spec_frozen": (
        "This specification version is in force or was superseded, so inspections rely on it. "
        "Create a new version to change it."
    ),
    "spec_no_parameters": "Add at least one parameter before putting the specification in force.",
    "spec_effective_from_required": "Give the date the specification applies from.",
    "spec_effective_order": "The specification can't end before it starts.",
    "spec_effective_before_current": (
        "The new version must apply after {date}, when the version in force started."
    ),
    "spec_based_on_other_product": "Copy a specification of the same product.",
    "spec_draft_only": "Only a draft can be put in force.",
    "spec_in_use": "Inspections were judged against this specification.",
    "spec_none_on_date": "No specification of this product applies on {date}.",
    "spec_not_in_force": "Inspections are judged against a version in force (or superseded).",
    "spec_status_change": "A specification only moves from draft to in force.",
    "spec_added": "Specification {grade} v{revision} added to {sku}",
    "spec_updated": "Specification {grade} v{revision} of {sku} updated",
    "spec_activated": "Specification {grade} v{revision} of {sku} in force from {date}",
    "spec_archived": "Specification {grade} v{revision} of {sku} archived",
    "parameter_duplicate": "Each parameter once: {name} is listed twice.",
    "parameter_limits_text": "A text parameter has accepted answers, not limits.",
    "parameter_answers_numeric": "A numeric parameter has limits, not accepted answers.",
    "parameter_limits_order": "{name}: the minimum is above the maximum.",
    # certificates
    "certificate_not_found": "Certificate not found.",
    "certificate_validity_order": "A certificate can't expire before it becomes valid.",
    "certificate_document_not_found": "That document isn't in this workspace.",
    "certificate_issuer_not_found": "Choose the issuer from your parties.",
    "certificate_market_invalid": "Markets are country codes (AE) or regions (EU, GCC, ASEAN, USMCA).",
    "certificate_added": "{name} added to {sku}",
    "certificate_updated": "{name} of {sku} updated",
    "certificate_archived": "{name} of {sku} archived",
    "certificate_expiring_task": "Renew {name} for {sku} (expires {date})",
    "certificate_expired_task": "{name} for {sku} expired on {date}: renew it",
    "certificate_expiring_detail": (
        "Shipments whose destination asks for this certificate can't count it once it expires."
    ),
    # suppliers
    "supplier_not_found": "Supplier not found on this product.",
    "supplier_party_not_found": "Choose the supplier from your parties.",
    "supplier_role": "That party isn't marked as a supplier; add the role to it first.",
    "supplier_exists": "This supplier is already listed for the product.",
    "supplier_not_approved": "Only an approved supplier can be the preferred one.",
    "supplier_price_currency": "Give the last price with its currency and unit.",
    "supplier_moq_unit": "Give the minimum order quantity with its unit.",
    "supplier_unit_not_convertible": "{unit} doesn't convert to the product's unit ({base}).",
    "supplier_added": "{supplier} added as a supplier of {sku}",
    "supplier_updated": "Supplier {supplier} of {sku} updated",
    "supplier_archived": "Supplier {supplier} removed from {sku}",
    # inspections
    "inspection_not_found": "Quality check not found.",
    "inspection_closed": "This quality check is {status}; it can't change.",
    "inspection_product_mismatch": "The {what} is for another product.",
    "inspection_line_not_found": "That {what} line doesn't belong to the {what}.",
    "inspection_po_not_found": "Purchase order not found.",
    "inspection_shipment_not_found": "Shipment not found.",
    "inspection_agency_not_found": "Choose the laboratory or inspection agency from your parties.",
    "inspection_document_not_found": "That document isn't in this workspace.",
    "inspection_parameter_unknown": "That parameter isn't in the specification version used.",
    "inspection_parameter_twice": "Give each parameter's result once.",
    "inspection_unreviewed": (
        "{count} result(s) read by AI still need a person to check them before completing."
    ),
    "inspection_no_results": "Enter the results before completing the quality check.",
    "inspection_reason_required": "Give a reason.",
    "inspection_concession": (
        "Accepting goods that failed the specification needs a reason (a concession)."
    ),
    "inspection_status_change": "A quality check moves from in progress to completed or cancelled.",
    "inspection_spec_change": "The specification can only change while no results are entered.",
    "inspection_quantity_unit": "Give the quantity with its unit.",
    "inspection_shelf_life": "The batch can't expire before it was made.",
    "spec_choose": "Several grades of this product apply on that date: choose the specification.",
    "inspection_created": "Quality check {ref} recorded for {sku}",
    "inspection_updated": "Quality check {ref} updated",
    "inspection_completed": "Quality check {ref} completed: {outcome}",
    "inspection_cancelled": "Quality check {ref} cancelled: {reason}",
    "coa_not_completed": "Complete the quality check before drafting its certificate of analysis.",
    "coa_failed": (
        "The batch failed its specification. Accept it under a concession before issuing a "
        "certificate of analysis."
    ),
    "coa_wrong_subject": "A certificate of analysis is drafted from a quality check.",
    "supplier_coa_required": "Attach the supplier's certificate of analysis first.",
    "supplier_coa_type": "Attach a certificate of analysis (or an inspection certificate).",
    "supplier_coa_unreadable": (
        "AI couldn't read this certificate of analysis. Enter the results by hand."
    ),
    "supplier_coa_no_text": (
        "This document's pages aren't ready to read yet. Try again shortly, or enter the results "
        "by hand."
    ),
    "supplier_coa_read": "{count} result(s) read by AI from {name}",
}


# Tally sync (ADR 0115-0118). Never "agent": the Windows program is "the Tally bridge".
TALLY: Final[dict[str, str]] = {
    "key_not_found": "Bridge key not found.",
    "key_revoked": "This key is already revoked.",
    "key_expired": "This key has expired; create a new one instead.",
    "key_unauthorized": (
        "This Tally bridge key isn't valid. Create a new key in Integrations → Tally and put it "
        "in the bridge's settings."
    ),
    "key_created": "Tally bridge key {hint} created",
    "key_rotated": "Tally bridge key {hint} replaced; the old key works until {until}",
    "key_revoked_summary": "Tally bridge key {hint} revoked",
    "bridge_registered": "Tally bridge on {machine} connected",
    "mappings_updated": "Tally settings updated",
    "company_required": "Name the Tally company to post into before turning sync on.",
    "template_tokens": "A ledger name can use only these fields: {tokens}.",
    "template_needs_name": "A ledger name must include the customer's legal or display name.",
    "template_braces": "Write fields in a ledger name as {example}.",
    "party_not_found": "Choose customers from this workspace.",
    "bank_account_not_found": "Choose bank accounts of your own company.",
    "item_not_found": "Sync entry not found.",
    "not_retryable": "Only entries that failed or need attention can be retried.",
    "not_in_doubt": "Only an entry whose outcome is unknown can be marked as already in Tally.",
    "retried": "Tally sync of {what} queued again",
    "confirmed_in_tally": "{what} marked as already in Tally",
    "masters_refresh": "Reading ledger and voucher type names from Tally",
    # --- #29 sync now
    "not_mapped": (
        "Save the Tally mapping and turn sync on before syncing. Integrations → Tally → Mapping."
    ),
    "sync_requested": "Tally sync requested: {count} records not yet in Tally",
    # --- end #29
    "bridge_not_registered": "The bridge must register before it asks for work.",
    "job_not_found": "Job not found.",
    "job_already_reported": "This job's result was already recorded, and differently.",
    "item_not_in_job": "Item {id} isn't part of this job.",
    "outcome_mismatch": "Item {id}: “{outcome}” doesn't fit what was asked of it.",
    "masters_missing": "Item {id}: an export result needs the names Tally sent.",
    "job_reported": "Tally bridge reported {done} done and {failed} not done",
}

# What a sync entry is waiting for or why it stopped, in words a finance person acts on.
TALLY_SYNC_ERRORS: Final[dict[str, str]] = {
    "mapping_missing": "Choose the {field} in Tally settings, then this is sent by itself.",
    "rate_missing": (
        "Add the {currency} to {base} exchange rate for {date} (or up to {days} days before) "
        "to book {ref} in Tally."
    ),
    "dependency_failed": "Waiting for {what}, which did not reach Tally. Fix and retry that first.",
    "invoice_not_synced": (
        "{ref} is dated before Tally sync starts ({date}), so it isn't in Tally from EximFlow. "
        "Post this by hand in Tally."
    ),
    "source_missing": "The record behind this entry no longer exists.",
    "tally_rejected": "Tally refused this: {detail}",
    "ledger_missing": (
        "Tally has no ledger named “{name}”. Create it in Tally or choose another one in Tally "
        "settings, then retry."
    ),
    "voucher_type_missing": (
        "Tally has no voucher type named “{name}”. Create it in Tally or choose another one in "
        "Tally settings, then retry."
    ),
    "totals_mismatch": "Tally says the debit and credit totals differ ({detail}).",
    "duplicate_ledger": (
        "A ledger with this name already exists in Tally. Link the customer to it under party "
        "ledgers in Tally settings, then retry."
    ),
    "company_not_open": (
        "The company isn't open in Tally. Open it on the Tally computer, then retry."
    ),
    "tally_unreachable": (
        "The bridge couldn't reach Tally after {attempts} tries. Check that Tally is running "
        "with its XML server switched on, then retry."
    ),
    "in_doubt": (
        "The bridge sent {what} to Tally but never got an answer. Look for it in Tally's Day "
        "Book: if it's there, mark it as already in Tally; if not, retry."
    ),
    "lease_expired": (
        "The bridge took this {attempts} times without reporting back. Check the bridge's log, "
        "then retry."
    ),
    "cancelled_before_sent": "Cancelled in EximFlow before it reached Tally.",
    "superseded": "Replaced by a newer change to the same record.",
    "nothing_to_cancel": "The original never reached Tally, so there was nothing to cancel.",
    "matched_existing_ledger": "Linked to the existing Tally ledger “{name}”.",
    "ledger_unchanged": "Nothing Tally shows for this customer changed, so nothing was sent.",
    "unsupported_by_bridge": "The bridge on the Tally computer is too old for this; update it.",
}

TALLY_SYNC_KIND_LABELS: Final[dict[str, str]] = {
    "ledger": "Customer ledger",
    "sales_voucher": "Sales voucher",
    "receipt_voucher": "Receipt voucher",
    "credit_note_voucher": "Credit note voucher",
    "debit_note_voucher": "Debit note voucher",
    "cancel_voucher": "Voucher cancellation",
    "export_masters": "Names from Tally",
}

TALLY_SYNC_STATUS_LABELS: Final[dict[str, str]] = {
    "pending": "Waiting",
    "leased": "With the bridge",
    "succeeded": "In Tally",
    "failed": "Failed",
    "needs_attention": "Needs attention",
    "cancelled": "Not sent",
    "superseded": "Replaced",
}

# Mapping fields named in "Choose the … in Tally settings".
TALLY_MAPPING_LABELS: Final[dict[str, str]] = {
    "company_name": "Tally company",
    "sales_ledger": "sales ledger",
    "credit_note_ledger": "credit note ledger",
    "debit_note_ledger": "debit note ledger",
    "bank_ledger": "bank ledger",
    "bank_charges_ledger": "bank charges ledger",
    "forex_gain_loss_ledger": "forex gain/loss ledger",
    "round_off_ledger": "round-off ledger",
    "tax_ledger": "{tax} ledger",
}

# Voucher narrations: what a person reading Tally's Day Book sees.
TALLY_NARRATIONS: Final[dict[str, str]] = {
    "sales": "EximFlow invoice {ref}",
    "credit_note": "EximFlow credit note {ref} against {invoice}: {reason}",
    "debit_note": "EximFlow debit note {ref} against {invoice}: {reason}",
    "receipt": "EximFlow receipt against {invoice}",
    "bank_reference": "bank ref {reference}",
    "foreign": "{amount} at {rate} {base} ({source} rate of {rate_date})",
    "cancel": "Cancelled in EximFlow: {reason}",
    "cancel_default": "Cancelled in EximFlow",
}
TIMER_KIND_LABELS.update({"tally.reconcile": "a Tally sync update"})

# ---------------------------------------------------------------- masters-ext (ADRs 0130-0132)

ENTITIES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that entity.",
    "forbidden": "You don't have access to that entity.",
    "header_invalid": "X-Entity-Id must be an entity id.",
    "restricted": "Only members who work across every entity can do that.",
    "archived": "That entity is archived. Choose a live entity.",
    "code_taken": "Another entity already uses the code {code}.",
    "default_archive": "The default entity can't be archived. Make another entity the default first.",
    "default_unset": "Make another entity the default instead; a workspace always has one.",
    "party_taken": "That party already stands for the entity {code}.",
    "party_not_found": "We couldn't find that party.",
    "owner_unrestricted": "Owners always work across every entity.",
    "member_not_found": "We couldn't find that member.",
    "numbering_template_taken": "Another series already uses this template for {key}. "
    "Give this entity's numbers their own prefix so references stay unique.",
    "intercompany_not": "This order's customer isn't one of your entities.",
    "intercompany_same": "The customer is the same entity that sells. Choose another customer.",
    "intercompany_status": "Raise the inter-company purchase order once the order is agreed "
    "(PI issued, confirmed or partly shipped).",
    "intercompany_exists": "This order already has an inter-company purchase order ({ref}).",
    "intercompany_no_party": "Link the selling entity {code} to a party first, so the purchase "
    "order can name it as the supplier.",
    "intercompany_unpriced": "Price every line before raising the inter-company purchase order.",
    "created": "Entity {code} added",
    "updated": "Entity {code} updated",
    "archived_summary": "Entity {code} archived",
    "default_set": "Entity {code} is now the default",
    "members_set": "Entities for {name}: {entities}",
    "members_all": "every entity",
    "intercompany_summary": "Inter-company purchase order {po} raised for sales order {so}",
}

LOCATIONS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that location.",
    "code_taken": "Another location already uses the code {code}.",
    "timezone_invalid": "{zone} isn't a time zone we know. Use a name like Asia/Kolkata.",
    "invalid": "That location can't be used here: it must be live and belong to the record's "
    "entity.",
    "created": "Location {code} added",
    "updated": "Location {code} updated",
    "archived": "Location {code} archived",
}

LOCATION_KIND_LABELS: Final[dict[str, str]] = {
    "head_office": "Head office",
    "branch": "Branch",
    "plant": "Plant",
    "warehouse": "Warehouse",
    "other": "Other",
}

PARTY_MERGE: Final[dict[str, str]] = {
    "same": "Choose two different parties to merge.",
    "merged": "This party was merged into another one. Open that one instead.",
    "archived": "Restore the party before merging it.",
    "entities": "Both parties stand for your own entities; they can't be merged.",
    "bank_reverify": "{count} verified bank account(s) would move to {target}. Merge with "
    "re-verification: a second person then checks them again before any payment.",
    "field_unknown": "These fields can't be chosen in a merge: {fields}.",
    "restore_merged": "A merged party can't be restored.",
    "summary_source": "Merged into {target}",
    "summary_target": "Merged {source} into this party",
    "field_note_union": "Combined from both",
    "field_note_target": "Kept",
    "field_note_source": "Taken from the duplicate",
    "conflict_primary_contact": "{name} stops being a primary contact (the survivor has one)",
    "conflict_default_address": "A {kind} address stops being the default (the survivor has one)",
    "conflict_document_rule": "The duplicate's rule for {type} is archived (the survivor has one)",
    "conflict_price_list": "The duplicate's link to price list {ref} is dropped (already linked)",
    "conflict_bank_duplicate": "Bank account {label} is archived (the survivor has the same one)",
    "conflict_bank_reverify": "Bank account {label} must be verified again",
    "conflict_file_link": "{count} file(s) on both parties stay once on the survivor",
    "conflict_credit_limit": "The duplicate's {source} credit limit is archived (the survivor "
    "has one for the same period)",
}

KYC: Final[dict[str, str]] = {
    "not_found": "We couldn't find that KYC file.",
    "expiry_required": "A {kind} needs an expiry date.",
    "dates": "The expiry date can't be before the issue date.",
    "document_not_found": "We couldn't find that file. Upload it to the party first.",
    "added": "KYC file added: {kind}",
    "updated": "KYC file updated: {kind}",
    "archived": "KYC file archived: {kind}",
    "expiring_task": "{party}: {kind} expires on {date}",
    "expired_task": "{party}: {kind} expired on {date}",
    "expiring_detail": "Ask the party for the renewed document and add it to their KYC files.",
}

KYC_KIND_LABELS: Final[dict[str, str]] = {
    "trade_licence": "Trade licence",
    "company_registration": "Company registration",
    "tax_registration": "Tax registration",
    "import_export_licence": "Import/export licence",
    "bank_letter": "Bank letter",
    "beneficial_ownership": "Beneficial ownership declaration",
    "identity_document": "Identity document",
    "address_proof": "Proof of address",
    "sanctions_declaration": "Sanctions declaration",
    "credit_report": "Credit report",
    "other": "Other KYC file",
}

KYC_STATUS_LABELS: Final[dict[str, str]] = {
    "none": "No KYC files",
    "valid": "Valid",
    "expiring": "Expiring soon",
    "expired": "Expired",
}

CREDIT: Final[dict[str, str]] = {
    "not_found": "We couldn't find that credit limit.",
    "overlap": "This party already has a {source} limit for part of that period. End it first "
    "or choose other dates.",
    "dates": "The limit can't end before it starts.",
    "insurer_required": "Name the credit insurer for an insurer's limit.",
    "added": "Credit limit added: {source} {currency} {amount}",
    "updated": "Credit limit updated: {source}",
    "archived": "Credit limit archived: {source}",
    "hold_summary": "Sales order {ref} is over the customer's credit limit and waits for a credit "
    "approval",
    "hold_fx_summary": "Sales order {ref} waits for a credit approval: an amount couldn't be "
    "converted to {currency}",
    "not_requested": "This order isn't waiting for a credit approval.",
    "cannot_decide": "You don't have permission to decide credit approvals.",
    "self": "Someone other than the person who prepared the order or asked to confirm it must "
    "decide the credit approval.",
    "no_limit": "You don't have an approval limit. Ask an owner to set one.",
    "over_limit": "This order ({amount}) is above your approval limit ({limit}).",
    "needs_rate": "Record a {base}/{quote} exchange rate first: the order is compared with your "
    "approval limit in {quote}.",
    "status": "Only orders waiting to be confirmed can be approved (this one is {status}).",
    "approved_summary": "Credit approved for sales order {ref}",
    "rejected_summary": "Credit refused for sales order {ref}",
}

CREDIT_SOURCE_LABELS: Final[dict[str, str]] = {
    "internal": "Internal",
    "credit_insurer": "Credit insurer",
}

EXPOSURE_STATUS_LABELS: Final[dict[str, str]] = {
    "no_limit": "No credit limit",
    "within_limit": "Within limit",
    "over_limit": "Over limit",
    "unknown": "Can't tell: an amount couldn't be converted",
}

CREDIT_HOLD_LABELS: Final[dict[str, str]] = {
    "pending": "Waiting for credit approval",
    "approved": "Credit approved",
    "rejected": "Credit refused",
}

NOTIFICATION_TEXT.update(
    {"expiry_reminder": {"title": "{record}: {what} {when}", "body": "{detail}"}}
)
SUBJECT_LABELS.update(
    {
        "legal_entity": "Entity",
        "location": "Location",
        "party_kyc_document": "KYC file",
        "party_credit_limit": "Credit limit",
    }
)
TIMER_KIND_LABELS.update({"party_kyc.expiry": "a KYC file reaching its expiry date"})
EXPIRY_WHEN: Final[dict[str, str]] = {
    "expiring": "expires in {days} days ({date})",
    "expired": "expired on {date}",
}
MERGE_MOVE_LABELS: Final[dict[str, str]] = {
    "contacts": "Contacts",
    "party_addresses": "Addresses",
    "party_bank_accounts": "Bank accounts",
    "party_kyc_documents": "KYC files",
    "party_credit_limits": "Credit limits",
    "party_document_requirements": "Document rules",
    "price_list_buyers": "Price lists",
    "requirements": "Enquiries",
    "quotations": "Quotations",
    "quotation_lines": "Quotation lines (supplier)",
    "sales_orders": "Sales orders",
    "sales_order_lines": "Sales order lines (supplier)",
    "purchase_orders": "Purchase orders",
    "shipments": "Shipments",
    "bookings": "Bookings",
    "transport_documents": "Transport documents",
    "invoices": "Invoices",
    "payments_received": "Payments",
    "inward_remittances": "Inward remittances",
    "incentive_claims": "Incentive claims",
    "documents": "Documents",
    "message_threads": "Conversations",
    "outbound_messages": "Messages",
    "approvals": "Approvals",
    "follow_ups": "Follow-ups",
    "customs_jobs": "Customs jobs",
    "bank_submissions": "Bank submissions",
    "freight_quotes": "Freight quotes",
    "comments": "Notes",
    "file_links": "Files",
    "interactions": "Calls and meetings",
    "tasks": "Tasks",
    "notifications": "Notifications",
    "feedback": "Feedback",
    "memory_items": "Learned facts",
    "commitments": "Promises from messages",
    "legal_entities": "Legal entity",
    "sales_order_credit_holds": "Credit holds",
}
MATCHED_ON_LABELS.update({"former_name": "Former name (merged)"})

# Custom roles, workspace API keys and outbound webhooks (P1, ADR 0145-0147).
FIELD_CLASS_LABELS: Final[dict[str, str]] = {
    "cost": "Costs (what we pay suppliers)",
    "margin": "Margins",
    "supplier": "Supplier names",
    "bank": "Full bank details",
}

SENSITIVE_RESOURCE_LABELS: Final[dict[str, str]] = {
    "quotation": "Quotations",
    "sales_order": "Sales orders",
    "purchase_order": "Purchase orders",
    "cost_sheet": "Cost sheets",
    "freight": "Freight quotes and landed cost",
    "customs_job": "Customs broker jobs",
    "document": "Documents",
    "approval": "Approvals",
    "bank_account": "Bank accounts",
    "vendor_bill": "Supplier bills",
    "outgoing_payment": "Payments to suppliers",
    "stock": "Lots and goods receipts",
    "sample": "Sample requests",
    "product_supplier": "Approved suppliers of products",
}

PLATFORM_ACCESS: Final[dict[str, str]] = {
    # custom roles
    "role_not_found": "Role not found.",
    "role_name_taken": "A role called {name} already exists.",
    "role_limit": "A workspace can have at most {limit} custom roles.",
    "role_permission_owner_only": "{permission} belongs to owners and can't be part of a role.",
    "role_rule_invalid": "{field_class} can't be hidden on {resource}.",
    "role_wider_than_you": "You can't create or give a role that can do or see more than you.",
    "role_in_use": "{members} member(s) and {hooks} webhook subscription(s) use this role. "
    "Move them to another role first.",
    "role_archived": "This role is archived.",
    "role_created": "Created role {name}",
    "role_updated": "Updated role {name}",
    "role_archived_log": "Archived role {name}",
    "owner_fixed_role": "Owners always have full access; they can't be given a custom role.",
    "self_lockout": "That would take away your own access to manage members. Ask another owner "
    "or admin.",
    "member_role_assigned": "{name} now has the role {role}",
    "member_role_cleared": "{name} is back on the {role} role",
    "cost_write_hidden": "Your role can't see supplier costs or names, so it can't enter them.",
    "hidden_costs_would_be_lost": "This record holds costs or suppliers your role can't see; "
    "replacing its lines would erase them. Ask someone who can see costs to change the lines.",
    "below_margin_floor_hidden": "The margin is below the workspace's floor. Ask someone who "
    "can see margins to review the price, or ask an owner for approval.",
    "history_hidden": "Hidden for your role",
    # API keys
    "key_unauthorized": "This API key isn't valid, has expired or was revoked.",
    "key_route_not_public": "API keys can't use this endpoint; it isn't part of the public API.",
    "key_scope_missing": "This API key doesn't have the {scope} scope.",
    "key_ip_denied": "This API key can't be used from your address.",
    "key_not_found": "API key not found.",
    "key_limit": "A workspace can have at most {limit} active API keys.",
    "key_revoked_already": "This API key is already revoked.",
    "key_member_inactive": "That member isn't active in this workspace.",
    "key_ip_invalid": "{value} isn't an IP address or network (use CIDR like 203.0.113.0/24).",
    "key_expiry_past": "The expiry must be in the future.",
    "key_created": "Created API key {name} ({hint})",
    "key_updated": "Updated API key {name}",
    "key_rotated": "Rotated API key {name}; the old key works until {until}",
    "key_revoked": "Revoked API key {name}",
    "key_rate_limited": "This API key made too many requests. Try again in {seconds} seconds.",
    "member_keys_revoked": "Revoked {count} API key(s) of {name}",
    # webhooks
    "hook_not_found": "Webhook subscription not found.",
    "hook_delivery_not_found": "Webhook delivery not found.",
    "hook_limit": "A workspace can have at most {limit} webhook subscriptions.",
    "hook_url_scheme": "Use an https:// address.",
    "hook_url_credentials": "Don't put a user name or password in the address.",
    "hook_url_private": "The address must be on the public internet.",
    "hook_url_invalid": "That isn't a valid web address.",
    "hook_event_unknown": "{event} isn't an event we send. See GET /webhook-events.",
    "hook_event_not_readable": "The subscription's role can't read {event} events.",
    "hook_role_owner": "A subscription can't act as an owner; pick another role.",
    "hook_disabled": "This subscription is disabled; enable it first.",
    "hook_archived": "This subscription is archived.",
    "hook_created": "Added webhook subscription to {url}",
    "hook_updated": "Updated webhook subscription to {url}",
    "hook_archived_log": "Archived webhook subscription to {url}",
    "hook_secret_rotated": "Rotated the signing secret of {url}",
    "hook_enabled": "Enabled webhook subscription to {url}",
    "hook_disabled_log": "Disabled webhook subscription to {url}",
    "hook_auto_disabled": "Webhook subscription to {url} turned off after {failures} failed "
    "deliveries",
    "hook_redelivered": "Queued a redelivery of {event}",
    "hook_test_queued": "Queued a test event for {url}",
}

WEBHOOK_EVENT_LABELS: Final[dict[str, str]] = {
    "shipment.created": "A shipment was created",
    "shipment.track_changed": "A shipment's status or one of its tracks changed",
    "document.finalized": "A document was finalised or issued",
    "invoice.finalized": "An invoice was finalised (issued)",
    "payment.received": "A payment received was recorded",
    "approval.decided": "An approval was approved or rejected",
    "goods_receipt.posted": "Goods were received against a purchase order",
    "party.created": "A party was created",
    "party.updated": "A party was changed",
    "quotation.created": "A quotation was created",
    "sales_order.created": "A sales order was created",
    "webhook.test": "A test event you sent yourself",
    # --- #111 buying-side webhook events
    "vendor_bill.created": "A supplier bill was recorded",
    "vendor_bill.matched": "A supplier bill's match status changed",
    "payment_out.created": "A payment to a supplier was created",
    "lot.allocated": "Stock from a lot was allocated",
    "lot.allocation_released": "A lot allocation was released",
    "advance.applied": "An advance was applied to invoices",
    "advance.released": "An advance was released",
    "sample.dispatched": "A sample was dispatched",
}

OUTBOX_ERRORS.update(
    {
        "webhook_disabled": "The webhook subscription is turned off.",
        "webhook_gone": "The webhook subscription was archived.",
        "webhook_failed": "The receiving endpoint didn't accept the event.",
        "webhook_blocked_target": "The address resolves to a private network.",
    }
)
OUTBOX_KIND_LABELS.update({"webhook.deliver": "Deliver a webhook event"})
WEBHOOK_SUMMARY = "Deliver {event} to {url}"
WEBHOOK_INTEGRATION_NAME = "A webhook"
WEBHOOK_DISABLED_DETAIL = (
    "Deliveries to {url} failed {failures} times in a row, so the subscription was turned off. "
    "Fix the endpoint, then enable it and redeliver what it missed."
)
EXPORT_COLUMNS.update(
    {"cost_total": "Cost total", "margin_amount": "Margin", "margin_pct": "Margin %"}
)


# --- #236 fx contracts (ADR 0373)
FX_CONTRACTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that forward contract.",
    "fx_contract_dates": "The maturity date can't be before the booking date.",
    "fx_contract_cancel_date": "The cancellation date can't be before the booking date.",
    "fx_contract_currencies": (
        "Choose two different ISO 4217 currencies: the one sold forward and the one bought."
    ),
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "bank_party_not_found": "We couldn't find that bank among your parties.",
    "fx_contract_closed": "This forward contract is {status}, so it can't be changed.",
    "fx_contract_in_use": (
        "Only a booked forward contract with nothing utilised can be archived. Cancel it instead."
    ),
    "booked": "Forward {ref} booked with {bank}: {amount} at {rate}",
    "updated": "Forward {ref} changed",
    "cancelled": "Forward {ref} cancelled: {reason}",
    "expired": "Forward {ref} matured with a balance of {balance}",
    "archived": "Forward {ref} archived",
    "matured_task": "Forward {ref} matured with a balance: utilise, roll over or cancel",
    "matured_detail": (
        "{balance} of {bank}'s forward at {rate} matured on {date} and wasn't used. Utilise it "
        "against a receipt, roll it over with the bank, or cancel it at the day's spot rate."
    ),
}
FX_CONTRACT_STATUS_LABELS: Final[dict[str, str]] = {
    "booked": "Booked",
    "partly_utilised": "Partly utilised",
    "utilised": "Utilised",
    "rolled_over": "Rolled over",
    "cancelled": "Cancelled",
    "expired": "Expired",
}
FX_CONTRACT_EVENTS: Final[dict[str, str]] = {
    "fx_contract.booked": "Forward contract booked",
    "fx_contract.updated": "Forward contract changed",
    "fx_contract.cancelled": "Forward contract cancelled",
    "fx_contract.expired": "Forward contract matured with a balance",
    "fx_contract.archived": "Forward contract archived",
}
SUBJECT_LABELS.update({"fx_contract": "Forward contract"})
TIMER_KIND_LABELS.update({"fx_contract.maturity": "a forward contract reaching maturity"})

# --- #23 autonomy gates (ADR 0213)
ROUTE_REASON_LABELS.update(
    {
        "untrusted_trigger": (
            "Prompted by an outside message or document, so a person checks it first."
        ),
        "ai_free_text": "Worded by AI rather than your own template, so a person reads it first.",
        "no_gate": "This can't run on its own yet: it hasn't earned that level.",
    }
)
SCAN_FINDING_LABELS.update(
    {
        "untrusted_trigger": "Prompted by an outside message or document",
        "ai_free_text": "Worded by AI, not from your template",
    }
)
AUTONOMY_GATE_ERRORS: Final[dict[str, str]] = {
    "not_met": "This can't run on its own yet. Still missing: {missing}.",
}

# --- #24 skip imported
TALLY_SYNC_ERRORS.update(
    {
        "imported_opening_balance": (
            "Imported as an opening balance, so it is already in your Tally books. "
            "EximFlow won't send it."
        ),
        "invoice_imported": (
            "{ref} came in as an opening balance, so post this entry in Tally by hand."
        ),
    }
)


# --- #53 invoice tax treatment and e-invoice reference (ADR 0281)
PAYMENTS.update(
    {
        "tax_treatment_unknown": (
            "{code} isn't a tax treatment of the seller's country pack for this invoice's date "
            "and direction. Pick one of the treatments listed for the invoice."
        ),
        "e_invoice_scheme_unknown": (
            "{scheme} isn't an e-invoice scheme of the seller's country pack."
        ),
        "e_invoice_reference_invalid": (
            "That doesn't look like a {scheme} reference. Copy it exactly as the portal or your "
            "provider issued it."
        ),
        "e_invoice_locked": (
            "An e-invoice reference can be recorded only on a draft or an open invoice."
        ),
        "e_invoice_recorded": "{label} recorded",
    }
)
PAYMENT_EVENTS.update(
    {
        "invoice.tax_treatment_changed": "Invoice tax treatment changed",
        "invoice.e_invoice_recorded": "E-invoice reference recorded",
    }
)


# --- #57 e-invoicing scopes
E_INVOICING: Final[dict[str, str]] = {
    "scheme_unknown": "{code} isn't an e-invoicing scheme for this entity's country.",
    "changed": "E-invoicing scope of {scheme} changed for entity {code}",
    "since_required": "Say since when this entity is in scope; without a date no e-invoice is required.",
}
EVENT_LINES.update({"entity.e_invoicing_changed": "E-invoicing scope changed"})


# --- #38 trade flow (ADR 0301)
TRADE_FLOW: Final[dict[str, str]] = {
    "countries": (
        "For this trade flow the origin and destination must be outside your home country."
    ),
    "locked": "The trade flow can't change once a customs declaration exists.",
}
# --- end #38


# --- #42 master lists (ADR 0255)
MASTER_LISTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that entry.",
    "code_taken": "Another {kind} in your list already uses the code {code}.",
    "code_is_standard": "{code} is a standard {kind} code. Pick a code of your own.",
    "not_for_kind": "This field doesn't apply to {kind} entries.",
    "required": "This field is required for {kind} entries.",
    "base_code": "{code} isn't a standard unit of the same kind.",
    "nearest_port": "{code} isn't a UN/LOCODE we know.",
    "country_code": "{code} isn't a country we know.",
    "created": "{kind} {code} added to your lists",
    "updated": "{kind} {code} updated",
    "archived": "{kind} {code} archived",
    "restored": "{kind} {code} restored",
}
MASTER_LIST_KIND_LABELS: Final[dict[str, str]] = {
    "unit": "Unit",
    "package_type": "Package type",
    "place": "Place",
}
SUBJECT_LABELS.update({"master_list_entry": "Master-list entry"})


# --- #239 insurance policies (ADR 0354)
INSURANCE_POLICIES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that insurance policy.",
    "policy_no_taken": "Another live insurance policy already has the number {policy_no}.",
    "policy_no_taken_race": "Another live insurance policy just took that policy number.",
    "policy_terms_mismatch": (
        "Marine policies take marine terms and no credit terms; credit policies take credit "
        "terms and no marine terms."
    ),
    "policy_currency_mismatch": (
        "Every amount on the policy must be in the policy currency, {currency}."
    ),
    "policy_currency_invalid": "Choose a valid ISO 4217 currency for the policy.",
    "policy_dates": "The policy can't end before it starts.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "insurer_required": "Name the insurer, or choose it from your parties.",
    "insurer_party_invalid": "The insurer must be one of your parties with the insurer role.",
    "buyer_not_found": "We couldn't find one of the buyers among your parties.",
    "created": "Added insurance policy {policy_no} with {insurer}",
    "updated": "Updated insurance policy {policy_no}",
    "archived": "Archived insurance policy {policy_no}",
    "restored": "Restored insurance policy {policy_no}",
}
INSURANCE_POLICY_EVENTS: Final[dict[str, str]] = {
    "insurance_policy.created": "Insurance policy added",
    "insurance_policy.updated": "Insurance policy changed",
    "insurance_policy.archived": "Insurance policy archived",
    "insurance_policy.restored": "Insurance policy restored",
}
SUBJECT_LABELS.update({"insurance_policy": "Insurance policy"})


# --- #302 buyer variants
TEMPLATE_BUYER_VARIANTS: Final[dict[str, str]] = {
    "not_found": "Buyer variant not found.",
    "exists": "This buyer already has a variant for this document type.",
    "party_invalid": "Pick a customer or consignee in this workspace that isn't archived.",
    "template_mismatch": (
        "That template isn't a live {doc_type} template in this workspace. Pick one of this"
        " document type."
    ),
    "wording_invalid": (
        "The wording for '{slot}' {problem}. Use plain text without {{{{ }}}} or {{% %}}."
    ),
    "wording_too_long": "is longer than {limit} characters",
    "wording_syntax": "contains template syntax",
}


# --- #37 getting started
SETUP.update(
    {
        "getting_started_first_quote": "Send your first quotation",
        "getting_started_first_shipment": "Create your first shipment",
        "getting_started_first_document": "Generate your first document",
        "getting_started_invite_team": "Invite your team",
        "getting_started_dismissed": "Getting-started checklist dismissed",
        "getting_started_restored": "Getting-started checklist restored",
    }
)


# --- #55 support requests
SUPPORT: Final[dict[str, str]] = {
    "audit_summary": "Sent a support request {reference}.",
    "email_subject": "[{reference}] {kind} from {workspace}",
    "email_summary": "Support request {reference}",
    "kind_labels_error_report": "Error report",
    "kind_labels_question": "Question",
    "kind_labels_feedback": "Feedback",
    "email_body": (
        "Support request {reference} ({kind})\n"
        "\n"
        "Workspace: {workspace} ({tenant_id})\n"
        "From: {email} ({user_id})\n"
        "Page: {page}\n"
        "Error reference: {error_reference}\n"
        "\n"
        "{message}\n"
    ),
    "none_given": "(none)",
    "workspace_not_found": "We could not find your workspace. Sign in again and retry.",
}


# --- #128 destination requirements (ADR 0285)
DESTINATION_REQUIREMENTS: Final[dict[str, str]] = {
    "document_code_required": "A document rule needs a document type code.",
    "document_code_not_allowed": (
        "Only document rules name a document type code; this is a {kind} rule."
    ),
    "field_required": "A {kind} rule needs {field}.",
    "field_not_allowed": "{field} is only for {owner} rules; this is a {kind} rule.",
    "pattern_invalid": "The reference pattern isn't a valid regular expression: {error}.",
    "pattern_unsafe": (
        "The reference pattern repeats a group that itself repeats, which can take very long to"
        " check. Simplify it."
    ),
    "verified_needs_https": (
        "A rule marked verified needs a source citation with an https:// link to the source."
    ),
    "effective_order": "A rule can't stop applying (effective_to) before it starts (effective_from).",
    "code_collision": (
        "Rules {first} and {second} both become requirement {code}. Change the label, type or key"
        " of one of them."
    ),
    "open": (
        "This shipment can't move past {stage} while these requirements are open: {names}. Record"
        " them or waive them with a reason first."
    ),
    "not_reference": "{code} isn't a reference this shipment has to record.",
    "reference_empty": "Enter the {label}.",
    "reference_invalid": "That doesn't look like a valid {label}. Check it and enter it again.",
}
SHIPMENT_EVENTS.update({"shipment.reference_recorded": "Reference recorded"})
# --- end #128


# --- #196 service bills (ADR 0370)
VENDOR_BILL_KIND_LABELS: Final[dict[str, str]] = {
    "goods": "Goods bill",
    "service": "Service bill",
}
COST_CATEGORY_LABELS: Final[dict[str, str]] = {
    "freight": "Freight",
    "customs_broker": "Customs broker",
    "transport": "Inland transport",
    "inspection": "Inspection",
    "bank_charges": "Bank charges",
    "insurance": "Insurance premium",
    "port": "Port charges",
    "other": "Other",
}
MATCH_STATUS_LABELS.update({"not_applicable": "No match needed"})
BUYING_SERVICE: Final[dict[str, str]] = {
    "service_bill_fields": "A {kind} doesn't take these fields: {fields}.",
    "service_bill_edit": (
        "A service bill's lines are fixed once it is recorded; change its number, dates or notes, "
        "or its allocations."
    ),
    "service_bill_match": "A service bill has no purchase order to match.",
    "bill_line_fields": (
        "A bill's lines can't be changed with these fields: {fields}. A service bill's lines are "
        "fixed once it is recorded (change its allocations instead); a goods bill's lines are on "
        "purchase-order lines."
    ),
    "payee_role": (
        "Service bills come from suppliers and service providers; {party} is only on the buyer "
        "side."
    ),
    "currency_invalid": "Choose a valid ISO 4217 currency for the bill.",
    "amount_too_precise": "Line {n}: {currency} amounts have {digits} decimals at most.",
    "allocation_exceeds_line": (
        "Line {n}: the allocations add up to {allocated}, more than the line's {amount}."
    ),
    "allocation_zero": "Line {n}: an allocation rounds to zero in {currency}.",
    "allocation_duplicate": "Line {n}: charge each shipment or sales order once.",
    "shipment_not_found": "Choose a shipment from this workspace.",
    "sales_order_not_found": "Choose a sales order from this workspace.",
    "shipment_archived": "Shipment {ref} is archived; restore it before charging costs to it.",
    "sales_order_archived": (
        "Sales order {ref} is archived; restore it before charging costs to it."
    ),
    "line_not_found": "That line isn't on this bill.",
    "vendor_bill_locked": "This bill was cancelled or archived; its allocations can't change.",
    "bill_created": "Service bill {ref} recorded ({number})",
    "bill_updated": "Service bill {ref} updated",
    "allocations_changed": "Service bill {ref}, line {n}: allocations changed",
}


# --- #297 relief ledgers (ADR 0376)
LICENCES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that licence.",
    "link_not_found": "We couldn't find that line on this licence.",
    "programme_not_relief": (
        "{programme} isn't a duty-relief programme in the {pack} pack. Choose one of its relief "
        "programmes."
    ),
    "licence_exists": "{programme} {number} is already recorded.",
    "licence_dates": (
        "The import validity and the export obligation due date can't be before the issue date."
    ),
    "licence_currency": "Choose an ISO 4217 currency for the licence's values.",
    "licence_field_required": "{field} can't be empty.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "unit_unknown": "{unit} isn't a unit we know. Use a UN/ECE unit code like KGM or MTQ.",
    "unit_not_convertible": (
        "A quantity in {unit} can't be converted to the item's unit ({item_unit})."
    ),
    "link_item_required": "Choose the licence item this import uses.",
    "link_item_unknown": "That item isn't on this licence.",
    "link_item_export": ("Exports discharge the export obligation; they don't use an import item."),
    "link_quantity_unit": "Give a quantity together with its unit.",
    "declaration_not_found": "We couldn't find that customs declaration.",
    "licence_link_duplicate": "Line {line} of {document} is already linked to this licence.",
    "licence_closed": "This licence is {status}, so it can't be changed.",
    "licence_in_use": (
        "Only a licence with nothing linked can be archived. Remove its manual lines first."
    ),
    "licence_items_in_use": (
        "Imports are linked to this licence's items, so the items can't be replaced."
    ),
    "link_from_claim": (
        "This line follows a relief claim. Change or reject the claim to change it."
    ),
    "created": "{programme} {number} recorded",
    "updated": "Licence {number} changed",
    "archived": "Licence {number} archived",
    "link_added": "{document} linked to licence {number}",
    "link_changed": "{document} on licence {number} updated from its claim",
    "link_removed": "{document} removed from licence {number}",
}
LICENCE_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "obligation_fulfilled": "Obligation fulfilled",
    "closure_applied": "Closure applied",
    "closed": "Closed",
    "expired": "Expired",
}
LICENCE_EVENTS: Final[dict[str, str]] = {
    "licence.created": "Licence recorded",
    "licence.updated": "Licence changed",
    "licence.archived": "Licence archived",
    "licence.link_added": "Line linked to a licence",
    "licence.link_changed": "Licence line updated",
    "licence.link_removed": "Line removed from a licence",
}
SUBJECT_LABELS.update({"licence": "Licence"})


# --- #315 scrips (ADR 0377)
SCRIPS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that scrip.",
    "movement_not_found": "We couldn't find that entry on this scrip.",
    "programme_unknown": "{programme} isn't an incentive programme of your country pack.",
    "programme_has_no_scrips": "{programme} doesn't pay its credit in scrips.",
    "currency_invalid": "Choose an ISO 4217 currency for the scrip.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "scrip_dates": "The expiry date must be after the day the scrip was issued.",
    "scrip_exists": "A {programme} scrip numbered {number} is already in your register.",
    "incentive_not_found": "We couldn't find one of the incentive claims.",
    "incentive_programme_mismatch": (
        "Link only {programme} claims to this scrip; {ref} is a claim under {other}."
    ),
    "incentive_not_credited": (
        "Only claims with the credit recorded can be linked to a scrip; {ref} isn't credited yet."
    ),
    "incentive_currency_mismatch": "{ref} was credited in {other}, not in {currency}.",
    "exceeds_scrip_balance": "That is more than the scrip's balance of {balance}.",
    "scrip_not_transferable": "{programme} scrips can't be transferred to another trader.",
    "scrip_closed": "This scrip is {status}, so nothing more can be used or transferred.",
    "scrip_movement_date": "The date must be on or after {issued} and before {expires}.",
    "customs_declaration_not_found": "We couldn't find that customs declaration.",
    "movement_reversed": "That entry was already reversed.",
    "reversal_reason": "Say why the entry is reversed.",
    "created": "Scrip {number} ({programme}) recorded: {amount}, expires {expires}",
    "updated": "Scrip {number} changed",
    "expiry_changed": "Scrip {number} now expires {expires}: {reason}",
    "utilised": "Scrip {number}: {amount} used against {reference}",
    "transferred": "Scrip {number}: {amount} transferred to {counterparty} for {price}",
    "reversed": "Scrip {number}: {kind} of {amount} reversed: {reason}",
    "expired": "Scrip {number} expired with {balance} unused",
    "expiring_task": "Use or transfer scrip {number} ({programme}) before {date}",
    "expiring_detail": (
        "{balance} is left on this scrip and it expires on {date} ({days} days). Use it "
        "against an import's duty or transfer it to another trader before then; unused credit "
        "lapses."
    ),
    "expiring_notification_what": "scrip {number}",
}
SCRIP_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "partly_used": "Partly used",
    "used": "Used",
    "transferred": "Transferred",
    "expired": "Expired",
}
SCRIP_MOVEMENT_LABELS: Final[dict[str, str]] = {
    "utilise": "Used against an import",
    "transfer": "Transferred",
}
SCRIP_EVENTS: Final[dict[str, str]] = {
    "scrip.created": "Scrip recorded",
    "scrip.updated": "Scrip changed",
    "scrip.utilised": "Scrip used against an import",
    "scrip.transferred": "Scrip transferred",
    "scrip.movement_reversed": "Scrip entry reversed",
    "scrip.expiring": "A scrip is about to expire",
    "scrip.expired": "Scrip expired with a balance",
}
SUBJECT_LABELS.update({"scrip": "Scrip"})
TIMER_KIND_LABELS.update({"scrip.expiry": "a duty-credit scrip reaching its expiry date"})


# --- #283 realisation requests (ADR 0375)
REALISATION_REQUESTS: Final[dict[str, str]] = {
    "not_found": "Realisation request not found.",
    "request_not_in_pack": (
        "Your country pack ({pack}) has no rule for {kind} requests, so EximFlow can't record one."
    ),
    "invoice_not_found": "One of the invoices isn't in this workspace.",
    "invoice_not_open": (
        "Invoice {ref} has nothing left to realise (it is {status}). Pick open invoices only."
    ),
    "invoice_not_tracked": (
        "Invoice {ref} isn't an export your country pack tracks realisation for."
    ),
    "mixed_currency": "The invoices are in different currencies. Raise one request per currency.",
    "mixed_entity": (
        "The invoices belong to different legal entities. Raise one request per entity."
    ),
    "realisation_not_found": "One of the realisation records isn't in this workspace.",
    "realisation_not_open": "Realisation record of {ref} is {status}, not open.",
    "realisation_other_pack": (
        "Realisation record of {ref} follows the {pack} pack, not your workspace's {home} pack."
    ),
    "realisation_other_invoice": (
        "Realisation record of {ref} belongs to an invoice that isn't in this request."
    ),
    "request_exists": (
        "{ref} is already in {request}, a {kind} request that is still {status}. Withdraw it or"
        " wait for the bank's decision."
    ),
    "requested_date_required": "Give the new deadline you are asking the bank for.",
    "requested_date_not_later": ("The new deadline must be after the current one ({deadline})."),
    "amount_required": "Give the amount to write off or reduce.",
    "field_not_for_kind": "{field} doesn't apply to a {kind} request.",
    "amount_precision": "{currency} amounts have at most {places} decimal places.",
    "amount_exceeds_outstanding": (
        "The amount is more than the invoices still owe ({outstanding})."
    ),
    "invalid_transition": "A {status} request can't be marked {to}.",
    "request_closed": "This request is {status}; it can't be changed.",
    "bank_reference_required": "Give the bank's reference for its approval.",
    "decided_on_without_decision": (
        "A decision date goes with approving or rejecting the request."
    ),
    "decided_on_in_future": "The bank's decision date can't be after today ({today}).",
    "above_pack_limit": "{label}: {actual} is above {value} {unit}.",
    "limit_not_checked": "{label}: couldn't compare with {value} {unit}.",
    "created": "{kind} request {ref} raised",
    "updated": "Realisation request {ref} changed",
    "status_changed": "Realisation request {ref} marked {status}",
    # Reason of the internal credit note an approved write-off or reduction books (ADR 0375).
    "note_reason_write_off": "Write-off approved by {bank} ref {reference} ({ref})",
    "note_reason_reduction": "Reduction approved by {bank} ref {reference} ({ref})",
    "default_authority": "the bank",
    "extension_entry": "Extension approved by {bank} ref {reference} ({ref})",
}
REALISATION_REQUEST_KIND_LABELS: Final[dict[str, str]] = {
    "extension": "Extension of time",
    "write_off": "Write-off",
    "reduction": "Reduction in value",
}
REALISATION_REQUEST_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "sent": "Sent to bank",
    "approved": "Approved",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
REALISATION_REQUEST_EVENTS: Final[dict[str, str]] = {
    "realisation_request.created": "Realisation request raised",
    "realisation_request.updated": "Realisation request changed",
    "realisation_request.sent": "Realisation request sent to the bank",
    "realisation_request.approved": "Realisation request approved by the bank",
    "realisation_request.rejected": "Realisation request rejected by the bank",
    "realisation_request.withdrawn": "Realisation request withdrawn",
    "realisation.extension_approved": "Realisation deadline extended",
}
SUBJECT_LABELS.update({"realisation_request": "Realisation request"})
# --- end #283


# --- #318 claims (ADR 0378)
CLAIMS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that claim.",
    "party_not_found": "We couldn't find that party in this workspace.",
    "shipment_not_found": "We couldn't find that shipment in this workspace.",
    "sales_order_not_found": "We couldn't find that sales order in this workspace.",
    "invoice_not_found": "We couldn't find that invoice in this workspace.",
    "policy_not_found": "We couldn't find that insurance policy in this workspace.",
    "owner_not_found": "The owner must be an active member of this workspace.",
    "owner_cannot_write": "The owner gets the claim's deadline reminders, so choose someone who "
    "can edit claims.",
    "counterparty_required": "Say who the claim is with: choose a party or type a name.",
    "claim_direction": "A {kind} claim is one we file, not one we receive.",
    "claim_currency": "Give every amount of a claim in its currency ({currency}).",
    "claim_currency_unknown": "Use an ISO 4217 currency code, like USD or EUR.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "claimed_required": "Enter the amount claimed.",
    "claim_dates": "Check the dates: none can be in the future, and the loss is found after it "
    "happened.",
    "claim_required": "A claim always has {field}; it can't be cleared.",
    "use_settlement": "A claim is settled by recording its settlement, not by changing its status.",
    "invalid_transition": "A claim can't move from {status} to {to}.",
    "reason_required": "Say why in at least {min} characters.",
    "claim_closed": "This claim is {status}, so it can't be changed.",
    "claim_in_use_settled": "A settled claim stays on record and can't be archived.",
    "claim_in_use_open": "This claim is in progress. Withdraw it before archiving it.",
    "created": "Claim {ref} recorded: {title}",
    "updated": "Claim {ref} changed",
    "status_changed": "Claim {ref} moved from {status} to {to}",
    "archived": "Claim {ref} archived",
    "edited": "Changed {fields}",
    "survey_updated": "Survey updated",
    "time_bar_task": "Claim {ref}: time bar on {date} ({days} left)",
    "time_bar_detail": (
        "The nearest deadline on claim {ref} with {counterparty} is {date}. Notify, file or settle "
        "before then, or record why it no longer applies."
    ),
    "day": "1 day",
    "days": "{n} days",
}
CLAIM_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "lodged": "Lodged",
    "surveying": "Surveying",
    "negotiating": "Negotiating",
    "agreed": "Agreed",
    "settled": "Settled",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
CLAIM_KIND_LABELS: Final[dict[str, str]] = {
    "quality": "Quality",
    "quantity": "Quantity",
    "transit_damage": "Transit damage",
    "credit_insurance": "Credit insurance",
    "other": "Other",
}
CLAIM_DIRECTION_LABELS: Final[dict[str, str]] = {
    "received": "Received",
    "filed": "Filed",
}
CLAIM_FIELD_LABELS: Final[dict[str, str]] = {
    "title": "title",
    "counterparty_party_id": "counterparty",
    "counterparty_name": "counterparty",
    "counterparty_country": "counterparty country",
    "counterparty_role": "counterparty role",
    "shipment_id": "shipment",
    "sales_order_id": "sales order",
    "invoice_id": "invoice",
    "policy_id": "policy",
    "currency": "currency",
    "claimed_amount": "amount claimed",
    "assessed_amount": "amount assessed",
    "agreed_amount": "amount agreed",
    "fx_rate": "exchange rate",
    "incident_date": "incident date",
    "discovered_on": "discovery date",
    "notified_on": "notification date",
    "due_date": "due date",
    "notice_due_on": "notice deadline",
    "suit_due_on": "suit deadline",
    "description": "description",
    "quantity_affected": "quantity affected",
    "quantity_unit": "quantity unit",
    "root_cause": "root cause",
    "corrective_action": "corrective action",
    "survey": "survey",
    "owner_id": "owner",
}
CLAIM_EVENTS: Final[dict[str, str]] = {
    "claim.created": "Claim recorded",
    "claim.updated": "Claim changed",
    "claim.status_changed": "Claim status changed",
    "claim.archived": "Claim archived",
    "claim.time_bar_reminder": "Claim time bar approaching",
}
SUBJECT_LABELS.update({"claim": "Claim"})
TIMER_KIND_LABELS.update({"claim.time_bar": "a claim's time bar approaching"})
MATCHED_ON_LABELS.update({"title": "Title"})


# --- #185 playbooks
PLAYBOOKS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that playbook.",
    "name_taken": "A playbook called “{name}” already exists. Pick another name.",
    "name_taken_race": "A playbook with that name already exists. Pick another name.",
    "archived": "This playbook is archived. Create a new one instead.",
    "assignee_not_member": "A step's assignee must be an active member of this workspace.",
    "step_id_repeated": "Each step can appear once in the list.",
    "created": "Added playbook {name}",
    "updated": "Updated playbook {name}",
    "archived_summary": "Archived playbook {name}",
}
PLAYBOOK_EVENTS: Final[dict[str, str]] = {
    "playbook.created": "Playbook added",
    "playbook.updated": "Playbook changed",
    "playbook.archived": "Playbook archived",
}
SUBJECT_LABELS.update({"playbook": "Playbook"})


# --- #253 dashboards (ADR 0392)
DASHBOARDS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that dashboard.",
    "team_not_allowed": "Only workspace admins can create or change team dashboards.",
    "default_not_allowed": "Only workspace admins can set or clear the default dashboard.",
    "default_needs_team": "Only a team dashboard can be the workspace default.",
    "unknown_report": "Widget {number} uses a report that isn't available here: {report}.",
    "report_not_allowed": "You can't add a widget on the {report} report: your role can't open it.",
    "widget_invalid": "Widget {number}: {problem}.",
    "kpi_needs_measure": "a KPI needs a measure",
    "chart_needs_fields": "a chart needs a measure, a grouping and a chart type",
    "unknown_measure": "{measure} isn't a number column of this report",
    "unknown_group": "{group} isn't a grouping of this report",
    "chart_kind_not_used": "only a chart has a chart type",
    "group_not_used": "a KPI has no grouping",
    "compare_not_used": "only a KPI compares with the previous period",
    "duplicate_widget_id": "two widgets share the id {widget_id}",
    "saved_view_mismatch": "Widget {number}: the saved view isn't a view of the {report} report.",
    "not_archived": "This dashboard isn't archived.",
    "audit_created": "Added dashboard {name}",
    "audit_updated": "Updated dashboard {name}",
    "audit_archived": "Archived dashboard {name}",
    "audit_restored": "Restored dashboard {name}",
}


# --- #319 interactions: edit, archive, follow-up task
INTERACTIONS.update(
    {
        "not_found": "We couldn't find that call or meeting log.",
        "not_author": "Only the person who logged this can change it.",
        "edit_window_closed": (
            "A log can only be corrected for {days} days. Add a new note to correct it now."
        ),
        "archived": "This log was removed. Nothing about it can change.",
        "next_step_at_required": "Pick a date for the next step to create a follow-up task.",
        "follow_up_title": "Follow up: {kind_label}",
        "archive_not_allowed": "Only the person who logged this, or a workspace admin, can remove it.",
    }
)
RECORD_EVENT_LINES.update(
    {
        "interaction.updated": "Edited: {kind_label}",
        "interaction.archived": "Removed: {kind_label}",
    }
)
EVENT_LINES.update(
    {
        "interaction.updated": RECORD_EVENT_LINES["interaction.updated"],
        "interaction.archived": RECORD_EVENT_LINES["interaction.archived"],
    }
)


# --- #410 application-level external invitations
OUTBOX_KIND_LABELS.update(
    {
        "auth.external_invitation.create": "Invite an outside person",
        "auth.external_invitation.revoke": "Withdraw an outside person's invitation",
    }
)


# --- #40 AI runs API (screen AI-13)
# AI activity: what a run did, in the words people see. Never model output.
AI_RUN_TASK_SUMMARIES: Final[dict[str, str]] = {
    "message_translate": "Translated a message",
    "intake_classify": "Read an incoming message",
    "requirement_extract": "Read an enquiry",
    "reply_draft": "Drafted a reply",
    "import_column_mapping": "Matched spreadsheet columns",
    "document_type": "Recognised a document",
    "document_fields": "Read a document",
    "buyer_po_extraction": "Read a buyer's purchase order",
    "coa_reading": "Read a certificate of analysis",
    "document_fields_payment": "Read a payment document",
    "document_fields_vision": "Read a scanned document",
    "document_fields_second_opinion": "Double-checked a document reading",
    "name_equivalence": "Checked a name difference between documents",
    "purser_chat": "Answered a question in chat",
    "purser_planner": "Planned an action in chat",
    "compose_assist": "Suggested wording for a document",
    "freight_quote_extraction": "Read a freight quote",
    "payment_advice_extraction": "Read a payment advice",
    "recovery_wording": "Worded a shipment update",
}
AI_RUN_DESK_LABELS: Final[dict[str, str]] = {
    "documentation": "Documentation desk",
    "logistics": "Logistics desk",
    "collections": "Collections desk",
    "sales": "Sales desk",
}
AI_RUN_DESK_SUMMARY: Final = "Planned the next steps on a record"
AI_RUN_FALLBACK_SUMMARY: Final = "AI task"
AI_RUN_ERRORS: Final[dict[str, str]] = {
    "not_found": "That AI run doesn't exist.",
    "subject_pair": "Send both subject_type and subject_id, or neither.",
}


# --- #41 deadlines calendar (CAL-01)
CALENDAR: Final[dict[str, str]] = {
    "cutoff_si": "SI cut-off",
    "cutoff_vgm": "VGM cut-off",
    "cutoff_dg": "DG cut-off",
    "cutoff_cy": "CY cut-off",
    "cutoff_doc": "Doc cut-off",
    "etd": "ETD",
    "eta": "ETA",
    "lc_expiry": "LC expiry",
    "lc_presentation": "LC last presentation day",
    "realisation_due": "Realisation due",
    "payment_due": "Payment due",
    "licence_expiry": "Licence expiry",
    "certificate_expiry": "Certificate expiry",
    "task_due": "Task due",
    "calendar_range_too_long": "Ask for at most {days} days at a time.",
    "calendar_range_invalid": "The end of the range must be after its start.",
}


# --- #46 compliance calendar (CMP-01)
COMPLIANCE: Final[dict[str, str]] = {
    "registration_renewal": "Registration renewal",
    "certificate_expiry": "Certificate expiry",
    "claim_deadline": "Incentive claim deadline",
    "realisation_deadline": "Export proceeds deadline",
    "licence_expiry": "Licence expiry",
    "eo_due": "Export obligation due",
    "scrip_expiry": "Scrip expiry",
    "calendar_range_invalid": "The calendar can't start after the day it ends.",
    "calendar_range_too_long": "Choose a range of at most {max_days} days.",
    "registration_title": "{type} {number} expires",
    "certificate_title": "{certificate} for {product} expires",
    "kyc_title": "{kind} of {party} expires",
    "claim_title": "{programme} claim {reference} is due",
    "claim_title_no_reference": "{programme} claim is due",
    "realisation_title": "Proceeds of invoice {invoice} are due",
    "realisation_title_no_invoice": "Export proceeds are due",
}


# --- #210 duplicate shipment
SHIPMENT_EVENTS.update({"shipment.duplicated": "Shipment duplicated from another shipment"})
SHIPMENT.update(
    {
        "duplicate_customer_archived": (
            "The customer of this shipment is archived, so it can't be copied. Restore the "
            "customer first."
        )
    }
)


# --- #36 access requests
NOTIFICATION_KIND_LABELS["access_request"] = "Requests for access"
NOTIFICATION_TEXT["access_request"] = {
    "title": "{requester} asked for access",
    "body": "{what}: {message}",
}


# --- #50 Review a shadow-mode sample
SHADOW.update(
    {
        "sample_reviewed": "Reviewed an AI sample",
        "sample_not_found": "We couldn't find that sample.",
        "sample_not_compared": (
            "This sample hasn't been compared with what your team did yet, so it can't be reviewed."
        ),
    }
)


# --- #186 inland trips (ADR 0350)
TRIPS: Final[dict[str, str]] = {
    "not_found": "Trip not found.",
    "transition_invalid": "A trip can't go from {current} to {target}.",
    "container_foreign": "A container on this trip isn't a live container of this shipment.",
    "cancel_reason_missing": "Say why the trip is cancelled in the notes.",
    "times_invalid": "The trip can't arrive before it departed.",
    "transporter_missing": "Name the transporter or pick one from your parties.",
    "transporter_invalid": "The transporter must be one of your parties with the trucker or"
    " freight forwarder role.",
}
SHIPMENT_EVENTS.update(
    {
        "shipment.trip_recorded": "Inland trip recorded",
        "shipment.trip_updated": "Inland trip updated",
    }
)


# --- #396 Outgoing payments settle supplier bills (ADR 0372)
MONEY.update(
    {
        "vendor_bill_not_found": "We couldn't find that supplier bill.",
        "vendor_bill_not_payable": (
            "Supplier bill {ref} is {status}: pay a bill once it is approved and while money is "
            "still owed on it."
        ),
        "vendor_bill_wrong_party": (
            "Supplier bill {ref} is from a different supplier than this payee."
        ),
        "vendor_bill_currency_mismatch": (
            "Supplier bill {ref} is in {currency}; pay it in {currency}."
        ),
        "payment_exceeds_outstanding": (
            "That is more than is still owed on supplier bill {ref} ({left} left to pay)."
        ),
        "vendor_bill_settlement_mismatch": (
            "Supplier bill {ref} doesn't show this payment as paid, so it can't be taken off. "
            "Ask an admin to check the bill."
        ),
    }
)
BUYING.update(
    {
        "vendor_bill_has_payments": (
            "Payments are recorded against supplier bill {ref}. Cancel those payments first."
        ),
        "bill_settled_by": "Supplier bill {ref}: {amount} paid by {payment} ({outstanding} left)",
        "bill_settlement_reversed": (
            "Supplier bill {ref}: payment {payment} of {amount} cancelled ({outstanding} left)"
        ),
    }
)


# --- #323 accounting sync (ADR 0395)
ACCOUNTING_PROVIDER_LABELS: Final[dict[str, str]] = {
    "zoho_books": "Zoho Books",
    "xero": "Xero",
    "quickbooks": "QuickBooks Online",
}
ACCOUNTING_ACCOUNT_LABELS: Final[dict[str, str]] = {
    "export_sales": "Export sales",
    "domestic_sales": "Domestic sales",
    "credit_notes": "Sales returns and credits",
    "debit_notes": "Debit notes",
    "bank_charges": "Bank charges",
}
ACCOUNTING_ITEM_LABELS: Final[dict[str, str]] = {"sales": "Sales"}
ACCOUNTING_RECORD_LABELS: Final[dict[str, str]] = {
    "contact": "Customer",
    "invoice": "Invoice",
    "credit_note": "Credit note",
    "debit_note": "Debit note",
    "payment": "Payment",
}
ACCOUNTING_SYNC_ERRORS: Final[dict[str, str]] = {
    "mapping_missing_account": "Map the '{label}' account to a {provider} account.",
    "mapping_missing_tax": "Map the tax treatment '{label}' to a {provider} tax rate.",
    "mapping_missing_item": "Map the '{label}' item to a {provider} item.",
    "mapping_missing_bank_account": (
        "Map the bank account that receives {currency} payments to a {provider} bank account."
    ),
    "tax_default_label": "Invoices without a tax treatment",
    "rate_missing": (
        "{what} is in {currency} but EximFlow has no {currency} to {base} rate for {date}. Record "
        "the rate: {provider} gets EximFlow's rate, never its own."
    ),
    "source_missing": "The record this came from no longer exists.",
    "waiting_for": "Waits for {what} to reach {provider}.",
    "needs_reconnect": "{provider} needs you to sign in again. Reconnect it under Integrations.",
    "provider_rejected": "{provider} refused this: {detail}",
    "provider_unreachable": "{provider} could not be reached after {attempts} attempts.",
    "cancelled_before_sent": (
        "{what} was cancelled in EximFlow before it reached {provider}; nothing was sent."
    ),
    "nothing_to_void": "Nothing to void: {what} never reached {provider}.",
    "outcome_unknown": (
        "{provider} never confirmed whether it received {what}. Check {provider} and void it "
        "there if it is there."
    ),
}
ACCOUNTING: Final[dict[str, str]] = {
    "already_connected": (
        "{current} is already connected as this workspace's books. Disconnect it before "
        "connecting {provider}: two ledgers would book everything twice."
    ),
    "already_connected_race": (
        "Other books were connected to this workspace at the same moment. Refresh to see which."
    ),
    "tally_active": (
        "Tally sync is on for this workspace. Turn it off before connecting {provider}: two "
        "ledgers would book everything twice."
    ),
    "connected": "{provider} connected as the workspace's books",
    "reconnected": "{provider} reconnected",
    "needs_reconnect": "{provider} needs signing in again",
    "disconnected": "{provider} disconnected",
    "void_reason": "Cancelled in EximFlow: {reason}",
    "void_reason_none": "Cancelled in EximFlow",
    "invoice_line": "Invoice {ref}",
    "debit_note_line": "Debit note {ref} on invoice {invoice}",
    "credit_note_line": "Credit note {ref} on invoice {invoice}: {reason}",
}
ACCOUNTING_EVENTS: Final[dict[str, str]] = {
    "accounting.connected": "Accounting books connected",
    "accounting.needs_reconnect": "Accounting books need signing in again",
    "accounting.disconnected": "Accounting books disconnected",
}
TIMER_KIND_LABELS.update({"accounting.reconcile": "an accounting sync update"})
# --- end #323


# --- #255 commissions: sales representatives and commission agreements (ADR 0411). Never the
# word for an AI program: the party role reads "Sales representative".
COMMISSIONS: Final[dict[str, str]] = {
    "agent_not_found": "Choose the sales representative from your parties.",
    "party_role_mismatch": (
        "{name} isn't set up as a sales representative. Add that role to the party first."
    ),
    "rate_needed": "A commission on the {basis} needs a rate (a percentage), not an amount.",
    "amount_needed": (
        "A commission {basis} needs an amount and its currency, not a rate (a percentage)."
    ),
    "rate_range": "The commission rate must be more than 0% and at most 100%.",
    "amount_range": "The commission amount must be more than 0.",
    "currency_invalid": "Choose an ISO 4217 currency for the commission amount.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "agreement_dates": "The agreement can't end before it starts.",
    "scope_buyer_invalid": "Choose the buyers this agreement covers from your customers.",
    "scope_country_invalid": "{country} isn't an ISO 3166 country code.",
    "agreement_not_found": "We couldn't find that commission agreement.",
    "agreement_in_use": (
        "Open sales orders use this commission agreement ({refs}). Choose another agreement on "
        "them, or close them, before archiving it."
    ),
    "agreement_ambiguous": (
        "More than one active commission agreement with {name} covers this order. Choose the "
        "one that applies."
    ),
    "agreement_not_applicable": (
        "{agreement} doesn't cover this order: check its sales representative, buyers, "
        "countries, dates and status."
    ),
    "agreement_needs_party": "Choose the sales representative before the commission agreement.",
    "no_agreement": (
        "No active commission agreement with {name} covers this order's buyer, destination and "
        "date, so no commission is set. Add or pick an agreement later."
    ),
    "created": "Commission agreement {name} added for {representative}",
    "updated": "Commission agreement {name} changed",
    "archived": "Commission agreement {name} archived",
    "order_agent_set": "Sales representative on sales order {ref} set to {representative}",
    "order_agent_cleared": "Sales representative removed from sales order {ref}",
}
COMMISSION_BASIS_LABELS: Final[dict[str, str]] = {
    "fob_value": "FOB value",
    "invoice_value": "Invoice value",
    "fixed_per_unit": "per unit",
    "fixed_per_order": "per order",
}
COMMISSION_EARNED_ON_LABELS: Final[dict[str, str]] = {
    "invoice_finalised": "When the invoice is finalised",
    "payment_received": "When the buyer pays",
}
COMMISSION_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "suspended": "Suspended",
    "ended": "Ended",
}
COMMISSION_EVENTS: Final[dict[str, str]] = {
    "commission_agreement.created": "Commission agreement added",
    "commission_agreement.updated": "Commission agreement changed",
    "commission_agreement.archived": "Commission agreement archived",
    "sales_order.agent_set": "Sales representative changed",
}
EVENT_LINES.update(COMMISSION_EVENTS)
SUBJECT_LABELS.update({"commission_agreement": "Commission agreement"})
# --- #410 application-level external invitations
OUTBOX_KIND_LABELS.update(
    {
        "auth.external_invitation.create": "Invite an outside person",
        "auth.external_invitation.revoke": "Withdraw an outside person's invitation",
    }
)


# --- #349 import lc (ADR 0397)
LC_STATUS_LABELS.update(
    {
        "application_draft": "Application draft",
        "applied": "Applied to the bank",
        "issued": "Issued",
    }
)
LC_ROLE_LABELS: Final[dict[str, str]] = {
    "beneficiary": "Export LC (we are the beneficiary)",
    "applicant": "Import LC (we are the applicant)",
}
LC_LIFECYCLE.update(
    {
        "issue_details_required": (
            "Enter the LC number and issue date the bank gave before marking the LC issued."
        ),
        "approval_required": "Submitting an LC application goes through Approvals.",
        "application_changed": (
            "This LC application changed after it was submitted for approval; reject this "
            "approval and submit the application again."
        ),
        "application_created": "Import LC application {ref} drafted ({currency} {amount})",
        "application_submitted": "Import LC application {ref} submitted for approval",
        "application_approved": "Import LC application {ref} approved: applied to the bank",
        "link_not_for_applicant": (
            "Import LCs aren't linked to sales orders or shipments here yet: the purchase order "
            "is their link."
        ),
        "finance_only": "Import LCs are finance records: your role can't see or change them.",
        "no_number": "application",
    }
)
LETTERS_OF_CREDIT.update(
    {
        "purchase_order_not_found": "Purchase order not found.",
        "purchase_order_not_import": (
            "An import LC pays for an import purchase order; {ref} isn't an import."
        ),
        "purchase_order_cancelled": "Purchase order {ref} is cancelled.",
        "purchase_order_not_priced": (
            "Price purchase order {ref} first: the LC amount is its total."
        ),
        "beneficiary_not_supplier": (
            "The beneficiary of an import LC is a supplier: choose a party with the supplier role."
        ),
        "expiry_past": "The expiry date of an LC application can't be in the past.",
        "application_reasoning": (
            "Submitting this application asks the bank to issue an LC of {currency} {amount} in "
            "favour of {beneficiary}, using the company's credit line."
        ),
        "application_if_approved": "The LC moves to Applied; record the LC number when issued.",
    }
)
ACTION_LABELS.update({"submit_lc_application": "Submit an LC application to the bank"})
EVENT_LINES.update(
    {
        "letter_of_credit.application_created": "Import LC application drafted",
        "letter_of_credit.application_submitted": "Import LC application submitted for approval",
    }
)
# --- end #349


# --- #214 share links
SHARE_LINKS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that share link.",
    "shipment_not_found": "We couldn't find that shipment.",
    "expiry_out_of_range": "Pick an expiry date in the future and no more than {days} days ahead.",
    "document_set_empty": "Choose at least one document to share.",
    "documents_not_on_shipment": "Some of the chosen documents don't belong to this shipment.",
    "document_ids_not_allowed": (
        "A link to the whole shipment shows its documents. To share some of them, choose "
        "'Selected documents'."
    ),
    "shipment_not_shareable": "This shipment is {state}, so it can't be shared.",
    "state_archived": "archived",
    "state_cancelled": "cancelled",
    "share_commercial_not_allowed": (
        "Your role can't see commercial values, so you can't share them. Turn off 'Show "
        "commercial values'."
    ),
    "share_link_needs_approver": (
        "Sharing commercial values or allowing downloads needs someone who can approve. Ask a "
        "colleague who approves to create this link, or turn those options off."
    ),
    "token_shown_once": (
        "This link was already created and its address is shown only once. Revoke it and "
        "create a new one."
    ),
    "former_member": "A former member",
    "audit_created": "Shared shipment {shipment_ref} with {recipient_name} (link ending {hint})",
    "audit_revoked": "Revoked the link for {recipient_name} (ending {hint})",
}
EVENT_LINES.update(
    {
        "share_link.created": "Shared with {recipient_name}",
        "share_link.revoked": "Share link for {recipient_name} revoked",
    }
)


# --- #274 load plan (ADR 0356)
LOAD_PLAN: Final[dict[str, str]] = {
    "no_packing_list": "Save the packing list before drafting the container load plan.",
    "over_payload": "Cargo weighs {gross} kg, over the {limit} kg payload.",
    "near_payload": "Cargo weighs {gross} kg, within 5% of the {limit} kg payload.",
    "over_volume": "Cargo takes {volume} m³, over the {limit} m³ the container holds.",
    "unassigned_one": "1 package not in a container",
    "unassigned_many": "{count} packages not in a container",
    "missing_dimensions": "{count} packages have no dimensions or volume, so the volume is not"
    " computed.",
    "missing_weight": "{count} packages have no gross weight, so the weight is understated.",
    "dg_mixed_classes": "Dangerous goods of classes {classes} share this container: check"
    " segregation.",
}
# --- end #274


# --- #241 bank facilities
BANK_FACILITIES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that bank facility.",
    "drawdown_not_found": "We couldn't find that drawdown on this facility.",
    "bank_not_found": "We couldn't find that bank.",
    "party_role_mismatch": "{name} isn't recorded as a bank. Pick a party with the role bank.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "currency_locked": (
        "This facility already has drawdowns in {currency}, so its currency can't change."
    ),
    "drawdown_currency_mismatch": (
        "This facility is in {currency}; a drawdown must be in {currency} too."
    ),
    "facility_limit_exceeded": (
        "That is more than the {available} still available on this facility. Draw less, or "
        "confirm a temporary excess the bank has allowed."
    ),
    "currency_invalid": "Choose an ISO 4217 currency for the facility.",
    "review_before_sanction": "The review date can't be before the day the facility was sanctioned.",
    "due_before_drawn": "The due date can't be before the day the money was drawn.",
    "repaid_before_drawn": "The repayment date can't be before the day the money was drawn.",
    "repaid_in_future": "The repayment date can't be in the future.",
    "drawn_in_future": "The draw date can't be in the future.",
    "drawdown_already_repaid": "This drawdown was already repaid.",
    "shipment_not_found": "We couldn't find that shipment.",
    "bank_submission_not_found": "We couldn't find that bank submission.",
    "facility_has_outstanding": (
        "This facility still has {count} drawdown(s) outstanding. Record their repayment first."
    ),
    "created": "Bank facility {name} recorded: limit {limit}",
    "updated": "Bank facility {name} changed",
    "archived": "Bank facility {name} archived",
    "drawdown_created": "{facility}: {amount} drawn, due {due}",
    "drawdown_excess": (
        "{facility}: {amount} drawn above what was available ({available}); the excess was "
        "confirmed (allow_excess)."
    ),
    "drawdown_repaid": "{facility}: {amount} repaid on {date}",
    "drawdown_overdue": "{facility}: {amount} drawn on {drawn} was due on {due} and is overdue",
    "no_due_date": "no due date",
    "overdue_what": "drawdown of {amount}",
    "overdue_when": "was due on {date} and isn't repaid",
    "overdue_detail": (
        "{amount} drawn on {drawn} against {facility} was due on {due}. Repay it, or record the "
        "repayment if it has been made."
    ),
}
BANK_FACILITY_EVENTS: Final[dict[str, str]] = {
    "bank_facility.created": "Bank facility recorded",
    "bank_facility.updated": "Bank facility changed",
    "bank_facility.archived": "Bank facility archived",
    "facility_drawdown.created": "Drawdown recorded",
    "facility_drawdown.repaid": "Drawdown repaid",
    "facility_drawdown.overdue": "A drawdown is overdue",
}
SUBJECT_LABELS.update({"bank_facility": "Bank facility"})
TIMER_KIND_LABELS.update(
    {"facility_drawdown_due": "a bank facility drawdown reaching its due date"}
)


# --- #411 desk item states
DESK_ITEM_STATE_LABELS: Final[dict[str, str]] = {
    "done": "Done",
    "waiting_for_you": "Waiting for you",
    "scheduled": "Scheduled",
    "in_progress": "In progress",
    "blocked": "Blocked",
    "open": "Open",
}


# --- #235 supplier rfqs
SUPPLIER_RFQS: Final[dict[str, str]] = {
    "rfq_not_found": "We couldn't find that request for quotation.",
    "product_not_found": "We couldn't find that product in this workspace.",
    "supplier_not_found": "We couldn't find that supplier in this workspace.",
    "not_a_supplier": "{name} isn't a supplier. Add the supplier role to ask them for a quote.",
    "quote_not_found": "We couldn't find that quote on this request.",
    "amount_positive": "A quoted price must be more than zero.",
    "unknown_currency": "That currency isn't one we can quote in. Use a three-letter code like USD.",
    "supplier_not_invited": "That supplier wasn't asked for a quote on this request.",
    "supplier_no_contact": "{name} has no contact with an email address, so we can't ask for a quote.",
    "not_editable": "This request is {status} and can't change any more.",
    "rfq_not_draft": "Only a draft request can be changed or sent.",
    "rfq_not_sent": "Send the request before recording quotes.",
    "invalid_transition": "A request that is {status} can't be moved to {to}.",
    "reason_required": "Say why you are cancelling this request.",
    "created": "Created request for quotation {ref}",
    "updated": "Changed request for quotation {ref}",
    "sent": "Asked {count} supplier(s) for a quote on {ref}",
    "quote_added": "Recorded a quote from {supplier} on {ref}",
    "quote_replaced": "Replaced the quote from {supplier} on {ref}",
    "awarded": "Awarded {ref} to {supplier}",
    "status_changed": "Request {ref} moved from {status} to {to}",
    "approval_cancelled": "The request for quotation was cancelled before this was sent.",
    "message_subject": "Request for quotation {ref}: {product}",
    "message_body": (
        "Dear {name},\n\n"
        "Please send us your best price for {quantity} {unit} of {product} (our reference "
        "{ref}).{needed}\n\n"
        "Please include the price per {unit} and its currency, the Incoterm, the lead time and "
        "how long the price is valid.\n\nThank you."
    ),
    "message_needed": " We need it by {date}.",
    "message_reasoning": "A person asked suppliers for a price on this product and quantity.",
    "message_if_approved": "Sends the request for quotation to {name}.",
    "po_notes": "From request for quotation {ref}.",
}
SUPPLIER_RFQ_EVENTS: Final[dict[str, str]] = {
    "supplier_rfq.created": "Request for quotation created",
    "supplier_rfq.updated": "Request for quotation changed",
    "supplier_rfq.sent": "Request for quotation sent for approval",
    "supplier_rfq.quote_added": "Supplier quote recorded",
    "supplier_rfq.awarded": "Request for quotation awarded",
    "supplier_rfq.cancelled": "Request for quotation cancelled",
    "supplier_rfq.closed": "Request for quotation closed",
}
SUBJECT_LABELS.update({"supplier_rfq": "Request for quotation"})
# The activity feed reads `EVENT_LINES`, not a payload label.
EVENT_LINES.update(SUPPLIER_RFQ_EVENTS)


# --- #233 si draft (ADR 0353)
SI_DRAFT: Final[dict[str, str]] = {
    "invalid": "{field}: {problem}.",
    "empty": "can't be empty",
    "too_long": "is longer than {limit} characters",
    "one_line": "must be on one line",
    "characters": "has characters that can't be printed",
    "count": "must be a whole number from 0 to 9",
    "audit_updated": "Shipping instructions changed: {fields}",
}
SI_FIELD_LABELS: Final[dict[str, str]] = {
    "shipper": "Shipper",
    "consignee": "Consignee",
    "notify": "Notify party",
    "also_notify": "Also notify",
    "transport_document_type": "Transport document",
    "bl_form": "B/L form",
    "originals_count": "Originals",
    "copies_count": "Copies",
    "freight_terms": "Freight",
    "freight_payable_at": "Freight payable at",
    "place_of_receipt": "Place of receipt",
    "place_of_delivery": "Place of delivery",
    "shipping_marks": "Shipping marks",
    "lc_clauses": "LC clauses",
    "special_instructions": "Special instructions",
}
EVENT_LINES.update({"shipment.si_updated": "{ref}: shipping instructions changed"})


# --- #249 CAMT.053 bank statements
PAYMENTS.update(
    {
        "statement_unsupported": "We can't import this statement: {detail}",
        "statement_invalid": "This statement file is damaged or not valid: {detail}",
    }
)


# --- #173 external users
EXTERNAL_USERS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that outside person.",
    "party_not_found": "Choose a company from your parties.",
    "exists": "{email} already has portal access in this workspace.",
    "exists_race": "That address already has portal access in this workspace.",
    "party_role_mismatch": "{party} isn't marked as a {role}. Add that role to the party first.",
    "access_record_not_found": (
        "Some of the chosen records aren't {party}'s, or can't be shared with a {kind}."
    ),
    "not_invited": "Only someone who hasn't signed in yet can be sent the invitation again.",
    "invited": "Invited {name} ({email}) to the portal",
    "invite_resent": "Sent the portal invitation to {email} again",
    "updated": "Updated portal access for {name}",
    "archived": "Removed portal access for {name}",
    "invite_withdrawn": "Withdrew the portal invitation to {email}",
    "invite_sending": "The portal invitation is being sent right now. Try again in a moment.",
    "someone": "Someone",
}
EXTERNAL_USER_KIND_LABELS: Final[dict[str, str]] = {
    "cha": "customs broker",
    "forwarder": "freight forwarder",
    "buyer": "buyer",
    "supplier": "supplier",
}
EXTERNAL_USER_ROLE_LABELS: Final[dict[str, str]] = {
    "customs_broker": "customs broker",
    "freight_forwarder": "freight forwarder",
    "customer": "customer",
    "supplier": "supplier",
}
EVENT_LINES.update(
    {
        "external_user.invited": "Outside person invited to the portal",
        "external_user.updated": "Outside person's portal access changed",
        "external_user.archived": "Outside person's portal access removed",
    }
)


# --- #259 origin detention alerts (selected by free_time_kind)
TRACKING_ALERTS_ORIGIN: Final[dict[str, str]] = {
    "free_days_expiring": "{ref}: free time at origin ends in {hours} h",
    "free_days_expired": "{ref}: free time at origin has ended — charges are accruing",
}

TRACKING_ALERT_DETAILS_ORIGIN: Final[dict[str, str]] = {
    "free_days_expiring": "Container {container}: free time ends {at} UTC. Gate the laden container"
    " in at the port before then.",
    "free_days_expired": "Container {container}: free time ended {at} UTC. Gate the laden"
    " container in at the port to stop the charges.",
}


# --- #316 leads
LEADS: Final[dict[str, str]] = {
    "source_not_found": "Lead source not found.",
    "signature_invalid": (
        "The lead's signature doesn't match. Sign the raw body with the source's secret "
        "(X-EximFlow-Signature: sha256=<hex HMAC-SHA256>)."
    ),
    "body_invalid": "Send the lead as a JSON object or as a form (name=value&...).",
    "lead_empty": "The lead has no email, phone, message or product we could read.",
    "too_large": "A lead can be at most {limit_kb} KB.",
    "too_many": "Too many leads for this source. Try again in {seconds} seconds.",
    "name_taken": "A lead source named '{name}' already exists.",
    "owner_not_member": "The default owner must be an active member of this workspace.",
    "marketplace_kind": "Only a marketplace source can name a marketplace.",
}
NOTIFICATION_KIND_LABELS["lead_received"] = "New leads"
NOTIFICATION_TEXT["lead_received"] = {
    "title": "New lead from {source}",
    "body": "{record} · {who}",
}
IMPORT_KIND_LABELS["leads"] = "leads"
IMPORT_FIELD_LABELS.update(
    {
        "message": "Message",
        "lead_reference": "Lead reference",
        "lead_source": "Lead source",
    }
)
IMPORT_FIELD_NOTES["leads"] = {
    "lead_source": (
        "The name of one of your lead sources (Settings, Lead sources). Leave it empty for a "
        "marketplace export without a source."
    ),
    "lead_reference": (
        "The marketplace's own id of the lead. The same id twice from the same lead source (or "
        "twice with no lead source) is a duplicate."
    ),
    "contact_name": "The buyer's name, as the lead gave it. Not checked.",
    "legal_name": "The buyer's company, as the lead gave it. No party is created from it.",
    "email": "The buyer's email. The same email and product within 14 days is a duplicate.",
    "phone": "The buyer's phone number.",
    "country": "The buyer's country, as the lead gave it.",
    "name": "What the buyer asked for, in their words.",
    "quantity": "The quantity in the buyer's words, like 2 FCL monthly.",
    "message": "The buyer's message.",
}
IMPORT_ROW_ERRORS.update(
    {
        "lead_source_unknown": "No lead source is named '{value}'. Add it in Settings first.",
        "lead_unreachable": "Add an email or phone number for this lead.",
        "lead_email_invalid": "'{value}' isn't an email address.",
    }
)
IMPORT_DUPLICATE_REASONS.update(
    {
        "lead_source_ref": "Same lead reference as {other}",
        "lead_email_product": "Same email and product within 14 days as {other}",
    }
)


# --- #294 returns (ADR 0413)
RETURNS: Final[dict[str, str]] = {
    "return_not_found": "We couldn't find that return.",
    "buyer_not_found": "We couldn't find that buyer in this workspace.",
    "shipment_not_found": "We couldn't find that shipment in this workspace.",
    "invoice_not_found": "We couldn't find that invoice in this workspace.",
    "line_not_found": "We couldn't find that shipment line.",
    "shipment_not_export": "Only goods we exported can be returned: {ref} is an import.",
    "buyer_not_on_shipment": "That buyer isn't the customer on shipment {ref}.",
    "invoice_not_for_shipment": "Invoice {number} isn't for shipment {ref}.",
    "line_not_on_shipment": "That line isn't on shipment {ref}.",
    "invoice_line_unsupported": (
        "Invoices don't carry lines of their own yet: pick the shipment line instead."
    ),
    "line_without_product": "Line {line_no} of {ref} has no product, so it can't be returned.",
    "unit_not_on_line": (
        "Line {line_no} is counted in {units}: return it in one of those, not {unit}."
    ),
    "quantity_exceeds_shipped": (
        "Only {available} {unit} of line {line_no} can still come back"
        " ({shipped} shipped, {returned} already returned)."
    ),
    "duplicate_line": "A shipment line can appear only once on a return.",
    "not_editable": "This return is {status} and can't be changed any more.",
    "transition_not_allowed": "A return that is {status} can't be moved to {to}.",
    "transition_not_physical": "Nothing comes back on this return, so it can't be {to}.",
    "transition_physical": "The goods come back on this return: record them in transit first.",
    "cancel_has_records": (
        "This return already has a credit note or a re-import shipment: cancel those first."
    ),
    "reason_required": "Say why you are cancelling this return.",
    "finance_required": "Agreeing a credit note needs finance access.",
    "trade_required": "Agreeing a return needs trade access.",
    "credit_note_needs_invoice": "Link the invoice first: a credit note is raised against it.",
    "credit_note_needs_value": (
        "The returned lines have no value, so there is no amount to credit."
    ),
    "credit_note_currency": (
        "The returned goods are valued in {currency} but invoice {number} is in {invoice_currency}."
    ),
    "reimport_not_applicable": "Nothing comes back on this return, so there is nothing to re-import.",
    "reimport_exists": "This return already has its re-import shipment ({ref}).",
    "reimport_not_agreed": "Agree the return before creating its re-import shipment.",
    "created": "Created return {ref} from shipment {shipment}",
    "updated": "Changed return {ref}",
    "agreed": "Agreed return {ref}: {resolution}",
    "agreed_credit_note": "Agreed return {ref}: credit note {note} for {amount}",
    "reimport_created": "Created re-import shipment {shipment} for return {ref}",
    "status_changed": "Return {ref} moved from {status} to {to}",
    "note_reason": "Return {ref}: {count} line(s) sent back ({reasons})",
    "next_replacement": "Create a replacement order for the returned goods.",
    "next_repair": "Repair the goods and ship them back to the buyer.",
    "stock_not_tracked": (
        "Received goods are not booked into stock from a return yet: record them as a lot by"
        " hand, on hold until checked."
    ),
    "line_unit_changed": (
        "Line {line_no} is now counted in {units}, but return {return_ref} counts it in {unit}:"
        " set the shipment line's unit back first."
    ),
    "line_removed_agree": (
        "{count} line(s) of return {ref} are no longer on the shipment: take them off the return,"
        " then agree it."
    ),
    "line_removed_reimport": (
        "{count} line(s) of return {ref} are no longer on shipment {shipment}, so the re-import"
        " shipment can't carry them: create it by hand."
    ),
}
RETURN_RESOLUTION_LABELS: Final[dict[str, str]] = {
    "credit_note": "Credit note",
    "replacement": "Replacement",
    "repair": "Repair",
    "discount_kept": "Buyer keeps the goods at a discount",
    "write_off": "Write-off",
}
RETURN_REASON_LABELS: Final[dict[str, str]] = {
    "quality": "Quality",
    "damage": "Damage",
    "wrong_item": "Wrong item",
    "short_shelf_life": "Short shelf life",
    "excess": "Excess quantity",
    "other": "Other",
}
RETURN_EVENTS: Final[dict[str, str]] = {
    "return.created": "Return opened",
    "return.updated": "Return changed",
    "return.agreed": "Return agreed",
    "return.reimport_created": "Re-import shipment created",
    "return.in_transit": "Returned goods in transit",
    "return.received": "Returned goods received",
    "return.closed": "Return closed",
    "return.cancelled": "Return cancelled",
}
SUBJECT_LABELS.update({"return": "Return"})
# The activity feed reads `EVENT_LINES`, not a payload label.
EVENT_LINES.update(RETURN_EVENTS)
# --- end #294


# --- #199 split merge (ADR 0351)
SHIPMENT_EVENTS.update(
    {
        "shipment.split": "Shipment split",
        "shipment.merged": "Shipments merged",
    }
)
SHIPMENT.update(
    {
        "not_splittable_closed": (
            "Shipment {ref} is closed or cancelled, so it can't be split or merged."
        ),
        "not_splittable_sailed": (
            "Shipment {ref} is past cargo ready, so it can't be split or merged any more."
        ),
        "not_splittable_final_document": (
            "Shipment {ref} has a finalised document, so it can't be split or merged any more."
        ),
        "line_packed": (
            "Line {line_no} is packed (in a container or on the packing list). Unpack it first."
        ),
        "split_quantity_not_positive": "Move a quantity above zero.",
        "split_quantity_above_line": "You can't move more than the line holds.",
        "split_quantity_precision": "The quantity has more decimals than its unit allows.",
        "split_quantity_packages": (
            "The number of packages must be a whole number from 0 to the line's packages."
        ),
        "split_quantity_unknown_line": "One of the lines isn't on this shipment.",
        "split_quantity_duplicate_line": "List each line once.",
        "split_takes_everything": (
            "That would move every line. Leave at least part of one line on this shipment."
        ),
        "merge_incompatible": "These shipments can't be merged: their {fields} differ.",
        "merge_source_not_planning": (
            "Shipment {ref} is past planning or no longer open, so it can't be merged into another."
        ),
        "merge_has_children": (
            "Shipment {ref} still has {kinds}, which would stay behind. Remove them first."
        ),
        "line_reserved": "Line {line_no} still has {kinds}. Release or reverse it first.",
        "merged_into": "Merged into {ref}: {reason}",
        "split_created": "Created shipment {ref}, split from {source}",
        "split_audit": "{ref}: lines split off to {created}",
        "merge_audit": "{ref}: merged {refs}",
    }
)
SPLIT_MERGE_FIELD_LABELS: Final[dict[str, str]] = {
    "customer": "customer",
    "consignee": "consignee",
    "trade_direction": "trade direction",
    "currency": "currency",
    "incoterm": "Incoterm",
    "entity": "legal entity",
}
SPLIT_MERGE_CHILD_LABELS: Final[dict[str, str]] = {
    "booking": "a booking",
    "container": "containers",
    "document": "documents",
    "task": "open tasks",
    "licence_drawdown": "export licence drawdowns",
}
SPLIT_MERGE_RESERVATION_LABELS: Final[dict[str, str]] = {
    "lot_allocation": "stock reserved from a lot",
    "licence_drawdown": "an export licence drawdown",
}
# --- end #199


# --- #220 dg declaration (ADR 0352)
DG_DECLARATION: Final[dict[str, str]] = {
    "no_dg_lines": (
        "This shipment has no dangerous goods line. Add a line for a product marked as"
        " dangerous goods, with its DG details, first."
    ),
    "incomplete": (
        "The DG declaration isn't complete yet: fill in {fields} before generating the"
        " dangerous goods declaration."
    ),
    "line_unknown": "Line {line_id} isn't a dangerous goods line of this shipment.",
    "revision_reason_required": (
        "This DG declaration is final. Give a reason of at least 5 characters to change it."
    ),
    "line_invalid": "Line {line_no}: {problem}.",
    "unit_unknown": "the net quantity unit must be a unit of mass or volume, like KGM or LTR",
    "quantity_without_unit": "give the unit of the net quantity",
    "unit_without_quantity": "give the net quantity for its unit",
    "audit_updated": "DG declaration changed: {fields}",
    "audit_reopened": "DG declaration reopened: {reason}",
    "audit_finalized": "DG declaration final with {name}",
}
DG_DECLARATION_FIELD_LABELS: Final[dict[str, str]] = {
    "emergency_contact_name": "24-hour emergency contact",
    "emergency_contact_phone": "Emergency telephone",
    "signatory_name": "Name of the person signing",
    "signatory_position": "Position of the person signing",
    "place_of_signing": "Place of signing",
    "packing_certificate_name": "Person responsible for packing the container",
    "additional_information": "Additional information",
    "technical_name": "Technical name",
    "limited_quantity": "Limited quantity",
    "net_quantity": "Net quantity",
    "net_quantity_unit": "Net quantity unit",
    "status": "Status",
}
EVENT_LINES.update({"shipment.dg_declaration_updated": "{ref}: DG declaration changed"})


# --- #324 package labels (ADR 0360)
LABEL_SHEETS: Final[dict[str, str]] = {
    "no_packing_list": "Save the packing list before printing labels.",
    "labels_too_many": "That makes {count} labels, over the limit of {limit}. Ask for a range of"
    " packages, for example 1-500.",
    "package_range_invalid": 'The package range "{range}" can\'t be used. Write package numbers'
    " like 1-20 or 1-20,25,30-35, and use numbers the packing list has.",
    "options_not_supported": "Options are only for package labels (type LABELS).",
}
# --- end #324


# --- #285 document sets (ADR 0357)
DOCUMENT_SETS: Final[dict[str, str]] = {
    "not_found": "Document set not found.",
    "archived": "This document set is archived. Restore it before changing, merging or sending it.",
    "shipment_not_found": "We couldn't find that shipment, or it's archived.",
    "document_foreign": (
        "Every document in a set must be a live, current document of the set's shipment "
        "(not another set's merged file). {count} of them aren't."
    ),
    "document_cost_bearing": (
        "Documents that show supplier costs can't be in a document set. {count} of them do."
    ),
    "item_duplicate": "Each document can be in a set only once.",
    "lc_not_found": "We couldn't find that letter of credit.",
    "recipient_not_found": "We couldn't find that recipient among your active parties.",
    "has_drafts": (
        "A bank presentation needs finalised documents. Finalise these first: {documents}."
    ),
    "item_outdated": (
        "These documents were archived or replaced by a newer version since they were added: "
        "{documents}. Update the set first."
    ),
    "item_not_pdf": "Only PDF documents can be merged. These aren't PDFs: {documents}.",
    "merge_failed": "We couldn't merge the documents: {detail}",
    "pdf_unavailable": "We couldn't make the cover page: PDF rendering isn't available right now.",
    "not_merged": (
        "Merge the set before sending it: it hasn't been merged, or it changed since it was."
    ),
    "channel_unavailable": "Document sets can't be sent through {channel} yet.",
    "created": "Created document set {name}",
    "updated": "Updated document set {name}",
    "merged": "Merged document set {name} into one PDF",
    "sent": "Sent document set {name} to {party}",
    "archived_audit": "Archived document set {name}",
    "send_subject": "{name} - shipment {ref}",
    "send_body": "Hello,\n\nPlease find attached {name} for shipment {ref}: {documents}.{note}",
    "send_note": "\n\n{note}",
    # Cover page
    "cover_title": "Document set",
    "cover_shipment": "Shipment",
    "cover_purpose": "Purpose",
    "cover_lc": "Letter of credit",
    "cover_recipient": "For",
    "cover_no": "No.",
    "cover_document": "Document",
    "cover_number": "Number",
    "cover_originals": "Originals",
    "cover_copies": "Copies",
    "cover_pages": "Pages",
    "cover_footer": (
        "Each document is included once. Print the originals and copies shown for each."
    ),
}
DOCUMENT_SET_PURPOSES: Final[dict[str, str]] = {
    "bank_presentation": "Bank presentation",
    "buyer": "Buyer",
    "customs_broker": "Customs broker",
    "insurer": "Insurer",
    "other": "Other",
}
DOCUMENT_TYPES.update({"DOCUMENT_SET": "Document set"})
SUBJECT_LABELS.update({"document_set": "Document set"})
EVENT_LINES.update(
    {
        "document_set.created": "Document set {name} created",
        "document_set.updated": "Document set {name} changed",
        "document_set.merged": "Document set {name} merged into one PDF",
        "document_set.sent": "Document set {name} sent",
        "document_set.archived": "Document set {name} archived",
    }
)
# --- end #285


# --- #146 FTA origin worksheets (ADR 0287)
ORIGIN: Final[dict[str, str]] = {
    "worksheet_not_found": "We couldn't find that origin worksheet.",
    "product_not_found": "We couldn't find that product.",
    "product_archived": "This product is archived. Restore it before filling an origin worksheet.",
    "origin_agreement_unknown": "We don't know the trade agreement {code}.",
    "origin_agreement_not_in_force": (
        "{agreement} applies from {date}. Start the worksheet's validity on or after that day."
    ),
    "origin_rule_not_found": "{agreement} has no product-specific rule for HS {hs_code}.",
    "origin_hs_code_required": (
        "This product has no HS code. Add one to the product or enter it on the worksheet."
    ),
    "origin_input_currency_mismatch": (
        "Every input must be in the price currency ({currency}). Convert input {number} first."
    ),
    "origin_currency_invalid": "{currency} isn't a currency we can use for prices.",
    "origin_amount_precision": "{currency} amounts can't have that many decimal places.",
    "origin_validity_order": "The validity can't end before it starts.",
    "origin_supplier_not_found": "We couldn't find the supplier given for input {number}.",
    "origin_evidence_not_found": "We couldn't find the evidence document given for input {number}.",
    "origin_worksheet_not_passing": (
        "Only a worksheet that passes can be confirmed. Fix the inputs or the rule first."
    ),
    "origin_worksheet_confirmed": "This origin worksheet is already confirmed.",
    "audit_created": "Origin worksheet for {agreement} created: {status}",
    "audit_updated": "Origin worksheet for {agreement} changed: {status}",
    "audit_confirmed": "Origin worksheet for {agreement} confirmed",
    "audit_superseded": "Origin worksheet for {agreement} replaced by a new version",
}
ORIGIN_RULE_LABELS: Final[dict[str, str]] = {
    "CTH": "change of tariff heading",
    "CTSH": "change of tariff subheading",
    "CC": "change of chapter",
    "RVC": "regional value content",
    "WO": "wholly obtained",
    "CTH_OR_RVC": "change of tariff heading or regional value content",
}
ORIGIN_RESULT: Final[dict[str, str]] = {
    "pass": "Passes {rule} under {agreement} (rule for HS {prefix}).",
    "fail": "Fails {rule} under {agreement} (rule for HS {prefix}).",
    "level_chapter": "chapter",
    "level_heading": "heading",
    "level_subheading": "subheading",
    "build_down": "build-down",
    "build_up": "build-up",
    "originating_party": "originating ({country}, a party to the agreement)",
    "originating_cumulation": "originating by cumulation ({country})",
    "origin_unknown": "origin unknown: counted as non-originating",
    "non_originating": "non-originating ({country})",
    "shift": "{level} {source} → {target}",
    "no_shift": "{level} {source} → {target}: no change",
    "too_short": "HS code too short to compare the {level}",
    "within_de_minimis": "{note}; within de minimis",
    "not_wholly_obtained": "{note}; a wholly obtained product can't use it",
    "shift_all": "Every non-originating input changes {level}.",
    "shift_de_minimis": (
        "{count} non-originating input(s) don't change {level}, but they are worth {pct} % of"
        " the price, within the {limit} % de minimis."
    ),
    "shift_failed": (
        "{count} non-originating input(s) don't change {level} and are worth {pct} % of the"
        " price, above the {limit} % de minimis."
    ),
    "rvc_met": "Regional value content {rvc} % ({method}) meets the {threshold} % threshold.",
    "rvc_short": "Regional value content {rvc} % ({method}) is below the {threshold} % threshold.",
    "wo_met": "Every input originates in the agreement's countries.",
    "wo_failed": "{count} input(s) don't originate in the agreement's countries.",
}
ORIGIN_EVENTS: Final[dict[str, str]] = {
    "origin_worksheet.created": "Origin worksheet created",
    "origin_worksheet.updated": "Origin worksheet changed",
    "origin_worksheet.confirmed": "Origin worksheet confirmed",
    "origin_worksheet.superseded": "Origin worksheet replaced by a new version",
}
EVENT_LINES.update(
    {
        "origin_worksheet.created": "Origin worksheet for {agreement_code}: {result_status}",
        "origin_worksheet.updated": "Origin worksheet for {agreement_code}: {result_status}",
        "origin_worksheet.confirmed": "Origin worksheet for {agreement_code} confirmed",
        "origin_worksheet.superseded": "Origin worksheet for {agreement_code} replaced",
    }
)
SUBJECT_LABELS.update({"origin_worksheet": "Origin worksheet"})


# --- #308 cases
CASES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that case.",
    "party_not_found": "We couldn't find that party in this workspace.",
    "owner_not_found": "The owner must be an active member of this workspace.",
    "owner_cannot_write": "The owner gets the case's deadline alert, so choose someone who can "
    "edit cases.",
    "resolution_note_required": "Say how the case was resolved before you resolve it.",
    "transition_not_allowed": "A case can't move from {status} to {to}.",
    "link_subject_not_found": "We couldn't find that {kind} in this workspace.",
    "link_not_found": "We couldn't find that link on this case.",
    "thread_already_has_case": "This conversation already has a case.",
    "no_party": "Link this conversation to a customer or supplier before opening a case.",
    "thread_link_fixed": "The conversation a case was opened from stays linked to it.",
    "case_closed": "This case is closed. Reopen it to change it.",
    "no_subject": "Case from the inbox",
    "created": "Case {ref} opened: {subject}",
    "updated": "Case {ref} changed",
    "status_changed": "Case {ref} moved from {status} to {to}",
    "link_added": "Case {ref}: linked a {kind}",
    "link_removed": "Case {ref}: unlinked a {kind}",
    "settings_changed": "Case response targets changed",
    "overdue_what": "“{subject}” is past its response target",
    "overdue_when": "(due {date})",
    "overdue_detail": "Case {ref} was due for a response by {date} and is still open.",
}
CASE_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "waiting_on_party": "Waiting on the other party",
    "waiting_on_us": "Waiting on us",
    "resolved": "Resolved",
    "closed": "Closed",
    "reopened": "Reopened",
}
CASE_EVENTS: Final[dict[str, str]] = {
    "case.created": "Case opened",
    "case.updated": "Case changed",
    "case.status_changed": "Case status changed",
    "case.link_added": "Record linked to a case",
    "case.link_removed": "Record unlinked from a case",
    "case.overdue": "Case past its response target",
    "case_settings.changed": "Case response targets changed",
}
SUBJECT_LABELS.update({"case": "Case"})
MATCHED_ON_LABELS.update({"subject": "Subject"})
TIMER_KIND_LABELS.update({"case.overdue": "a case's response target passing"})
# --- end #308


# --- #295 lc report (ADR 0394)
REPORT_TITLES.update({"lc": "Letters of credit"})
REPORT_DESCRIPTIONS.update(
    {
        "lc": (
            "Every letter of credit with amount, drawn and balance, latest shipment date, "
            "expiry and status, so LCs about to expire with money undrawn stand out."
        )
    }
)


# --- #317 origin certificates (ADR 0359)
ORIGIN_CERTIFICATES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that certificate of origin on this shipment.",
    "certificate_line_foreign": "Line {line} isn't a line of this shipment.",
    "criterion_on_non_preferential": (
        "Only a preferential certificate states an origin criterion. Remove the criterion or"
        " make the certificate preferential."
    ),
    "agreement_required": (
        "A preferential certificate names the trade agreement it is issued under."
    ),
    "agreement_on_non_preferential": (
        "A non-preferential certificate isn't issued under a trade agreement. Remove the"
        " agreement or make the certificate preferential."
    ),
    "form_unknown": (
        "{form} isn't a {kind} certificate form for goods from {exporting} to {importing}."
        " Choose one of the listed forms."
    ),
    "issuing_body_invalid": (
        "The issuing body must be one of your parties marked as a certifying body."
    ),
    "origin_country_required": (
        "State the country of origin of line {line}: neither the line nor its product has one."
    ),
    "exporting_country_required": (
        "State the exporting country: the shipment has no origin country."
    ),
    "field_required": "{field} can't be empty.",
    "certificate_transition_invalid": "A certificate that is {status} can't be marked {to}.",
    "certificate_issued_locked": (
        "This certificate has been issued: its form, agreement, countries, issuing body and"
        " lines can't change."
    ),
    "certificate_not_draft": (
        "Only a draft certificate's form, agreement, countries, issuing body and lines can change."
    ),
    "certificate_cancelled": "This certificate was cancelled and can't be changed.",
    "issued_before_applied": (
        "The certificate can't be issued before it was applied for ({applied_on})."
    ),
    "issued_document_invalid": (
        "Link the issued certificate as an uploaded document of type 'Certificate of origin"
        " (issued)' on this shipment."
    ),
    "audit_created": "Certificate of origin {form} added",
    "audit_updated": "Certificate of origin {form} changed",
    "audit_transition": "Certificate of origin {form} {status}",
}
ORIGIN_CERTIFICATE_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "draft",
    "applied": "applied for",
    "issued": "issued",
    "rejected": "rejected",
    "cancelled": "cancelled",
}
ORIGIN_KIND_LABELS: Final[dict[str, str]] = {
    "non_preferential": "non-preferential",
    "preferential": "preferential",
}
EVENT_LINES.update(
    {
        "origin_certificate.created": "Certificate of origin added: {form_code}",
        "origin_certificate.updated": "Certificate of origin changed: {form_code}",
        "origin_certificate.applied": "Certificate of origin applied for: {form_code}",
        "origin_certificate.issued": "Certificate of origin issued: {form_code}",
        "origin_certificate.rejected": "Certificate of origin rejected: {form_code}",
        "origin_certificate.cancelled": "Certificate of origin cancelled: {form_code}",
    }
)
DOCUMENT_TYPES.update({"COO_CERT": "Certificate of origin (issued)"})
# --- end #317


# --- #325 legalisation (ADR 0361)
LEGALISATION: Final[dict[str, str]] = {
    "shipment_not_found": "We couldn't find that shipment in this workspace.",
    "not_found": "We couldn't find that legalisation job on this shipment.",
    "step_not_found": "We couldn't find that step on this legalisation job.",
    "document_foreign": "Only documents of this shipment can be legalised on it.",
    "steps_required": "None of these documents has a legalisation rule on the buyer, so add the"
    " steps yourself.",
    "steps_locked": "The steps can't be replaced once one of them has moved. Edit the step"
    " instead.",
    "step_transition_invalid": "That step can't move to {to} while it is {current}.",
    "step_out_of_order": "Finish the previous step before submitting this one.",
    "step_reopen_blocked": "Reopen the later steps first: one of them has already started.",
    "reason_required": "Say why the authority rejected this step.",
    "step_dates_invalid": "The dates don't fit the step's status, or it finished before it was"
    " submitted.",
    "currency_unknown": "That isn't a currency we can record a fee in.",
    "fee_precision": "That fee has more decimals than the currency allows.",
    "reminder_task": "Legalisation for {ref} is needed by {date}",
    "reminder_detail": "{open} of {total} legalisation steps are not finished. Chase the next one"
    " with its authority.",
}

LEGALISATION_STEP_LABELS: Final[dict[str, str]] = {
    "chamber_of_commerce": "Chamber of commerce",
    "ministry_of_foreign_affairs": "Ministry of foreign affairs",
    "apostille": "Apostille",
    "embassy": "Embassy",
    "consulate": "Consulate",
    "notary": "Notary",
    "other": "Other authority",
}

LEGALISATION_EVENTS: Final[dict[str, str]] = {
    "legalisation.created": "Legalisation started",
    "legalisation.updated": "Legalisation changed",
    "legalisation.step_updated": "Legalisation step updated",
    "legalisation.status_changed": "Legalisation status changed",
    "legalisation.archived": "Legalisation archived",
    "legalisation.reminder": "Legalisation deadline approaching",
}
TIMER_KIND_LABELS.update({"legalisation.needed_by": "a legalisation job's needed-by date"})
# --- end #325


# --- #284 guarantees
BANK_GUARANTEES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that bank guarantee.",
    "party_not_found": "We couldn't find that party in this workspace.",
    "bank_not_found": "We couldn't find that bank.",
    "party_role_mismatch": "{name} isn't recorded as a bank. Pick a party with the role bank.",
    "currency_invalid": "Choose an ISO 4217 currency for the guarantee.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "expiry_before_issue": "The expiry date can't be before the issue date.",
    "claim_period_before_issue": "The claim period can't end before the issue date.",
    "linked_record_invalid": (
        "Link the guarantee to at most one order, letter of credit or customs record, and pick "
        "one that exists."
    ),
    "field_locked": (
        "Once a guarantee is active its {field} can't change. Record a reduction or an extension "
        "instead."
    ),
    "not_editable": "A guarantee that is {status} can't be changed.",
    "transition_not_allowed": "A guarantee that is {status} can't be moved to {to}.",
    "event_not_allowed": "A guarantee that is {status} can't take a {kind}.",
    "event_invalid": "A {kind} doesn't take that field.",
    "reason_required": "Say why you are cancelling this guarantee.",
    "event_before_issue": "That date is before the guarantee was issued.",
    "amount_required": "A {kind} needs an amount.",
    "result_required": "A claim needs a result: paid, refused or pending.",
    "reduction_not_lower": "A reduction must lower the amount below {current}.",
    "claim_exceeds_amount": "A claim can't be more than the current amount of {current}.",
    "extension_not_later": "An extension must move the expiry date later than {expiry}.",
    "label": "Bank guarantee",
    "created": "Bank guarantee {label} recorded: {amount}",
    "updated": "Bank guarantee {label} changed",
    "activated": "Bank guarantee {label} is active",
    "reduced": "Bank guarantee {label} reduced to {amount}",
    "claimed": "Claim of {amount} on bank guarantee {label}: {result}",
    "extended": "Bank guarantee {label} extended to {date}",
    "released": "Bank guarantee {label} released",
    "cancelled": "Bank guarantee {label} cancelled",
    "expired": "Bank guarantee {label} expired on {date}",
    "what": "{amount} guarantee",
    "when_expiry": "expires on {date} ({days} days left)",
    "when_claim_end": "claim period ends on {date}",
    "detail_expiry": (
        "{amount} guarantee {label} expires on {date}. Ask the bank to release it, or extend it, "
        "before then; the bank keeps charging commission until the original is returned."
    ),
    "detail_claim_end": (
        "The claim period of {amount} guarantee {label} ends on {date}. After that day it lapses "
        "and can be released."
    ),
}
BANK_GUARANTEE_EVENTS: Final[dict[str, str]] = {
    "bank_guarantee.created": "Bank guarantee recorded",
    "bank_guarantee.updated": "Bank guarantee changed",
    "bank_guarantee.activated": "Bank guarantee activated",
    "bank_guarantee.reduced": "Bank guarantee reduced",
    "bank_guarantee.claimed": "Claim recorded on a bank guarantee",
    "bank_guarantee.extended": "Bank guarantee extended",
    "bank_guarantee.released": "Bank guarantee released",
    "bank_guarantee.cancelled": "Bank guarantee cancelled",
    "bank_guarantee.expired": "Bank guarantee expired",
    "bank_guarantee.deadline": "A bank guarantee deadline is near",
}
SUBJECT_LABELS.update({"bank_guarantee": "Bank guarantee"})
# The activity feed reads `EVENT_LINES`, not a payload label.
EVENT_LINES.update(BANK_GUARANTEE_EVENTS)
TIMER_KIND_LABELS.update({"guarantee_deadline": "a bank guarantee reaching a deadline"})


# --- #60 invoice finalise tax checks (ADR 0281 amendment)
PAYMENTS.update(
    {
        "invoice_tax_requirements_unmet": (
            "This invoice can't be issued under its tax treatment yet. Fix each problem listed "
            "(the treatment, a registration or the buyer's tax id) and issue it again."
        ),
    }
)


# --- #69 proof-of-export evidence tasks from the invoice's tax treatment
EVIDENCE_TASKS: Final[dict[str, str]] = {
    "title": "Collect proof of export for {ref}",
    "needed": "Needed: {documents}.",
    "document": "{name} ({code})",
    "consequence": "If missing: {consequence}",
    "to_verify": "Deadline to verify: {note}",
    "verify_unknown": "the treatment was still to be verified when the invoice was issued",
    "pending": "No due date yet: it is set when the export date is recorded ({rule}).",
    "no_start": "No due date: {rule}.",
    "earlier_payment": (
        "Counted from {date}, the earlier of the invoice date and the first advance recorded for "
        "its order. A payment received before that date starts the period earlier: check the "
        "due date."
    ),
    "created": "Proof-of-export task opened for invoice {ref}",
    "due_set": "Proof-of-export due date set to {date} for invoice {ref}",
    "closed": (
        "Closed automatically: every document needed as proof of export for invoice {ref} is on "
        "shipment {shipment}."
    ),
    # --- #511 evidence alternatives
    "one_of": "And one of: {options}.",
    "one_of_only": "Needed, one of: {options}.",
    # --- end #511
}
# --- end #69


# --- #115 export-control API (ADR 0284)
EXPORT_CONTROLS: Final[dict[str, str]] = {
    "regime_unknown": (
        "{regime} isn't an export-control list in the country packs this workspace works with."
    ),
    "code_invalid": "{code} isn't a code on the {regime} list.",
    "not_listed_with_code": (
        "A product that isn't on the {regime} list has no control code. Remove the code, or "
        "untick not listed."
    ),
    "code_missing": "Give the {regime} control code, or mark the product as not listed.",
    "classification_exists": (
        "This product already has a {regime} classification. Change that one, or archive it first."
    ),
    "classification_not_found": "That export-control classification wasn't found.",
    "document_not_found": "That document wasn't found, or it was archived.",
    "classified": "{sku} classified under {regime}: {code}",
    "reclassified": "{sku} export-control classification under {regime} changed",
    "classification_archived": "{sku} classification under {regime} archived",
    "licence_not_found": "That export licence wasn't found.",
    "licence_number_exists": "A {regime} licence numbered {number} is already recorded.",
    "entity_not_found": "That legal entity wasn't found, or it was archived.",
    "amount_precision": "{currency} amounts can't have more decimals than the currency uses.",
    "party_not_found": "That party wasn't found.",
    "product_not_found": "That product wasn't found.",
    "currency_locked": (
        "Value has already been drawn against this licence, so its currency can't change."
    ),
    "unit_locked": (
        "Quantity has already been drawn against this licence, so its unit can't change."
    ),
    "value_required": "{field} can't be empty.",
    "general_name_required": "A general licence needs its name (such as the OGEL's).",
    "validity_order": "A licence can't expire before it starts.",
    "value_cap_currency": "A value cap needs its currency.",
    "quantity_cap_unit": "A quantity cap needs its unit.",
    "licence_has_drawdowns": (
        "Shipments have drawn against this licence. Reverse those drawdowns before archiving it."
    ),
    "statement_not_found": "That end-user statement wasn't found.",
    "statement_validity_order": "A statement can't expire before it was signed.",
    "licence_created": "{regime} licence {number} recorded",
    "licence_updated": "{regime} licence {number} changed",
    "licence_archived": "{regime} licence {number} archived",
    "statement_added": "End-user statement from {party} added to licence {number}",
    "statement_archived": "End-user statement from {party} removed from licence {number}",
}
SUBJECT_LABELS.update({"export_licence": "Export licence"})
EVENT_LINES.update(
    {
        "product.export_control.classified": "Export-control classification recorded",
        "product.export_control.changed": "Export-control classification changed",
        "product.export_control.archived": "Export-control classification archived",
        "export_licence.created": "Export licence recorded",
        "export_licence.changed": "Export licence changed",
        "export_licence.archived": "Export licence archived",
    }
)
# --- end #115


# --- #116 export-control checks (ADR 0284)
EXPORT_CONTROL_CHECKS: Final[dict[str, str]] = {
    "unresolved_order": (
        "Export controls aren't settled for every line of this order: classify each product, "
        "then decide whether each line needs a licence."
    ),
    "unresolved_declaration": (
        "Export controls aren't settled for every line of this shipment: settle them on the "
        "sales order before filing the export declaration. A line shipped without a sales-order "
        "line is first linked to the order line it delivers."
    ),
    "line_not_found": "That line isn't on this sales order.",
    "line_has_no_product": "Choose the line's product before deciding on its export controls.",
    "product_not_classified": (
        "Classify the product under {regime} before deciding on this line's export controls."
    ),
    "order_not_open": "A {status} sales order's export-control decisions can't change.",
    "reason_required": "Give the reason no licence is needed.",
    "override_reason_required": 'Give the reason for letting a "yes" answer go ahead.',
    "licence_missing": "Choose the licence that covers this line.",
    "licence_unexpected": "A licence is linked only when one is needed.",
    "licence_not_found": "Choose a licence the selling company holds.",
    "licence_regime_mismatch": "That licence was issued under {licence_regime}, not {regime}.",
    "catch_all_required": (
        "Answer the catch-all questions for a product that isn't on the list: military end use, "
        "a concern about weapons of mass destruction, a sanctioned end user."
    ),
    "override_unneeded": 'Nothing to override: no answer is "yes".',
    "override_forbidden": 'Only people who decide approvals can let a "yes" answer go ahead.',
    "decision_forbidden": "Only people who write trade data can record this decision.",
    "decided": "Export controls for line {line_no} of {ref} ({regime}): {outcome}",
    "outcome_no_licence": "no licence needed",
    "outcome_licence": "licence {number}",
    "outcome_licence_needed": "a licence is needed",
    "outcome_flagged": 'a catch-all answer is "yes"',
    "outcome_override": 'a "yes" catch-all answer let through: {reason}',
    "drawn": "Licence {number} drawn down for shipment {ref}",
    "drawdown_reversed": "Drawdowns of licence {number} for shipment {ref} reversed",
    "unmeasured_title": "Record what shipment {ref} used of licence {number}",
    "unmeasured_detail": (
        "Customs cleared line {line_no}, but what it used of licence {number} couldn't be "
        "measured: {why}. {drawn} Record the rest on the licence by hand so its balance stays "
        "right."
    ),
    "unmeasured_partly": "The part that could be measured was drawn.",
    "unmeasured_nothing": "Nothing was drawn.",
    "unmeasured_no_value": "the line has no value or price",
    "unmeasured_no_rate": "no {source} to {target} exchange rate in the last {days} days",
    "unmeasured_unit": "its unit {unit} can't be converted to the licence's unit {target}",
}
EVENT_LINES.update(
    {
        "sales_order.export_control_decided": "Export-control decision recorded",
        "export_licence.drawn": "Export licence drawn down",
        "export_licence.drawdown_reversed": "Export licence drawdown reversed",
        "export_licence.drawdown_unmeasured": "Export licence use couldn't be measured",
    }
)
# --- end #116


# --- #510 drawdowns by hand (ADR 0455 §5)
EXPORT_LICENCE_DRAWDOWNS: Final[dict[str, str]] = {
    "reverse_forbidden": "Only someone who can decide approvals can give a drawdown back.",
    "drawdown_not_found": "This licence has no such drawdown.",
    "already_reversed": "This drawdown was already given back.",
    "amount_required": "Enter the value or the quantity the shipment used.",
    "value_not_tracked": "This licence has no value cap, so record a quantity instead.",
    "quantity_not_tracked": "This licence has no quantity cap, so record a value instead.",
    "shipment_invalid": "Choose an export shipment of the entity that holds this licence.",
    "line_invalid": "That line isn't on this shipment.",
    "given_back": "Drawdown of licence {number} for {ref} given back: {reason}",
    "recorded_by_hand": "Drawdown of licence {number} for {ref} recorded by hand: {note}",
}
# --- end #510


# --- #301 job work (ADR 0414)
JOB_WORK: Final[dict[str, str]] = {
    "order_not_found": "We couldn't find that job work order.",
    "job_worker_not_found": "We couldn't find that job worker in this workspace.",
    "party_role_mismatch": (
        "{name} isn't a supplier: add the supplier role to send them material for job work."
    ),
    "product_not_found": "We couldn't find that product in this workspace.",
    "sales_order_not_found": "We couldn't find that sales order in this workspace.",
    "currency_invalid": "Choose an ISO 4217 currency for the job work charge.",
    "amount_precision": "The charge has more decimals than {currency} allows.",
    "charge_incomplete": "Give the charge's amount, basis and currency together.",
    "unit_not_convertible": "{unit} can't be converted to the product's unit {product_unit}.",
    "not_editable": "This job work order is {status} and its terms can't be changed any more.",
    "not_issuable": "No more material can be sent on a job work order that is {status}.",
    "not_receivable": "A job work order that is {status} can't take receipts.",
    "not_linkable": "Bills can't be linked to a cancelled job work order.",
    "not_unlinkable": "Bills can't be unlinked from a cancelled job work order.",
    "material_open": (
        "Material is still at the job worker ({open}): receive it back, or record it as scrap or"
        " loss, before completing."
    ),
    "transition_not_allowed": "A job work order that is {status} can't be moved to {to}.",
    "no_issues": "Send material first: this order has nothing issued yet.",
    "open_issues": (
        "Material is still at the job worker ({open}): receive it back before cancelling."
    ),
    "reason_required": "Say why you are cancelling this job work order.",
    "future_date": "The date can't be in the future.",
    "lot_not_found": "We couldn't find that lot.",
    "lot_product_mismatch": "Lot {ref} holds another product.",
    "lot_entity_mismatch": (
        "Lot {ref} belongs to another legal entity: send material from this order's entity."
    ),
    "lot_insufficient": "Lot {ref} has only {available} {unit} free.",
    "issue_not_found": "That issue isn't on this job work order.",
    "issue_balance_exceeded": (
        "Only {open} {unit} of the material sent on {issued_on} is still at the job worker;"
        " this receipt settles {asked} {unit}."
    ),
    "output_product_mismatch": "Output lines receive the order's output product, {product}.",
    "returned_product_mismatch": (
        "Returned material is the product that was sent: the issue sent {product}."
    ),
    "returned_quantity_mismatch": (
        "Returned material of {quantity} {unit} must settle the same quantity of its issues."
    ),
    "location_required": (
        "Choose where the received goods go: the material sent wasn't from a warehouse lot."
    ),
    "bill_not_found": "We couldn't find that bill.",
    "bill_not_service": "Only service bills can be linked to a job work order.",
    "bill_supplier_mismatch": "That bill isn't from this order's job worker.",
    "bill_cancelled": "A cancelled bill can't be linked.",
    "bill_not_linked": "That bill isn't linked to this job work order.",
    "created": "Job work order {ref} created for {worker}",
    "updated": "Job work order {ref} updated",
    "issued": "{quantity} {unit} sent to the job worker on {ref}",
    "received": "Receipt recorded on job work order {ref} ({lines} lines)",
    "status_changed": "Job work order {ref} moved from {status} to {to}",
    "bill_linked": "Bill {bill} linked to job work order {ref}",
    "bill_unlinked": "Bill {bill} unlinked from job work order {ref}",
    "lot_reason": "Received from job work",
    "lot_notes": "From job work order {ref}",
    "issue_reason": "Sent for job work",
    "loss_warn": "Loss {pct}% is above the allowed {allowed}%",
    "loss_warn_units": "Loss is above the allowed {allowed}% for {materials}",
    "return_due_what": "material sent on {issued_on} ({open} {unit} still out)",
    "return_due_when": "is due back in {days} days ({date})",
    "return_due_today": "is due back today ({date})",
    "return_overdue_when": "was due back on {date}",
    "return_due_detail": (
        "Job work order {ref}: {open} {unit} of {product} sent to {worker} is due back by {date}."
        " Receive it, or record what was used."
    ),
}
JOB_WORK_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "issued": "Material sent",
    "in_process": "In process",
    "partly_received": "Partly received",
    "completed": "Completed",
    "cancelled": "Cancelled",
}
JOB_WORK_LINE_KIND_LABELS: Final[dict[str, str]] = {
    "output": "Processed goods",
    "scrap": "Scrap",
    "returned_material": "Returned material",
}
JOB_WORK_GOODS_CLASS_LABELS: Final[dict[str, str]] = {
    "input": "Inputs",
    "capital_goods": "Capital goods",
}
JOB_WORK_EVENTS: Final[dict[str, str]] = {
    "job_work.created": "Job work order created",
    "job_work.updated": "Job work order updated",
    "job_work.material_issued": "Material sent to the job worker",
    "job_work.received": "Goods received from the job worker",
    "job_work.issued": "Material sent",
    "job_work.in_process": "Processing started",
    "job_work.partly_received": "Partly received",
    "job_work.completed": "Job work completed",
    "job_work.cancelled": "Job work order cancelled",
    "job_work.bill_linked": "Bill linked",
    "job_work.bill_unlinked": "Bill unlinked",
    "job_work.return_due": "Material due back from the job worker",
}
SUBJECT_LABELS.update({"job_work_order": "Job work order"})
MOVEMENT_LABELS.update({"issue_job_work": "Sent for job work"})
COST_CATEGORY_LABELS.update({"processing": "Processing (job work)"})
TIMER_KIND_LABELS.update({"job_work.return_due": "material due back from a job worker"})
# --- end #301


# --- #299 sales report (ADR 0394)
REPORT_TITLES.update({"sales": "Sales analysis"})
REPORT_DESCRIPTIONS.update(
    {
        "sales": (
            "Confirmed sales by product, category, buyer country, buyer, salesperson, month or "
            "quarter, with the change against the previous period or the same dates last year."
        )
    }
)
SALES_REPORT: Final[dict[str, str]] = {
    # Rows whose dimension is empty.
    "unassigned": "Unassigned",
    "no_country": "No country",
    "no_category": "No category",
}
SALES_REPORT_COMPARE: Final[dict[str, str]] = {
    "previous_period": "Previous period",
    "previous_year": "Same dates last year",
    "none": "No comparison",
}
PRODUCT_CATEGORY_LABELS: Final[dict[str, str]] = {
    "chemicals": "Chemicals",
    "pharma": "Pharmaceuticals",
    "textiles": "Textiles",
    "agri": "Agricultural products",
    "food": "Food",
    "engineering": "Engineering goods",
    "ceramics": "Ceramics",
    "electronics": "Electronics",
    "other": "Other",
}
# --- end #299


# --- #299 salesperson
SALESPERSON: Final[dict[str, str]] = {
    "not_member": "The salesperson must be an active member of this workspace.",
}
# --- end #299


# --- #496 e-invoice send/share gate (ADR 0453)
PAYMENTS.update(
    {
        "e_invoice_reference_missing": (
            "Record the {label} for invoice {refs} before you send or share it: an invoice in "
            "scope of e-invoicing isn't valid without it."
        ),
        "e_invoice_locked": (
            "An e-invoice reference can be recorded on a draft or open invoice, or once on a "
            "paid or part-paid invoice that has none yet."
        ),
    }
)
SCAN_FINDING_LABELS.update(
    {
        "e_invoice_reference_missing": (
            "The invoice it carries has no e-invoice reference yet: record it before approving"
        ),
    }
)
# --- end #496


# --- #56 read an LC from a PDF or scan
LC_READ: Final[dict[str, str]] = {
    "no_text": (
        "We couldn't find any text in this file. Upload a clearer copy, or paste the SWIFT text."
    ),
    "unreadable": (
        "We couldn't read SWIFT fields from this file. Upload a clearer copy, or paste the SWIFT "
        "text."
    ),
    "unsure_message_type": "message type (the document looks like {found})",
}
AI_RUN_TASK_SUMMARIES["lc_swift_read"] = "Read a letter of credit from a document"
# --- end #56


# --- #98 web push notifications (ADR 0432)
# Lock screens are public: a push says only that something is waiting, never an amount, a party
# or a document number. The app shows the details after unlock. One text per notification kind.
NOTIFICATION_PUSH_TEXT: Final[dict[str, dict[str, str]]] = {
    "task_assigned": {"title": "EximFlow", "body": "A task was assigned to you"},
    "task_reminder": {"title": "EximFlow", "body": "A task is due"},
    "mention": {"title": "EximFlow", "body": "You were mentioned"},
    "approval_waiting": {"title": "EximFlow", "body": "An approval is waiting"},
    "cutoff_near": {"title": "EximFlow", "body": "A cut-off is coming up"},
    "payment_overdue": {"title": "EximFlow", "body": "A payment is overdue"},
    "shipment_alert": {"title": "EximFlow", "body": "A shipment needs attention"},
    "export_ready": {"title": "EximFlow", "body": "Your export is ready"},
    "ai_allowance": {"title": "EximFlow", "body": "An AI allowance is nearly used"},
    "expiry_reminder": {"title": "EximFlow", "body": "Something is about to expire"},
    "integration_failed": {"title": "EximFlow", "body": "An integration stopped working"},
    "access_request": {"title": "EximFlow", "body": "Someone asked for access"},
    "lead_received": {"title": "EximFlow", "body": "A new enquiry arrived"},
}
# The in-app path a tapped push opens (the notifications drawer; the app shows the details).
NOTIFICATION_PUSH_URL: Final = "/notifications"
PUSH_SUBSCRIPTION: Final[dict[str, str]] = {
    "created": "Registered a device for push notifications",
    "taken_over": "Moved a device's push notifications to another member",
    "device_in_use": "This device is already registered to another member",
    "deleted": "Removed a device from push notifications",
    "disabled": "Turned off a device's push notifications after repeated failures",
}
# --- end #98


# --- #332 drives: cloud drives (ADR 0418)
DRIVES: Final[dict[str, str]] = {
    "google_drive": "Google Drive",
    "onedrive": "OneDrive",
    "dropbox": "Dropbox",
    "not_configured": "This drive isn't available yet. Contact support to turn it on.",
    "provider_unsupported": "This drive can't be connected yet.",
    "provider_unavailable": "We couldn't reach the drive. Try again in a minute.",
    "already_connected": "This drive is already connected. Disconnect it first to use another account.",
    "replaced": "Started connecting the drive again",
    "connect_started": "Started connecting {name}",
    "connected": "Connected {name}",
    "disconnected": "Disconnected {name}",
    "not_found": "Drive connection not found.",
    "not_connected": "Finish connecting this drive first.",
    "root_set": "Chose the drive folder for shipments",
    "root_not_set": "Choose the drive folder for shipments in Integrations first.",
    "folder_not_found": "We couldn't open that folder on the drive.",
    "file_unavailable": "We couldn't fetch that file from the drive.",
    "shipment_not_found": "We couldn't find that shipment.",
    "sync_requested": "Asked to save shipment {ref} to the drive",
    "synced": "Saved {count} document(s) to the drive",
    "approval_summary": "Save {count} document(s) of {ref} to {provider}",
    "approval_trigger_person": "Someone asked to save this shipment's final documents to the drive.",
    "approval_trigger_final": "A document of this shipment was finalised and the shipment keeps in sync with the drive.",
    "approval_reasoning": "Copies of final documents leave EximFlow for your {provider}.",
    "approval_if_approved": "Uploads {files} to {folder}. Nothing on the drive is changed or deleted.",
    "upload_document_unavailable": "The document can't be read any more.",
    "upload_not_final": "Only final documents are saved to the drive.",
    "upload_too_large": "The file is larger than the drive accepts from EximFlow (5 MB).",
    "upload_rejected": "The drive refused this file.",
}
ACTION_LABELS.update({"save_to_drive": "Save documents to your drive"})
RECIPIENT_CLASS_LABELS.update({"own_storage": "Your own drive"})
OUTBOX_KIND_LABELS.update({"approval.save_to_drive": "Save documents to your drive"})
EVENT_LINES.update(
    {
        "drive.connected": "Drive connected",
        "drive.disconnected": "Drive disconnected",
        "drive.synced": "Saved {uploaded} document(s) to the drive",
    }
)
# --- end #332


# --- #338 languages (ADR 0419)
# The languages the API speaks, by code (GET /reference/languages).
LANGUAGE_NAMES: Final[dict[str, str]] = {
    "en": "English",
    "ar": "Arabic",
    "es": "Spanish",
    "fr": "French",
}

# Every top-level group above answers in the current language (the member's, else the request's
# Accept-Language, else English); English stays the source and the fallback, key by key. Only the
# definitions are wrapped: no key or English text changes. A group appended below this block is
# wrapped at start-up by `localization.install()`.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
# --- end #338


# --- #331 signing (ADR 0362)
SIGNING: Final[dict[str, str]] = {
    "certificate_invalid": (
        "This certificate file can't be used. Check the file and its password: it must be a "
        "PKCS#12 (.p12 or .pfx) file with a private key that is allowed to sign."
    ),
    "certificate_not_yet_valid": "This certificate is not valid until {date}.",
    "certificate_expired": (
        "This certificate expired on {date}. Upload a current one to sign documents."
    ),
    "certificate_empty": "Choose a certificate file to upload.",
    "signatory_not_found": "There is no such signatory in the company settings.",
    "no_certificate": (
        "This signatory has no signing certificate. Upload one in the company settings."
    ),
    "not_signatory": "Only {name} or an owner can sign with this signatory's certificate.",
    "sign_requires_final": "Only a finalised PDF can be signed.",
    "certificate_unavailable": (
        "The signing certificate could not be opened. Upload it again to sign documents."
    ),
    "pdf_unreadable": "This document's file could not be read as a PDF.",
    "signing_failed": "This PDF could not be signed.",
    "uploaded": "Uploaded a signing certificate for {name}",
    "removed": "Removed the signing certificate of {name}",
    "signed": "Signed by {name}",
    "signed_reason": "Signed by {name} when it was finalised",
}
# --- end #331


# --- #28 create workspace (ADR 0457)
WORKSPACE_CREATION: Final[dict[str, str]] = {
    "country_invalid": "{code} is not an ISO 3166-1 alpha-2 country code.",
    "currency_invalid": "{code} is not an ISO 4217 currency code.",
    "trade_roles_duplicate": "Choose each trade role once.",
    "name_invalid": "Enter the company name without web addresses or HTML.",
    "idempotency_key_required": (
        "Send an Idempotency-Key header so the workspace is created only once."
    ),
    "idempotency_key_reused": (
        "This Idempotency-Key was already used for a different workspace. Use a new key."
    ),
    "workspace_creation_in_progress": (
        "This workspace is still being created. Try again in a minute."
    ),
    "region_unavailable": (
        "Workspaces can't be created in the {requested} data region here yet. "
        "Choose {available} or leave it empty."
    ),
    "workspace_limit": (
        "You've created {limit} workspaces in the last 24 hours. Try again tomorrow."
    ),
    "auth_provider_unavailable": (
        "The sign-in service isn't responding, so the workspace wasn't created. "
        "Try again in a moment."
    ),
    "auth_provider_refused": (
        "The sign-in service couldn't create this workspace. Check the name and try again."
    ),
    "api_key_refused": "Sign in as a person to create a workspace.",
}
EVENT_LINES.update({"workspace.created": "Workspace created"})
# --- end #28


# --- #30 autonomy demotion (ADR 0459)
ROUTE_REASON_LABELS.update(
    {
        "policy_daily_cap": (
            "It reached today's limit for running on its own, so a person checks it."
        ),
        "workspace_daily_cap": (
            "Your workspace reached today's limit for actions run on their own, so a person "
            "checks it."
        ),
        "anomaly_hold": (
            "Far more ran on its own today than usual, so a person checks this one first."
        ),
    }
)
NOTIFICATION_KIND_LABELS["automation_demoted"] = "Automations set back to always ask"
NOTIFICATION_TEXT["automation_demoted"] = {
    "title": "{automation} now always asks first",
    "body": "{action} · {why}",
}
NOTIFICATION_KIND_LABELS["autonomy_digest"] = "Summary of what ran on its own"
NOTIFICATION_TEXT["autonomy_digest"] = {
    "title": "What ran on its own: {count}",
    "body": "{period}",
}
NOTIFICATION_PUSH_TEXT["automation_demoted"] = {
    "title": "EximFlow",
    "body": "An automation now always asks first",
}
NOTIFICATION_PUSH_TEXT["autonomy_digest"] = {
    "title": "EximFlow",
    "body": "Your summary of what ran on its own",
}
ACTIVITY["approval_reported_wrong"] = "Reported wrong: {summary}"
ACTIVITY["automation_demoted"] = '{automation}: "{action}" now always asks first ({why})'
APPROVAL_ERRORS["not_automatic"] = (
    "Only something that ran on its own can be reported here. Reject or edit it instead."
)
APPROVAL_ERRORS["already_reported"] = "This was already reported as wrong."
# Why a policy was lowered (`DemotionReason`), in the activity line and the notification.
DEMOTION_REASON_LABELS: Final[dict[str, str]] = {
    "critical_error": "reported wrong",
    "scan_blocked": "the safety check stopped a message",
    "gate_reset": "reset when autonomy checks started",
}
# --- end #30


# --- #64 AG2 wave base (ADR 0456): the four desks, Draft with AI, questions answered as reports
AUTOMATION_NAMES.update(
    {
        "documentation_desk": "Documentation desk",
        "logistics_desk": "Logistics desk",
        "collections_desk": "Collections desk",
        "sales_desk": "Sales desk",
    }
)
AI_FEATURE_NAMES.update(
    {
        "documentation_desk": "Documentation desk",
        "logistics_desk": "Logistics desk",
        "collections_desk": "Collections desk",
        "sales_desk": "Sales desk",
        "form_drafts": "Draft with AI",
        "report_questions": "Questions answered as reports",
    }
)
AI_FEATURE_DESCRIPTIONS.update(
    {
        "documentation_desk": (
            "Keeps each shipment's documents moving: chases drafts, runs checks and prepares "
            "corrections for you to approve."
        ),
        "logistics_desk": (
            "Keeps bookings and shipments on track: compares freight quotes, sends shipping "
            "instructions and keeps the buyer informed, with your approval."
        ),
        "collections_desk": (
            "Keeps payments coming in: prepares payment reminders and correction requests for "
            "you to approve."
        ),
        "sales_desk": (
            "Keeps enquiries and quotations moving: prepares follow-ups and sends quotations "
            "with your approval."
        ),
        "form_drafts": "Fills in a form from a document, a message or a short description.",
        "report_questions": "Answers a question by opening the right report with its filters set.",
    }
)
_AG2_DESK_MANUAL = "Work from the Next steps list on the record and take each action yourself."
AI_FEATURE_MANUAL.update(
    {
        "documentation_desk": _AG2_DESK_MANUAL,
        "logistics_desk": _AG2_DESK_MANUAL,
        "collections_desk": _AG2_DESK_MANUAL,
        "sales_desk": _AG2_DESK_MANUAL,
        "form_drafts": "Fill in the form by hand.",
        "report_questions": "Open the report and set its filters yourself.",
    }
)
# --- end #64


# --- #34 AI settings
AI_SETTINGS_UPDATED: Final = "AI limits changed"
# --- end #34


# --- #589 autonomy digest
ACTIVITY["autonomy_digest_ready"] = "Summary of what ran on its own: {count}"
AUTONOMY_DIGEST: Final[dict[str, str]] = {
    "line": "Done for you: {count} actions since the last digest",
    "line_one": "Done for you: 1 action since the last digest",
}
TIMER_KIND_LABELS.update({"autonomy.digest": "the summary of what ran on its own"})
# --- end #589


# --- #588 AG2 task summaries
AI_RUN_TASK_SUMMARIES["desk_plan_documentation"] = (
    "Chose what the documentation desk should do next"
)
AI_RUN_TASK_SUMMARIES["desk_plan_logistics"] = "Chose what the logistics desk should do next"
AI_RUN_TASK_SUMMARIES["desk_plan_collections"] = "Chose what the collections desk should do next"
AI_RUN_TASK_SUMMARIES["desk_plan_sales"] = "Chose what the sales desk should do next"
AI_RUN_TASK_SUMMARIES["form_draft_text"] = "Drafted a form from a message"
AI_RUN_TASK_SUMMARIES["form_draft_vision"] = "Drafted a form from a document"
AI_RUN_TASK_SUMMARIES["hs_suggest"] = "Suggested tariff codes"
AI_RUN_TASK_SUMMARIES["report_query_plan"] = "Matched a question to a report"
# --- end #588


# --- #94 Draft with AI
AI_DRAFTS: Final[dict[str, str]] = {
    "kind_quotation": "Quotation",
    "kind_party": "Customer or supplier",
    "kind_contact": "Contact",
    "source_required": "Pick an email, a document or paste the text to draft from.",
    "subject_unsupported": "Draft with AI isn't available for this kind of record.",
    "message_not_found": "Message not found.",
    "document_not_ready": "The document is still being prepared. Try again in a moment.",
    "document_no_text": "No readable text was found in this document. Fill in the form by hand.",
    "draft_failed": "The form could not be drafted from this source. Fill it in by hand.",
    "draft_deferred": "Drafting is busy right now. Try again in a few minutes.",
    "not_found": "Draft not found.",
    "already_decided": "This draft's outcome has already been recorded.",
    "outcome_invalid": (
        "List each field once, in kept or changed, and no more fields than were drafted."
    ),
    "source_message": "{channel} from {sender}, {date}",
    "channel_email": "Email",
    "channel_whatsapp": "WhatsApp",
    "unknown_sender": "unknown sender",
    "source_document": "{filename}, page {page}",
    "source_text": "Pasted text",
    "source_enquiry": "Enquiry {ref}",
    "source_enquiry_notes": "Enquiry {ref} notes",
    "source_price_list": "Price list {ref} · {name}",
    "price_source_price_list": "Price list",
}
AI_DRAFT_FIELDS: Final[dict[str, str]] = {
    "customer_id": "Customer",
    "requirement_id": "Enquiry",
    "currency": "Currency",
    "incoterm": "Incoterm",
    "incoterm_place": "Incoterm place",
    "valid_until": "Valid until",
    "payment_terms": "Payment terms",
    "product_id": "Product",
    "description": "Description",
    "quantity": "Quantity",
    "unit": "Unit",
    "packing": "Packing",
    "unit_price": "Unit price",
    "price_source": "Price source",
    "price_source_ref": "Price source",
    "legal_name": "Legal name",
    "display_name": "Display name",
    "country": "Country",
    "website": "Website",
    "tax_id_type": "Tax id type",
    "tax_id_value": "Tax id",
    "email_domain": "Email domain",
    "name": "Name",
    "title": "Title",
    "email": "Email",
    "phone": "Phone",
    "whatsapp": "WhatsApp",
}
AI_DRAFT_MISSING: Final[dict[str, str]] = {
    "not_stated": "Not in the source",
    "evidence_not_found": "Quote not found in the source",
    "invalid_value": "Not a valid value",
    "no_catalogue_match": "No matching product in the catalogue",
    "no_list_price": "No price list price",
    "tax_id_invalid": "Tax id is not valid for the country",
}
# --- end #94


# --- #604 Draft with AI part 1b
AI_DRAFTS["kind_message"] = "Message"
AI_DRAFTS["source_document_image"] = "{filename}, page {page} (image)"
AI_DRAFTS["source_document_image_unpaged"] = "{filename} (image)"
AI_DRAFT_FIELDS["subject"] = "Subject"
AI_DRAFT_FIELDS["body"] = "Message text"
AI_DRAFT_MISSING["unsupported_fact"] = "Mentions a figure or link that isn't in the source"
# --- end #604


# --- #96 Draft with AI: sales_order and purchase_order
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
# --- end #96


# --- #99 report questions
REPORT_QUESTIONS: Final[dict[str, str]] = {
    "failed": "We couldn't match your question to a report. Open the report and set its filters yourself.",
    "no_report": "No report is open to your role here. Open the report and set its filters yourself.",
}
# --- end #99


# --- #108 AG3 wave base (ADR 0463): voice notes, translation, phone-approval risk flags
AI_FEATURE_NAMES.update({"voice_notes": "Voice notes", "translation": "Translation"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "voice_notes": (
            "Turns voice notes into text and suggests tasks, notes and replies for you to confirm."
        ),
        "translation": (
            "Drafts messages in the recipient's language, with an English back-translation for "
            "you to check."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {
        "voice_notes": "Type the note yourself.",
        "translation": (
            "Use a message template written in their language, or write the message yourself."
        ),
    }
)
SCAN_FINDING_LABELS.update(
    {
        "voice_origin": "Drafted from a voice note: check what was understood",
        "translated": "Translated automatically: check the English back-translation",
    }
)
# --- end #108


# --- #67 desks overview and next steps
DESK_OVERVIEW: Final[dict[str, str]] = {
    "not_available": "Not available yet.",
    "record_not_found": "We couldn't find that record.",
    "desk_not_found": "There's no desk by that name.",
}


# --- #600 Purser run_report
PURSER_TOOL_LABELS["run_report"] = "a report"
PURSER.update(
    {
        "report_not_offered": "That report isn't available to you in this workspace.",
        "report_refused": (
            "Not run: some filters, the grouping or the sort don't fit this report. Its own "
            "filters, groupings and sortable columns are listed here."
        ),
    }
)
# --- end #600


# --- #613 Purser entity scope
PURSER_NOT_AVAILABLE.update(
    {
        "approvals_all_entities": (
            "Pending approvals are counted across every legal entity, so this figure isn't "
            "available to members limited to some entities."
        ),
    }
)
# --- end #613


# --- #617 API-key entity scope
PLATFORM_ACCESS.update(
    {
        "entity_wider_than_you": (
            "You can't make or change a key for a member who works in legal entities you don't."
        ),
    }
)
# --- end #617

# --- #350 import lc presentations (ADR 0397 §9)
LC_PRESENTATIONS_RECEIVED: Final[dict[str, str]] = {
    "not_found": "We couldn't find that presentation.",
    "lc_not_applicant_or_not_open": (
        "Presentations can only be recorded on an import LC the bank has issued and that is still "
        "open."
    ),
    "presentation_currency_mismatch": (
        "The presentation must be in the LC's currency ({currency})."
    ),
    "presentation_reference_taken": (
        "This LC already has a presentation with the bank reference {reference}."
    ),
    "presentation_locked": (
        "This presentation can't be edited any more: it is {status}. Only a newly received "
        "presentation can be changed."
    ),
    "presentation_not_decidable": (
        "This presentation is {status}, so it can't be accepted or refused now. If it is waiting "
        "for approval, reject that approval first."
    ),
    "reason_required": "Give a reason.",
    "presentation_not_payable": (
        "This presentation is {status}. Only accepted documents can be made payable."
    ),
    "due_date_required": "Give the date the payment is due.",
    "supplier_required": (
        "This LC has no supplier recorded, so there is no one to pay. Set the LC's beneficiary "
        "first."
    ),
    "presentation_not_cancellable": (
        "This presentation is {status}. Only a received or refused presentation can be cancelled."
    ),
    "presentation_changed": (
        "This presentation changed after it was sent for approval. Ask for the decision again."
    ),
    # Audit lines.
    "created": "Presentation {reference} received under LC {lc}",
    "updated": "Presentation {reference} changed",
    "accepted": "Documents of presentation {reference} accepted",
    "accept_proposed": "Waiving the discrepancies of presentation {reference} sent for approval",
    "approval_rejected": "Waiver of presentation {reference} not approved; back to received",
    "refused": "Documents of presentation {reference} refused: {reason}",
    "payable": "Presentation {reference} payable on {due_date} ({payment})",
    "paid": "Presentation {reference} paid ({payment})",
    "reverted": "Payment {payment} cancelled; presentation {reference} back to accepted",
    "cancelled": "Presentation {reference} cancelled: {reason}",
    # The approval.
    "approval_summary": "Accept discrepant documents {reference} under LC {lc}",
    "approval_reasoning": (
        "The bank reports {count} discrepancy(ies) in the supplier's documents for {currency} "
        "{amount}. Waiving them commits the company to pay under the LC."
    ),
    "approval_if_approved": "The documents are accepted and the amount counts as drawn on the LC.",
    # The deadline reminder.
    "decision_task": "Decide on presentation {reference} under LC {lc} (bank's deadline {date})",
    "decision_detail": (
        "Our bank asked whether we accept the supplier's documents. Accept or refuse before the "
        "bank's deadline."
    ),
    # The payment out the payable drafts.
    "payment_notes": "LC {lc} presentation {reference}",
    "payment_mismatch": (
        "Payment {payment} was recorded but doesn't match presentation {reference} (amount, "
        "currency or supplier changed): the presentation stays payable. Check the payment."
    ),
    "stale_rejection": (
        "An approval for presentation {reference} was rejected after the presentation moved on; "
        "nothing changed."
    ),
}
LC_PRESENTATION_STATUS_LABELS: Final[dict[str, str]] = {
    "received": "Received",
    "under_review": "Waiting for approval",
    "accepted": "Accepted",
    "refused": "Refused",
    "payable": "Payable",
    "paid": "Paid",
    "cancelled": "Cancelled",
}
ACTION_LABELS.update(
    {"accept_lc_discrepancies": "Accept discrepant LC documents (commits payment)"}
)
EVENT_LINES.update(
    {
        "lc_presentation_received.created": "LC presentation received",
        "lc_presentation_received.updated": "LC presentation changed",
        "lc_presentation_received.decided": "LC presentation decided",
        "lc_presentation_received.payable": "LC presentation made payable",
        "lc_presentation_received.paid": "LC presentation paid",
        "lc_presentation_received.reverted": "LC presentation payment cancelled",
        "lc_presentation_received.cancelled": "LC presentation cancelled",
        "lc_presentation_received.decision_due": "LC presentation decision due",
        "lc_presentation_received.payment_mismatch": "LC presentation payment doesn't match",
    }
)
SUBJECT_LABELS.update({"lc_presentation_received": "LC presentation"})
TIMER_KIND_LABELS.update(
    {"lc_presentation_received.decision_due": "a reminder before the bank's waiver deadline"}
)
# --- end #350
# --- #138 AG4 wave base (ADR 0268): connected AI systems, booking requests, endpoint checks
AUTOMATION_NAMES.update({"external_agents": "Connected AI systems"})
AI_FEATURE_NAMES.update({"external_agents": "Connected AI systems"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "external_agents": (
            "Lets your own AI tools and your trading partners' AI systems read and draft work in "
            "EximFlow. Everything they draft waits in Approvals."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {"external_agents": "Use the web app, or email or WhatsApp the same party."}
)
ACTION_LABELS.update(
    {
        "submit_booking_request": "Send a booking request to the carrier",
        "verify_agent_endpoint": "Confirm a party's AI system address",
    }
)
SCAN_FINDING_LABELS.update(
    {
        "external_client_draft": "Drafted by an AI tool connected to your account: check it",
        "agent_channel": "Exchanged with a party's AI system: check it",
    }
)
# --- end #138
# --- #339 government files (ADR 0396)
GOV_FILES: Final[dict[str, str]] = {
    "gov_file_kind_unknown": "There's no government file of that kind for this workspace.",
    "gov_file_wrong_direction": (
        "This kind of file goes the other way: generate upload files, import response files."
    ),
    "gov_file_kind_not_in_pack": (
        "Some records belong to a legal entity whose country doesn't use this file."
    ),
    "gov_file_inputs_incomplete": "Some records are missing data this file needs.",
    "gov_file_kind_not_supported": "EximFlow can't record what this response file holds yet.",
    "gov_file_unreadable": "We couldn't read this file: {detail}",
    "gov_file_too_large": "The file is larger than {limit_mb} MB.",
    "record_not_found": "We couldn't find one of these records.",
    "cancelled_invoice": "Cancelled invoices can't be filed.",
    "cancelled_shipment": "Cancelled shipments can't be filed.",
    "row_not_found": "No invoice with this number.",
    "row_conflict": ("This invoice already has a different reference. Change it on the invoice."),
    "row_locked": "This invoice can't take a reference any more. Change it on the invoice.",
    "row_already_recorded": "This reference is already on the invoice.",
    "row_no_identifier": "The row doesn't give an invoice number.",
    "row_no_reference": "The row doesn't give a reference.",
    "row_invalid": "The reference in this row isn't valid.",
    "reason_empty": "the file is empty",
    "reason_too_many_rows": "it has more than {limit} rows",
    "reason_unreadable": "it isn't in this file's format",
    "reason_too_large": "it is larger than {limit_mb} MB",
    "reason_too_many_columns": "it has more than {limit} columns",
    "reason_unsupported_type": "upload a CSV or XLSX file",
    "row_other_kind": "This invoice's country reads this file differently.",
    "lines_not_reconciled": "The lines don't match the invoice.",
    "lines_shared": (
        "The shipment or order has other invoices, so its lines aren't this invoice's lines."
    ),
    "lines_currency": "The lines are in {lines} but the invoice is in {invoice}.",
    "lines_total": "The lines add up to {lines} but the invoice total is {invoice}.",
    "lines_no_value": "Some lines have no value, so they can't be checked against the total.",
    "generated": "{name} drafted for {count} records",
    "imported": "{name} imported: {applied} applied, {problems} with problems",
    # --- #340 checking the portal's document against the invoice
    "row_not_invoice": "The portal registered this number as another kind of document.",
    "row_other_seller": "The portal registered this document for a seller tax id this invoice's "
    "company doesn't hold.",
    "row_other_date": "The portal registered this number with a different date from the invoice.",
}
GOV_FILE_EVENTS: Final[dict[str, str]] = {
    "gov_file.generated": "Government file drafted",
    "gov_file.imported": "Government response file imported",
}
# --- end #339

# --- #168 platform operators (ADR 0269): the `/ops/v1` refusals
OPS: Final[dict[str, str]] = {
    "operator_only": "This area is for EximFlow staff only.",
    "step_up_required": "Confirm it's you with your second factor to continue.",
    # Operator management (the command line in #168).
    "no_such_user": "No such user: they must sign in once (Clerk creates the user)",
    "already_operator": "This person is already a platform operator.",
    "not_an_operator": "This person isn't a platform operator.",
    "staff_org_not_a_workspace": "EximFlow staff sign-ins can't open a workspace.",
}
# --- end #168


# --- #653 enquiry owner
NOTIFICATION_KIND_LABELS["enquiry_assigned"] = "Enquiries assigned to you"
NOTIFICATION_TEXT["enquiry_assigned"] = {"title": "{actor} gave you enquiry {record}", "body": ""}
NOTIFICATION_PUSH_TEXT["enquiry_assigned"] = {
    "title": "EximFlow",
    "body": "An enquiry was assigned to you",
}
ORDERS["owner_not_member"] = "The owner must be an active member of this workspace."
ORDERS["owner_filter_invalid"] = "The owner filter must be me, none or a member's id."
# --- end #653
# --- #655 Purser per role
PURSER["not_enabled_for_role"] = (
    "Purser isn't switched on for your role. An admin can switch it on in Settings > AI."
)
AI_SETTINGS_CUSTOM_ROLE_NOT_FOUND: Final = "One or more custom roles don't exist or are archived."
# --- end #655


# --- #706 AI credits (ADR 0702): notices (kind `ai_allowance`), refusals and audit summaries
AI_CREDITS: Final[dict[str, str]] = {
    "name": "AI credits",
    "unit": "credits left",
    "state_low": "running low",
    "state_exhausted": "used up",
    "state_topped_up": "credits added",
    "low": "AI credits are running low: {balance} left of {credited} this month.",
    "exhausted": (
        "AI credits are used up. AI features are paused until more credits are added; you can "
        "keep working by hand."
    ),
    "topped_up": "{amount} AI credits were added. Balance: {balance}.",
    "amount_invalid": (
        "Enter an amount of credits with at most 4 decimal places: more than 0 and at most "
        "1,000,000 for a grant or top-up, not 0 for an adjustment."
    ),
    "would_go_negative": "This would take the AI credit balance below 0 (it is {balance}).",
    "audit_grant": "AI credits: {amount} granted",
    "audit_top_up": "AI credits: {amount} added",
    "audit_adjustment": "AI credits: balance adjusted by {amount}",
    "audit_expiry": "AI credits: {amount} unused credits expired",
}
# --- end #706

# --- #711 ops credits (ADR 0702): operator refusals and the resolved-request notice
OPS_CREDITS: Final[dict[str, str]] = {
    "workspace_not_found": "No such workspace.",
    "request_not_found": "No such credit request in this workspace.",
    "request_closed": "This credit request has already been answered.",
    "idempotency_key_required": (
        "Send an Idempotency-Key header (at most 150 characters) so the change is made only once."
    ),
    "request_granted": "{amount} AI credits were added. Balance: {balance}.",
    "request_declined": "Your request {reference} for more AI credits was not approved.",
    "state_granted": "request approved",
    "state_declined": "request declined",
    "default_top_up_reason": "Top-up request {reference}",
}
# --- end #711


# --- #663 onboarding import (ADR 0724): the AI switch and why a file needs a person
AI_FEATURE_NAMES.update({"onboarding_import": "Read old documents into your setup"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "onboarding_import": (
            "Reads invoices, packing lists and other old documents you upload and proposes "
            "buyers, suppliers, products and settings for you to accept."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {
        "onboarding_import": (
            "Import spreadsheets in Settings › Import, or add records by hand."  # noqa: RUF001
        ),
    }
)
ONBOARDING_IMPORT: Final[dict[str, str]] = {
    "not_found": "This import doesn't exist.",
    "file_reason.ai_off": (
        "Reading documents with AI is off. Import a spreadsheet or add these records by hand."
    ),
    "file_reason.budget_reached": (
        "This import reached its AI budget, so this file wasn't read. Add its records by hand."
    ),
    "file_reason.no_text": "We couldn't find any text in this file. Add its records by hand.",
    "file_reason.render_failed": "We couldn't open the pages of this file. Try another copy.",
    "file_reason.too_large": "This file is too large to read. Split it or upload a smaller copy.",
    "file_reason.too_many_pages": (
        "This file has too many pages to read. Upload the pages you need as a separate file."
    ),
    "file_reason.unsupported_type": (
        "We can't read this type of file. Upload a PDF, an image, a spreadsheet or a Tally export."
    ),
    "file_reason.virus_found": "This file looks unsafe, so it wasn't opened.",
    "file_reason.empty": "This file is empty.",
    "file_reason.spreadsheet_kind_unclear": (
        "We couldn't tell what this spreadsheet lists. Open it in Import and choose what it holds."
    ),
    "file_reason.spreadsheet_unreadable": (
        "We couldn't read this spreadsheet. Save it as .xlsx or .csv and upload it again."
    ),
    "file_reason.tally_unreadable": (
        "We couldn't read this Tally export. Export the masters as XML and upload them again."
    ),
    "file_reason.read_failed": "Something went wrong while reading this file. Try again later.",
    "file_reason.not_supported_yet": (
        "We can't read this kind of file yet. Add its records by hand or import a spreadsheet."
    ),
}
# --- end #663
# --- #651 alerts feed
ALERT_KIND_LABELS: Final[dict[str, str]] = {
    "proceeds_deadline_passed": "Proceeds deadline passed",
    "proceeds_deadline_near": "Proceeds deadline near",
    "lot_expiring_unallocated": "Lot expiring with stock free",
    "registration_expiring": "Registration expiring",
    "ebrc_missing": "e-BRC missing",
    "lc_shipment_date_near": "LC shipment date near",
    "lc_presentation_closing": "LC presentation window closing",
    "lc_amendment_pending": "LC amendment pending",
    "forward_cover_maturing": "Forward cover maturing",
    "incentive_not_credited": "Incentive not credited",
    "quotation_below_margin_floor": "Quotation below margin floor",
    "documents_incomplete": "Documents incomplete",
    "scrip_expiring": "Scrip expiring",
    "incentive_unclaimed": "Incentive not claimed",
}
# Per kind a source produces; later tickets add theirs. Params are filled by the source.
ALERT_FEED: Final[dict[str, dict[str, str]]] = {
    "proceeds_deadline_passed": {
        "title": "Proceeds of {ref} were due by {date}",
        "message": "{customer} · {amount} not yet realised",
    },
    "proceeds_deadline_near": {
        "title": "Proceeds of {ref} are due by {date}",
        "message": "{customer} · {amount} not yet realised",
    },
    "lot_expiring_unallocated": {
        "title": "Lot {ref} ({product}) {verb} on {date}",
        "message": "{quantity} {unit} not allocated",
    },
    "registration_expiring": {
        "title": "{name} {number} {verb} on {date}",
        "message": "Renew it and file the new certificate.",
    },
}
ALERT_FEED_ERRORS: Final[dict[str, str]] = {
    "not_found": "That alert is no longer there.",
    "snooze_range": "Snooze for at least an hour and at most {days} days.",
    "assignee_not_member": "The assignee must be an active member of this workspace.",
    "forbidden": "You don't have permission to change this alert.",
    "snooze_one_of": "Give either `until` or `days`.",
}
ALERT_FEED_AUDIT: Final[dict[str, str]] = {
    "snoozed": "Snoozed alert {key}",
    "unsnoozed": "Brought back alert {key}",
    "assigned": "Assigned alert {key}",
}
ALERT_ACTION_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "snooze": "Snooze",
    "assign": "Assign",
}
NOTIFICATION_KIND_LABELS["alert_assigned"] = "Alerts assigned to you"
NOTIFICATION_TEXT["alert_assigned"] = {"title": "{actor} assigned you an alert", "body": "{title}"}
NOTIFICATION_PUSH_TEXT["alert_assigned"] = {
    "title": "EximFlow",
    "body": "An alert was assigned to you",
}
# --- end #651


# --- #669 alert feed text: quotations approved below the margin floor, documents not ready
ALERT_FEED["quotation_below_margin_floor"] = {
    "title": "Quotation {ref} was approved below the margin floor",
    "message": "{customer} · {approver} approved {approved_pct}% (quoted margin {margin_pct}%)",
}
ALERT_FEED["documents_incomplete"] = {
    "title": "{ref} {verb} {date} with {count} {noun} not ready",
    "message": "{names}",
}
PURSER_TOOL_LABELS["list_alerts"] = "what needs attention"
# --- end #669


# --- #714 platform holds (ADR 0704): what members of a held workspace see, and the 403 detail
WORKSPACE_HOLD: Final[dict[str, dict[str, str]]] = {
    "pending_approval": {
        "title": "We're reviewing your sign-up",
        "message": (
            "Thanks for signing up. We'll email you as soon as your workspace is ready, usually "
            "within one working day."
        ),
        "refused": "Your workspace is waiting for approval.",
        "held": "Sign-up placed under review by EximFlow",
        "released": "Sign-up review finished by EximFlow",
    },
    "suspended": {
        "title": "This workspace is paused",
        "message": "Your data is safe. Contact us to find out more and to get it working again.",
        "refused": "This workspace is paused by EximFlow.",
        "held": "Workspace paused by EximFlow",
        "released": "Workspace resumed by EximFlow",
    },
    "declined": {
        "title": "We couldn't approve this sign-up",
        "message": "Contact us if you think this is a mistake. Your workspace will be closed.",
        "refused": "This sign-up was not approved.",
        "held": "Sign-up not approved by EximFlow",
        "released": "Sign-up decision withdrawn by EximFlow",
    },
}
WORKSPACE_HOLD_NONE: Final[dict[str, str]] = {
    "title": "Your workspace is ready",
    "message": "Everything is working as usual.",
}
# Who the tenant's audit says put the hold on or lifted it: never the operator's identity.
WORKSPACE_HOLD_ACTOR: Final = "EximFlow"
WORKSPACE_HOLD_ERRORS: Final[dict[str, str]] = {
    "not_found": "Workspace not found.",
    "already_held": "This workspace is already on hold.",
    "not_held": "This workspace doesn't have that hold.",
}
EVENT_LINES.update(
    {
        "workspace.held": "Workspace put on hold by EximFlow",
        "workspace.released": "Workspace hold lifted by EximFlow",
    }
)
# --- end #714


# --- #80 documentation desk (ADR 0456 "Documentation desk (#80)")
# One line of the plan per rule code (Next steps on the shipment; the manual twin).
DESK_DOCUMENTATION_ITEMS: Final[dict[str, str]] = {
    "required_doc_missing": "{document}: not on file yet",
    "required_doc_overdue": "{document}: overdue",
    "bl_draft_awaited": "{document} draft not received yet",
    "bl_draft_to_check": "{document} draft v{version}: check it",
    "bl_correction_pending": "{document} draft v{version}: {finding}",
    "bl_final_awaited": "{document} draft approved: waiting for the issued copy",
    "consistency_finding_open": "Document check: {finding}",
    "lc_presentation_window": "Present the documents under LC {lc}",
    "coo_or_certificate_missing": "{document}: certificate not on file yet",
    "requirements_stale": "Required documents not worked out yet",
    "collections_handoff": "Invoice {invoice}: payment follow-up starts (BL issued)",
}
# What each candidate does ("does" for the selector, the next action on Next steps), the tasks
# it asks a person to do, and the messages it proposes (our own templates; values from records).
DESK_DOCUMENTATION: Final[dict[str, str]] = {
    "finding": "{field} differs from the {source}",
    "finding_plain": "{field} needs checking",
    "transport_document": "Bill of lading",
    "no_lc_number": "(no number)",
    "no_invoice_number": "(draft)",
    # Candidate labels.
    "ask_upload": "Ask a person to upload or generate the {document}",
    "ask_chase": "Ask a person to chase {party} for the {document}",
    "remind_party": "Send a reminder to {party} for the {document}",
    "wait_draft": "Wait for the {document} draft from {party}",
    "wait_final": "Wait for the issued {document} from {party}",
    "ask_check_draft": "Ask a person to check {document} draft v{version}",
    "request_amendment": "Send correction request to {party}",
    "ask_amendment": "Ask a person to request a corrected {document} draft",
    "ask_finding": "Ask a person to review the document check finding",
    "ask_present": "Ask a person to present the documents under LC {lc}",
    "send_bank_set": "Send the bank set to {bank}",
    "refresh_requirements": "Work out the required documents again",
    "handoff": "Hand invoice {invoice} to the Collections desk",
    # Task titles and details (a person's to-do on the shipment).
    "task_upload": "Upload or generate the {document} for {ref}",
    "task_chase": "Chase {party} for the {document} for {ref}",
    "task_check_draft": "Check {document} draft v{version} for {ref}",
    "task_amendment": "Ask {party} for a corrected {document} draft for {ref}",
    "task_finding": "Review the document check finding on {ref}: {finding}",
    "task_present": "Present the documents for {ref} under LC {lc} by {date}",
    "task_present_detail": "The bank must receive the documents by {date} (presentation period "
    "from the shipment date, capped by the LC's expiry).",
    "no_contact": "no contact with an email address",
    # Messages.
    "reminder_subject": "{ref}: {document}",
    "reminder_body": (
        "Hello,\n\nFor our shipment {ref} we are still waiting for the {document}{due}. "
        "Please send it as soon as you can.\n\nThank you."
    ),
    "reminder_due": " (needed by {date})",
    "amendment_subject": "{ref}: please correct the {document} draft",
    "amendment_body": (
        "Hello,\n\nWe checked {document} draft v{version} for our shipment {ref} against our "
        "records and it needs these corrections:\n{lines}\n\nPlease send a corrected draft."
        "\n\nThank you."
    ),
    "amendment_line": "- {field}: shows {found}, should be {expected} as per our {source}",
    "amendment_line_expected": "- {field}: should be {expected} as per our {source}",
    "amendment_line_plain": "- {field}: please check it against our {source}",
    "bank_set_subject": "{ref}: documents under LC {lc}",
    "bank_set_body": (
        "Hello,\n\nPlease find attached the documents for our shipment {ref} under letter of "
        "credit {lc}, for presentation by {date}.\n\nThank you."
    ),
    # Reasoning shown on the approval.
    "reminder_trigger": "The {document} for {ref} is overdue.",
    "reminder_reasoning": "{party} provides it and it hasn't reached the shipment yet.",
    "reminder_if_approved": "A reminder goes to {party}'s contact from master data.",
    "draft_trigger": "The {document} draft for {ref} hasn't arrived; the documents cut-off is "
    "close.",
    "draft_reasoning": "The draft must be checked before the cut-off.",
    "final_trigger": "The issued {document} for {ref} hasn't arrived.",
    "final_reasoning": "The draft was approved and the issued copy is due.",
    "amendment_trigger": "The document check found {count} open finding(s) on {document} draft "
    "v{version} for {ref}.",
    "amendment_reasoning": "The draft differs from our records; the forwarder corrects drafts.",
    "amendment_if_approved": "The correction request goes to {party}'s contact from master data.",
    "bank_set_trigger": "The {document} for {ref} is issued and the documents the LC asks for "
    "are final.",
    "bank_set_reasoning": "Documents under LC {lc} must reach the bank by {date}.",
    "bank_set_if_approved": "The documents go to {bank}'s contact from master data.",
}
# --- end #80


# --- #81 logistics desk (ADR 0456 "Desks: items, candidates and handoffs")
# Open item titles; `{at}` is a time in the port's own zone ("Fri 12 Dec 14:00 (Nhava Sheva)").
DESK_LOGISTICS_ITEMS: Final[dict[str, str]] = {
    "no_booking_near_etd": "No booking yet; ETD {at}",
    "booking_window": "No booking yet; book from {at} (10 days before ETD)",
    "booking_unconfirmed": "Booking not confirmed by the carrier yet",
    "booking_confirmation_to_apply": "Booking confirmation differs from the shipment",
    "si_cutoff": "SI cut-off {at}; SI not sent",
    "vgm_cutoff": "VGM cut-off {at}; VGM not declared",
    "docs_cutoff": "Documents cut-off {at}; {count} required documents open",
    "gate_in_cutoff": "Gate-in cut-off {at}; container not gated in",
    "cargo_ready_unknown": "Cargo-ready date not known",
    "cargo_ready_late": "Cargo ready {ready}, after the cut-off {at}",
    "tracking_alert_open": "Tracking alert open",
    "exception_open": "Shipment exception open: {kind}",
    "container_rolled": "Booking rolled to another sailing; new ETD {at}",
}
DESK_LOGISTICS_EXCEPTION_KINDS: Final[dict[str, str]] = {
    "rolled_container": "rolled container",
    "missed_cutoff": "missed cut-off",
    "transshipment_delay": "transshipment delay",
    "eta_slip": "ETA slip",
}
# What each candidate does, as the selector and the Next steps list show it.
DESK_LOGISTICS_LABELS: Final[dict[str, str]] = {
    "ask_quotes": "Ask a person to get freight quotes",
    "select_quote": "Choose the cheapest freight quote from {party}",
    "remind_booking": "Remind {party} to confirm the booking",
    "apply_etd": "Propose the ETD from the booking confirmation",
    "apply_voyage": "Propose the voyage from the booking confirmation",
    "ask_vessel": "Ask a person to check the vessel on the booking confirmation",
    "send_si": "Send SI to {party}",
    "ask_si": "Ask a person to prepare and send the SI",
    "remind_vgm": "Remind {party} to declare the VGM",
    "ask_vgm": "Ask a person to declare the VGM",
    "ask_docs": "Ask a person to finish the required documents",
    "remind_gate_in": "Remind {party} to gate in the container",
    "ask_gate_in": "Ask a person to arrange the gate-in",
    "remind_cargo_ready": "Ask {party} for the cargo-ready date",
    "ask_cargo_ready": "Ask a person to record the cargo-ready date",
    "ask_cargo_late": "Ask a person to plan around the late cargo",
    "buyer_update": "Send a buyer update to {party}",
    "risk_refresh": "Refresh the shipment's risk",
    "ask_alert": "Ask a person to look at the tracking alert",
    "ask_exception": "Ask a person to choose a recovery plan",
    "remind_rolled": "Ask {party} to confirm the new sailing and cut-offs",
    "ask_late": "Ask a person: the cut-off has passed",
    "ask_booking": "Ask a person to get the booking confirmed",
    "wait_window": "Wait until 10 days before ETD",
}
# Task titles for questions to a person (`AskPerson`).
DESK_LOGISTICS_TASKS: Final[dict[str, str]] = {
    "ask_quotes": "Get freight quotes for {ref}",
    "ask_vessel": "Check the vessel on the booking confirmation for {ref}",
    "ask_si": "Prepare and send the shipping instructions for {ref}",
    "ask_vgm": "Declare the VGM for {ref}",
    "ask_docs": "Finish the required documents for {ref}",
    "ask_gate_in": "Arrange the gate-in for {ref}",
    "ask_cargo_ready": "Record the cargo-ready date for {ref}",
    "ask_cargo_late": "Cargo for {ref} is ready after the cut-off: plan the sailing",
    "ask_alert": "Look at the tracking alert on {ref}",
    "ask_exception": "Choose a recovery plan for {ref}",
    "ask_late": "The cut-off for {ref} has passed: decide what to do",
    "ask_booking": "Get the booking for {ref} confirmed",
}
# Message templates (our own wording; recipients come from master data).
DESK_LOGISTICS_MESSAGES: Final[dict[str, dict[str, str]]] = {
    "remind_booking": {
        "subject": "{ref}: booking confirmation",
        "body": "Hello,\n\nCould you confirm the booking for shipment {ref}? The first cut-off "
        "is {at}.\n\nThank you.",
    },
    "send_si": {
        "subject": "{ref}: shipping instructions",
        "body": "Hello,\n\nPlease find attached the shipping instructions for shipment {ref}. "
        "The SI cut-off is {at}.\n\nThank you.",
    },
    "remind_vgm": {
        "subject": "{ref}: VGM declaration",
        "body": "Hello,\n\nCould you send the VGM for shipment {ref}? The VGM cut-off is {at}."
        "\n\nThank you.",
    },
    "remind_gate_in": {
        "subject": "{ref}: gate-in",
        "body": "Hello,\n\nCould you confirm the container for shipment {ref} will be gated in "
        "before the cut-off, {at}?\n\nThank you.",
    },
    "remind_cargo_ready": {
        "subject": "{ref}: cargo-ready date",
        "body": "Hello,\n\nCould you tell us the date the cargo for {ref} will be ready? The "
        "first cut-off is {at}.\n\nThank you.",
    },
    "buyer_update": {
        "subject": "{ref}: shipment update",
        "body": "Hello,\n\nAn update on shipment {ref}: {news}. We will keep you informed."
        "\n\nKind regards.",
    },
    "remind_rolled": {
        "subject": "{ref}: new sailing",
        "body": "Hello,\n\nThe booking for shipment {ref} was rolled to another sailing (new ETD "
        "{at}). Could you confirm the new vessel and cut-offs?\n\nThank you.",
    },
}
DESK_LOGISTICS_NEWS: Final[dict[str, str]] = {
    "container_rolled": "the booking was rolled to another sailing; the new ETD is {at}",
    "cargo_ready_late": "the cargo will be ready after the cut-off, so the sailing may change",
    "exception_open": "there is a delay we are working on, and we will confirm the new plan",
}
DESK_LOGISTICS_REASONING: Final[dict[str, dict[str, str]]] = {
    "select_quote": {
        "trigger": "Shipment {ref} has no booking and sails within 10 days.",
        "reasoning": "This is the cheapest freight quote received for the shipment.",
        "if_approved": "The quote from {party} is chosen and a booking request is drafted.",
    },
    "remind_booking": {
        "trigger": "The booking for {ref} is not confirmed yet.",
        "reasoning": "The first cut-off is {at}; the forwarder confirms the booking.",
        "if_approved": "{party} gets a templated reminder to confirm the booking.",
    },
    "apply_etd": {
        "trigger": "The booking confirmation for {ref} was read.",
        "reasoning": "It gives a sailing date that differs from the shipment's ETD.",
        "if_approved": "The shipment's ETD is set to {value}.",
    },
    "apply_voyage": {
        "trigger": "The booking confirmation for {ref} was read.",
        "reasoning": "It gives a voyage number that differs from the booking.",
        "if_approved": "The booking's voyage is set to {value}.",
    },
    "send_si": {
        "trigger": "The SI cut-off for {ref} is {at} and the SI was not sent.",
        "reasoning": "The forwarder needs the shipping instructions before the cut-off.",
        "if_approved": "The shipping instructions are sent to {party}.",
    },
    "remind_vgm": {
        "trigger": "The VGM cut-off for {ref} is {at} and no VGM is declared.",
        "reasoning": "Without a VGM the container can't be loaded.",
        "if_approved": "{party} gets a templated reminder to declare the VGM.",
    },
    "remind_gate_in": {
        "trigger": "The gate-in cut-off for {ref} is {at} and the container isn't gated in.",
        "reasoning": "A container gated in late misses the sailing.",
        "if_approved": "{party} gets a templated reminder about the gate-in.",
    },
    "remind_cargo_ready": {
        "trigger": "Shipment {ref} has no cargo-ready date.",
        "reasoning": "The cut-offs can only be planned with the cargo-ready date.",
        "if_approved": "{party} gets a templated request for the cargo-ready date.",
    },
    "buyer_update": {
        "trigger": "Something changed on shipment {ref}.",
        "reasoning": "The buyer should hear about it from us first.",
        "if_approved": "{party} gets a templated shipment update.",
    },
    "remind_rolled": {
        "trigger": "The booking for {ref} was rolled to another sailing.",
        "reasoning": "The new vessel and cut-offs must be confirmed by the forwarder.",
        "if_approved": "{party} gets a templated request to confirm the new sailing.",
    },
}
# A time on the port's clock; without the port's own zone, the zone used is named instead.
DESK_LOGISTICS_PORT_CLOCK: Final[dict[str, str]] = {
    "exact": "{time} ({port})",
    "approximate": "{time} ({zone} time; the port's own zone is unknown)",
}
DESK_LOGISTICS_WEEKDAYS: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DESK_LOGISTICS_MONTHS: Final = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip
# --- end #81
# --- #646 customs invoice and shipper's letter of instruction (ADR 0710)
SHIPMENT_DOCUMENTS: Final[dict[str, str]] = {
    "forwarder_required": "Add the freight forwarder (or the booking's carrier) to the shipment"
    " before drafting the shipper's letter of instruction.",
}
DOCUMENT_TYPES.update({"CUSTOMS_INV": "Customs invoice", "SLI": "Shipper's letter of instruction"})
# --- end #646


# --- #702 checklist correction note
CUSTOMS["correction_note_summary"] = "Corrections to the customs checklist v{version} for {ref}"
CUSTOMS["correction_note_greeting"] = "Dear {name},"
CUSTOMS["correction_note_intro"] = (
    "Please correct the customs checklist v{version} for shipment {ref}:"
)
CUSTOMS["correction_note_line"] = (
    "{n}. {field}: your checklist shows {found}; it should be {expected}."
)
CUSTOMS["correction_note_blank"] = "(blank)"
CUSTOMS["correction_note_see_note"] = "(see note)"
CUSTOMS["correction_note_signoff"] = "Regards,"
CUSTOMS["correction_note_trigger"] = "Checklist v{version} returned with {count} correction(s)"
CUSTOMS["correction_note_reasoning"] = (
    "A person returned the broker's checklist with corrections. The note lists them as they "
    "were entered; no one has written new wording."
)
CUSTOMS["correction_note_if_approved"] = (
    "The note and the checklist are sent to {broker} by {channel}. Nothing else changes."
)
CUSTOMS["correction_note_audit"] = "{ref}: correction note for checklist v{version} drafted"
CUSTOMS["checklist_not_returned"] = (
    "Only a checklist that was returned with corrections can have a correction note."
)
CUSTOMS["broker_missing"] = "Choose the customs broker on this job before drafting a note."
CUSTOMS["broker_contact_missing"] = (
    "The customs broker has no email or WhatsApp contact. Add one to send the note."
)
CUSTOMS["correction_note_too_long"] = "The note is too long to send. Shorten the corrections."
# --- end #702

# --- #678 shipper declarations (ADR 0710)
SHIPMENT_DOCUMENTS.update(
    {
        "packing_material_required": "Set the shipment's packing material (wood treated to ISPM 15,"
        " or no wood) before drafting the wood packaging declaration.",
        "dangerous_goods_present": "This shipment has dangerous goods, so it can't be declared"
        " non-hazardous. Use the dangerous goods declaration instead.",
    }
)
# NWPD is both statements now (no wood, or ISPM 15 wood), so its name is the wider one.
DOCUMENT_TYPES.update(
    {"NON_HAZ": "Non-hazardous cargo declaration", "NWPD": "Wood packaging declaration"}
)
# --- end #678 shipper declarations


# --- #650 declaration lock (ADR 0102 "Declaration lock")
PAYMENTS["invoice_locked_by_declaration"] = (
    "Export declaration {number} is filed, so this invoice can't change. Record the "
    "declaration's amendment first, or use a credit or debit note once the invoice is issued."
)
PAYMENTS["declaration_amendment_invalid"] = (
    "Choose an amendment recorded on the filed export declaration after this record last "
    "changed: each amendment allows one change."
)
DOCUMENT_RECORDS["document_locked_by_declaration"] = (
    "Export declaration {number} is filed, so this commercial invoice can't get a new version. "
    "Record the declaration's amendment first, then revise it citing that amendment."
)
# --- end #650


# --- #216 shipment costs (ADR 0371)
SHIPMENT_COST_LABELS: Final[dict[str, str]] = {
    "product_cost": "Goods",
    "freight": "Freight",
    "customs_broker": "Customs broker",
    "transport": "Inland transport",
    "inspection": "Inspection",
    "bank_charges": "Bank charges",
    "insurance": "Insurance premium",
    "port": "Port charges",
    "other": "Other",
}
SHIPMENT_COSTS: Final[dict[str, str]] = {
    "goods": "Goods ({po_ref})",
    "costed": "Costed in {quotation_ref}",
}
# --- end #216

# --- #649 out-of-date documents
EVENT_LINES["document.out_of_date_changed"] = (
    "Document {document_type_code} checked against its source data: out of date is {out_of_date}"
)
TIMER_KIND_LABELS["compose.staleness_check"] = (
    "a check of issued documents against their source data"
)
# --- end #649

# --- #240 forward utilisation (ADR 0373)
FX_CONTRACTS.update(
    {
        "exceeds_forward_balance": "That's more than the {balance} left on this forward contract.",
        "payment_not_found": "We couldn't find that receipt.",
        "payment_currency_mismatch": (
            "That receipt is in {payment}, but this forward contract sells {base}."
        ),
        "exceeds_payment": "That's more than the {left} still free on that receipt.",
        "rollover_date": "Roll over to a date after the current maturity, {date}.",
        "fx_contract_utilise_date": "The utilisation date can't be before the booking date.",
        "utilisation_not_found": "We couldn't find that utilisation on this forward contract.",
        "utilised": "Forward {ref}: {amount} utilised at {rate}",
        "rolled_over": "Forward {ref} rolled over to {date} at {rate}",
        "utilisation_undone": "Forward {ref}: utilisation of {amount} undone: {reason}",
    }
)
FX_CONTRACT_EVENTS.update(
    {
        "fx_contract.utilised": "Forward contract utilised",
        "fx_contract.rolled_over": "Forward contract rolled over",
        "fx_contract.utilisation_undone": "Forward contract utilisation undone",
    }
)

# --- #306 licence obligations (ADR 0376)
LICENCES.update(
    {
        "invalid_transition": "Licence {number} is {status}, so it can't go to {to}.",
        "licence_on_date": "The date can't be before the licence was issued.",
        "link_currency_mismatch": (
            "{document} is in {currency} and this licence is in {licence_currency}. We don't "
            "convert: link lines of a declaration in {licence_currency}."
        ),
        "declaration_not_final": (
            "{document} is {status}. Link its lines once it has been filed with its number and "
            "date."
        ),
        "declaration_no_lines": "{document} has no lines to link.",
        "declaration_line_unknown": "Line {line} isn't on {document}.",
        "declaration_line_value_missing": "Line {line} of {document} has no value to link.",
        "declaration_direction_import": (
            "Choose the licence item the import lines of {document} use."
        ),
        "transition_closure_applied": "Closure applied for licence {number}: {reference}",
        "transition_closed": "Licence {number} closed: {reference}",
        "obligation_fulfilled": "Licence {number}: the export obligation is fulfilled",
        "obligation_reopened": "Licence {number}: the export obligation is open again",
        "expired": "Licence {number} expired with the export obligation open",
    }
)
LICENCE_EVENTS.update(
    {
        "licence.obligation_fulfilled": "Export obligation fulfilled",
        "licence.closure_applied": "Closure applied for a licence",
        "licence.closed": "Licence closed",
        "licence.expired": "Licence expired",
        "licence.date_due": "A licence date is coming up",
    }
)
# Texts of the reminder timers: the task (stored), and the notification (in the member's language).
LICENCE_TIMERS: Final[dict[str, str]] = {
    "import_task": "Imports under licence {number} ({programme}) end {date}",
    "import_detail": (
        "Imports under this licence are valid until {date} ({days} days). Bring in what you "
        "still need before then."
    ),
    "import_what": "import validity",
    "import_when": "ends in {days} days ({date})",
    "obligation_task": "Export obligation of licence {number} ({programme}) is due {date}",
    "obligation_detail": (
        "{remaining} of the export obligation is still open and it is due on {date} ({days} "
        "days). Link the export declarations that discharge it."
    ),
    "obligation_what": "export obligation",
    "obligation_when": "is due in {days} days ({date})",
    "closing_task": "Close licence {number} ({programme}) by {date}",
    "closing_detail": "The closing application for this licence is due on {date} ({days} days).",
    "closing_what": "closing application",
    "closing_when": "is due in {days} days ({date})",
    "expired_task": "Licence {number} ({programme}) expired with the export obligation open",
    "expired_detail": (
        "The export obligation of {remaining} wasn't met by {date}. Check with your adviser what "
        "the authority requires now."
    ),
    "expired_what": "export obligation",
    "expired_when": "wasn't met by {date}: the licence has expired",
}
TIMER_KIND_LABELS.update(
    {
        "licence_import_validity": "a licence's import validity ending",
        "licence_obligation_due": "a licence's export obligation falling due",
        "licence_closing_due": "a licence's closing application falling due",
    }
)
# --- end #306

# --- #329 accounting integrations API (ADR 0395)
ACCOUNTING_API: Final[dict[str, str]] = {
    "unknown_provider": "Choose Zoho Books, Xero or QuickBooks Online.",
    "provider_not_connected": "{provider} isn't connected to this workspace.",
    "provider_needs_reconnect": (
        "{provider} needs you to sign in again before its accounts can be listed."
    ),
    "provider_unreachable": "{provider} could not be reached. Try again in a minute.",
    "item_not_found": "That sync entry doesn't exist.",
    "item_not_retryable": "This entry is {status}: there is nothing to send again.",
    "mapping_key_invalid": "'{key}' isn't a tax treatment or a bank account of this workspace.",
    "mappings_updated": "{provider} mapping updated",
    "retried": "{what} queued to send to {provider} again",
    "push_summary": "Send {what} to {provider}",
}
ACCOUNTING_EVENTS.update(
    {
        "accounting.mappings_updated": "Accounting mapping updated",
        "accounting.sync_retried": "Accounting entry queued again",
    }
)
OUTBOX_KIND_LABELS.update({"accounting.push": "Send a document to your accounting books"})
ACCOUNTING_NEEDS_RECONNECT_DETAIL: Final = (
    "{provider} refused EximFlow's sign-in. Entries wait until someone reconnects it under "
    "Integrations."
)
# --- end #329


# --- #710 AI credits for the workspace
AI_CREDIT_ENTRY_KIND_LABELS: Final[dict[str, str]] = {
    "grant": "Monthly grant",
    "top_up": "Credits added",
    "usage": "AI usage",
    "adjustment": "Adjustment",
    "expiry": "Unused credits expired",
}

AI_CREDIT_REQUESTS: Final[dict[str, str]] = {
    "not_enabled": "This workspace is not on AI credits.",
    "request_open": "You already have a credit request open. The EximFlow team will reply soon.",
    "request_not_found": "That credit request was not found.",
    "request_blank": "Tell us why you need more credits.",
    "email_subject": "AI credits request {reference} from {workspace}",
    "email_body": (
        "Reference: {reference}\n"
        "Workspace: {workspace} ({tenant_id})\n"
        "Member: {email} ({user_id})\n"
        "Balance: {balance}\n"
        "Credits this cycle: {cycle_credited}\n"
        "Used this cycle: {used}\n"
        "Reason: {reason}\n"
        "\nResolve it in the platform console: /ops/credits\n"
    ),
    "email_summary": "AI credits request {reference}",
    "audit_summary": "Asked for more AI credits ({reference})",
}
# --- end #710


# --- #708 platform insights (ADR 0703)
OPS["insights_range"] = "Choose a date range of at most {days} days, with the start before the end."
OPS["insights_workspace_not_found"] = "No such workspace."
# --- end #708

# --- #679 pack documents (ADR 0710)
COMPOSE_PACK_FORMS: Final[dict[str, str]] = {
    "doc_type_not_offered": "This document is only drafted for companies in {countries}.",
}
DOCUMENT_TYPES.update({"EVD": "Export value declaration"})
# --- end #679

# --- #300 courier dispatches
COURIER_DISPATCHES: Final[dict[str, str]] = {
    "not_found": "Courier dispatch not found.",
    "archived": "This courier dispatch is archived. Restore it before changing it.",
    "shipment_not_found": "We couldn't find that shipment, or it's archived.",
    "set_foreign": "That document set isn't a live document set of this shipment.",
    "document_foreign": (
        "Every document on a dispatch must be a live document of the dispatch's shipment. "
        "{count} of them aren't."
    ),
    "courier_name_required": "Enter the courier's name when the courier is Other.",
    "recipient_not_found": "We couldn't find that recipient among your active parties.",
    "recipient_name_required": "Enter the recipient's name, or choose a party.",
    "transition_invalid": "A dispatch can't go from {current} to {target}.",
    "sent_at_not_allowed": "Mark the dispatch as sent before giving a sent time.",
    "delivered_at_not_allowed": "Mark the dispatch as delivered or returned first.",
    "delivered_before_sent": "The delivery can't be before the dispatch was sent.",
    "created": "Recorded courier dispatch {awb} ({courier})",
    "updated": "Updated courier dispatch {awb}",
    "archived_audit": "Archived courier dispatch {awb}",
}
COURIER_NAMES: Final[dict[str, str]] = {
    "dhl": "DHL",
    "fedex": "FedEx",
    "ups": "UPS",
    "aramex": "Aramex",
    "tnt": "TNT",
    "bluedart": "Blue Dart",
    "other": "Other",
}
SUBJECT_LABELS.update({"courier_dispatch": "Courier dispatch"})
EVENT_LINES.update(
    {
        "courier_dispatch.created": "Courier dispatch {awb} recorded",
        "courier_dispatch.updated": "Courier dispatch {awb} changed",
        "courier_dispatch.sent": "Courier dispatch {awb} sent",
        "courier_dispatch.delivered": "Courier dispatch {awb} delivered",
        "courier_dispatch.returned": "Courier dispatch {awb} returned",
        "courier_dispatch.archived": "Courier dispatch {awb} archived",
    }
)
# --- end #300

# --- #707 early access plan
EARLY_ACCESS: Final[dict[str, str]] = {
    "plan_name": "Early access",
    "grant_reason": "Early access monthly credits",
    "audit_subscription_started": "Plan started: {plan}",
}
# --- end #707
# --- #747 tally bridge holds
TIMER_KIND_LABELS.update({"tally.parked_result": "a Tally result saved during a hold"})
# --- end #747


# --- #741 credit policy
AI_CREDIT_POLICY: Final[dict[str, str]] = {
    "override_not_found": "This workspace uses the platform defaults; there is no override to remove.",
    "rate_exists": "A rate for {meter} already starts at {effective_from}.",
    "rate_in_past": "A new rate can start now or later, never in the past.",
    "rate_too_far_ahead": "A new rate can start at most {days} days from now.",
    "workspace_not_found": "We could not find that workspace.",
    "grant_top_up_reason": "Early access monthly credits (raised this month)",
    "audit_override_set": "AI credit policy override saved",
    "audit_override_cleared": "AI credit policy override removed: platform defaults apply",
}
# --- end #741

# --- #713 sign-up approval (ADR 0705)
SIGNUP_APPROVAL: Final[dict[str, str]] = {
    "not_found": "Workspace not found.",
    "not_pending": "This sign-up is not waiting for approval.",
    "approved_line": "Sign-up approved by EximFlow",
    "declined_line": "Sign-up declined by EximFlow",
    "welcome_subject": "Your EximFlow workspace is ready",
    "welcome_body": (
        "Hello,\n\n"
        "Your EximFlow workspace {workspace} is ready.\n\n"
        "Free during early access, with 1,500 AI credits a month.\n\n"
        "Sign in to start: {url}\n\n"
        "The EximFlow team"
    ),
    "welcome_summary": "Workspace ready: {workspace}",
    "decline_subject": "About your EximFlow sign-up",
    "decline_body": (
        "Hello,\n\n"
        "Thank you for your interest in EximFlow. We are not able to open the workspace "
        "{workspace} for you.\n\n"
        "Reason: {reason}\n\n"
        "The workspace will be closed and its data deleted after {days} days. If you think "
        "this is a mistake, write to us at {support}.\n\n"
        "The EximFlow team"
    ),
    "decline_summary": "Sign-up declined: {workspace}",
}
EVENT_LINES.update(
    {
        "workspace.signup_approved": "Sign-up approved by EximFlow",
        "workspace.signup_declined": "Sign-up declined by EximFlow",
    }
)
# --- end #713

# --- #644 bill of materials
BOM: Final[dict[str, str]] = {
    "bom_not_found": "This product has no bill of materials.",
    "product_archived": "This product is archived. Restore it before changing its bill of materials.",
    "stale_no_active": (
        "This bill of materials was removed after you loaded it. Reload and try again."
    ),
    "concurrent_save": "Someone saved this bill of materials at the same time. Reload and try again.",
    "bom_self_component": "Line {line_no}: a product can't be a component of itself.",
    "bom_cycle": (
        "Line {line_no}: {sku} already uses this product in its own bill of materials,"
        " so it can't be a component here."
    ),
    "bom_duplicate_component": (
        "Line {line_no}: this component is already on another line. Combine the quantities."
    ),
    "bom_component_not_found": "Line {line_no}: the component product wasn't found.",
    "bom_component_archived": (
        "Line {line_no}: {sku} is archived. Restore it or choose another component."
    ),
    "bom_unit_incompatible": (
        "Line {line_no}: {unit} doesn't convert to {component_unit}, the unit {sku} is kept in."
        " Add a unit conversion on that product or use its unit."
    ),
    "audit_revised": "Bill of materials revision {revision} saved for {sku}",
    "audit_retired": "Bill of materials revision {revision} of {sku} retired",
}
EVENT_LINES["product.bom_revised"] = "Bill of materials updated"
EVENT_LINES["product.bom_retired"] = "Bill of materials removed"
# --- end #644


# --- #252 insurance declarations (ADR 0354 "Declarations")
INSURANCE_DECLARATIONS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that insurance declaration.",
    "policy_not_found": "We couldn't find that insurance policy.",
    "shipment_not_found": "We couldn't find that shipment.",
    "declaration_exists": "This shipment already has a live insurance declaration, {ref}.",
    "declaration_exists_race": "This shipment just got another live insurance declaration.",
    "policy_not_marine": "Declarations go under a marine policy, and {policy_no} isn't one.",
    "policy_not_valid_on_date": (
        "Policy {policy_no} covers {valid_from} to {valid_to}, not the sailing date {departure}."
    ),
    "mode_not_covered": "Policy {policy_no} doesn't cover {mode} shipments.",
    "declaration_currency_mismatch": (
        "The invoice and freight must be in the policy currency, {currency}. "
        "Convert them first: EximFlow doesn't guess exchange rates here."
    ),
    "freight_required": "{incoterm} prices leave out the freight. Enter the freight amount.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "certificate_no_required": "Enter the certificate number the insurer issued.",
    "declaration_transition_invalid": "A {from_status} declaration can't become {to_status}.",
    "declaration_not_draft": "Only a draft declaration can be changed.",
    "declaration_not_archivable": "Only a draft or cancelled declaration can be archived.",
    "reason_required": "Say why you are cancelling the declaration (at least 5 characters).",
    "details_required": (
        "Add the {field} for this declaration: the shipment doesn't have it to fill in."
    ),
    "policy_in_use": (
        "Policy {policy_no} has {count} live insurance declaration(s). "
        "Cancel or archive them before archiving the policy."
    ),
    "created": "Added insurance declaration {ref} for shipment {shipment_ref}",
    "updated": "Updated insurance declaration {ref}",
    "declared": "Recorded declaration {ref} as declared to the insurer",
    "certified": "Recorded certificate {certificate_no} on declaration {ref}",
    "cancelled": "Cancelled insurance declaration {ref}",
    "archived": "Archived insurance declaration {ref}",
}
INSURANCE_DECLARATION_EVENTS: Final[dict[str, str]] = {
    "insurance_declaration.created": "Insurance declaration added",
    "insurance_declaration.updated": "Insurance declaration changed",
    "insurance_declaration.declared": "Insurance declared to the insurer",
    "insurance_declaration.certified": "Insurance certificate recorded",
    "insurance_declaration.cancelled": "Insurance declaration cancelled",
    "insurance_declaration.archived": "Insurance declaration archived",
}
SUBJECT_LABELS.update({"insurance_declaration": "Insurance declaration"})
# --- end #252

# --- #712 operator emails
OPERATOR_MAIL: Final[dict[str, str]] = {
    "signup_subject": "New sign-up: {name} ({country})",
    "signup_summary": "New sign-up: {name}",
    "signup_body": (
        "A new workspace signed up.\n"
        "Name: {name}\n"
        "Country: {country} · Currency: {currency} · Trade: {trade}\n"
        "Created: {created} · Status: {status}\n"
        "Signed up from: {domain}\n"
        "Open the platform console: /ops\n"
    ),
    "status_active": "active",
    "status_pending": "pending approval",
    "digest_subject": "EximFlow weekly: {signups} sign-ups, {credits} credits used, ${cost} AI cost",
    "digest_summary": "Weekly platform digest {week}",
    "digest_head": "EximFlow weekly digest, {start} to {end} (UTC)\n",
    "digest_totals": (
        "Workspaces: {workspaces} · New sign-ups: {signups} · Active in the last 7 days: "
        "{active}\n"
        "AI credits used: {credits} · AI cost: ${cost}\n"
        "Open top-up requests: {requests}\n"
    ),
    "digest_empty": "No activity recorded this week.\n",
    "digest_none": "None.",
    "digest_top": "Top workspaces by AI credits used",
    "digest_stalled": "Stalled onboarding",
    "digest_near_zero": "Near zero credits",
    "digest_exhausted": "Out of credits",
    "digest_inactive": "Inactive for 7 days or more",
    "digest_more": "... and {count} more",
    "digest_footer": "Open the platform console: /ops\n",
}
# --- end #712

# --- #83 sales desk (ADR 0456 "Sales desk (#83)")
# Each open item's title on Next steps (our wording; values from records).
DESK_SALES_ITEMS: Final[dict[str, str]] = {
    "rfq_gaps": "Enquiry {ref}: not stated yet: {fields}",
    "clarifying_question_unanswered": "Enquiry {ref}: no reply from {buyer} to our questions",
    "quotation_to_draft": "Enquiry {ref}: draft the quotation",
    "quotation_to_finish": "{quotation}: add the missing lines or prices",
    "quotation_draft_ready": "{quotation}: review it before it can be sent",
    "quotation_unsent": "{quotation}: ready to send to {buyer}",
    "quotation_emailed": "{quotation}: emailed to {buyer}; mark it sent",
    "quotation_expiring": "{quotation} valid until {date}; no reply from {buyer}",
    "counter_offer_open": "{quotation}: {buyer} sent a counter-offer",
    "po_received_to_compare": "Buyer PO for {order}: compare it with the quotation",
    "po_differences_open": "Buyer PO for {order}: {count} differences open",
}
# The enquiry fields the clarifying question asks about (the analysis' gap codes).
DESK_SALES_FIELDS: Final[dict[str, str]] = {
    "customer": "who the enquiry is from",
    "product": "the exact product you need",
    "grade": "the grade or specification",
    "quantity": "the quantity, with its unit",
    "packing": "the packing you prefer",
    "incoterm": "the delivery terms (Incoterm) and place",
    "delivery_window": "when you need the goods shipped",
    "payment_terms": "your payment terms",
    "documents_requested": "the documents you need with the shipment",
    "destination": "the destination port or city",
    "currency": "the currency for the quotation",
    "target_price": "your target price",
}
# Buyer PO difference codes as the amendment request to the buyer lists them.
DESK_SALES_PO_DIFFERENCES: Final[dict[str, str]] = {
    "currency": "the currency",
    "incoterm": "the Incoterm",
    "incoterm_place": "the Incoterm's named place",
    "payment_method": "the payment method",
    "payment_terms": "the payment terms",
    "line_not_quoted": "a line we did not quote",
    "line_not_ordered": "a quoted line missing from the PO",
    "line_product": "a product on a line",
    "line_matched_by_position": "a line we could only match by its position",
    "line_unit": "a unit of measure",
    "line_quantity": "a quantity",
    "line_price_lower": "a unit price below our quotation",
    "line_price_higher": "a unit price above our quotation",
    "line_amount": "a line amount",
    "total": "the total",
    "latest_ship_date": "the latest shipment date",
    "partial_shipment": "partial shipments",
    "transhipment": "transhipment",
    "document_not_planned": "a document we did not plan to provide",
    "document_unknown": "a document we could not identify",
    "marking": "the marking",
    "quotation_expired": "the PO date (after our quotation's validity)",
}
# What each candidate does ("does" for the selector, the next action on Next steps), the tasks
# it asks a person to do, and the messages it proposes.
DESK_SALES: Final[dict[str, str]] = {
    "no_number": "(no number)",
    "revision": "{ref} r{revision}",
    "the_buyer": "the buyer",
    "greeting": "Dear {name},",
    "greeting_plain": "Hello,",
    "sign_off": "Kind regards",
    "send_clarify": "Ask {buyer} about the missing details",
    "ask_clarify": "Ask {buyer} about the missing details yourself",
    "task_clarify": "Ask {buyer} about enquiry {ref}: {fields}",
    "wait_clarify_pending": "The clarifying question is waiting for approval",
    "clarify_subject": "Your enquiry {ref}: a few details",
    "clarify_body": (
        "Thank you for your enquiry {ref}. To prepare an accurate quotation, could you please "
        "confirm the following:\n{questions}\n\nWe will send the quotation as soon as we have "
        "these details."
    ),
    "clarify_trigger": "Enquiry {ref} doesn't say: {fields}",
    "clarify_reasoning": "These details are needed to quote accurately",
    "clarify_if_approved": "The questions are emailed to {buyer}",
    "wait_clarify": "Wait for {buyer}'s reply to our questions",
    "remind_clarify": "Remind {buyer} about our questions",
    "ask_chase": "Follow up with {buyer} yourself",
    "task_chase_clarify": "Follow up with {buyer}: no reply to our questions on enquiry {ref}",
    "clarify_reminder_subject": "Your enquiry {ref}: our questions",
    "clarify_reminder_body": (
        "We wrote to you about your enquiry {ref} with a few questions. Could you let us know "
        "the details so we can send you our quotation?"
    ),
    "clarify_reminder_trigger": "No reply to our questions on enquiry {ref} after 3 days",
    "clarify_reminder_reasoning": "The quotation waits for these details",
    "reminder_if_approved": "A reminder is emailed to {buyer}",
    "ask_draft": "Ask a person to draft the quotation",
    "task_draft": "Draft the quotation for enquiry {ref} ({buyer})",
    "task_draft_detail": (
        "Use Draft with AI or the cost sheet and the price list; prices are never filled in "
        "automatically."
    ),
    "ask_finish": "Ask a person to finish {quotation}",
    "task_finish": "Finish {quotation}: add the missing lines or prices",
    "ask_review": "Ask a person to review {quotation}",
    "task_review": "Review {quotation} before sending it",
    "task_review_detail": (
        "Check its validity date, the Incoterm's named place and the margin sign-off."
    ),
    "send_quotation": "Send {quotation} to {buyer}",
    "ask_mark_sent": "Ask a person to mark {quotation} sent",
    "task_mark_sent": "Mark {quotation} sent: its document was emailed to the buyer",
    "ask_regenerate": "Ask a person to regenerate {quotation}'s document",
    "task_regenerate": "Regenerate the document of {quotation}: it no longer matches the quotation",
    "ask_send": "Ask a person to send {quotation}",
    "task_send": "Send {quotation} to {buyer}",
    "task_send_detail": (
        "Generate the quotation document and check the buyer has a contact with an email "
        "address, then send it."
    ),
    "quotation_subject": "Quotation {quotation} for your enquiry {ref}",
    "quotation_body": (
        "Thank you for your enquiry {ref}. Please find our quotation {quotation} attached, "
        "valid until {date}."
    ),
    "quotation_trigger": "{quotation} is complete and not sent yet",
    "quotation_reasoning": "The quotation's prices and totals come from the quotation record",
    "quotation_if_approved": "{quotation} is emailed to {buyer}",
    "wait_quotation": "Wait for {buyer}'s reply to {quotation}",
    "remind_quotation": "Send {buyer} a follow-up",
    "task_chase_quotation": "Follow up with {buyer} on {quotation}",
    "quotation_reminder_subject": "Our quotation {quotation}",
    "quotation_reminder_body": (
        "We sent you our quotation {quotation}, valid until {date}. Do you have any questions, "
        "or shall we proceed?"
    ),
    "quotation_reminder_trigger": "No reply to {quotation}; it is valid until {date}",
    "quotation_reminder_reasoning": "A follow-up before the validity ends",
    "ask_counter": "Ask a person to revise {quotation}",
    "task_counter": "Revise {quotation}: {buyer} sent a counter-offer",
    "ask_compare_po": "Ask a person to compare the buyer's PO",
    "task_compare_po": "Compare the buyer's PO for {order} with the quotation",
    "ask_po_differences": "Ask a person to decide the PO differences",
    "task_po_differences": "Decide the open differences on the buyer's PO for {order}",
    "send_po_amendment": "Ask {buyer} to amend the PO",
    "po_amendment_subject": "Your purchase order for {order}",
    "po_amendment_body": (
        "Thank you for your purchase order for {order}. Before we confirm it, could you please "
        "amend the following so it matches our quotation:\n{lines}"
    ),
    "po_amendment_trigger": "{count} differences on the buyer's PO for {order} were not accepted",
    "po_amendment_reasoning": "The order can't be confirmed until the PO matches",
    "po_amendment_if_approved": "The amendment request is emailed to {buyer}",
}
# --- end #83

# --- #82 collections desk (ADR 0456 "Collections desk (#82)")
# One line of the plan per rule code (Next steps on the invoice; the manual twin). Amounts are
# exact, formatted to the currency's minor unit.
DESK_COLLECTIONS_ITEMS: Final[dict[str, str]] = {
    "invoice_due_soon": "Invoice {invoice}: {amount} due on {date}",
    "invoice_overdue": "Invoice {invoice}: {amount} open, {bucket}",
    "payment_advice_unmatched": "Payment of {amount} from the buyer ({date}) not matched yet",
    "short_payment": "Received {received} of {total}: {short} short (likely bank charges)",
    "advance_unapplied": "Advance of {amount} from the buyer not applied to {invoice} yet",
    "proceeds_deadline": "Invoice {invoice}: export proceeds to be realised by {date}",
    "proceeds_deadline_open": "Invoice {invoice}: export proceeds to be realised",
    "incentive_blocker": "{programme} incentive claim blocked: {blockers}",
    "lc_maturity": "Bill {ref} under the LC matures on {date}: {amount}",
    "complaint_open": "Complaint {ref} open: payment reminders paused",
}
# Payment reminders to the buyer, one template per stage of the ladder (the ageing bucket).
DESK_COLLECTIONS_REMINDERS: Final[dict[str, dict[str, str]]] = {
    "due_soon": {
        "subject": "Invoice {invoice} is due on {due}",
        "body": (
            "Dear {greeting},\n\nA quick note that invoice {invoice} for {amount} is due on "
            "{due}. If payment is already on its way, thank you.\n\nKind regards"
        ),
    },
    "1_30": {
        "subject": "Reminder: invoice {invoice} ({amount})",
        "body": (
            "Dear {greeting},\n\nOur records show invoice {invoice} for {amount}, due on {due}, "
            "is still open ({days} days past due). Could you let us know when we can expect "
            "payment? If it has already been sent, please share the bank reference.\n\n"
            "Kind regards"
        ),
    },
    "31_60": {
        "subject": "Overdue: invoice {invoice} ({amount}), {days} days past due",
        "body": (
            "Dear {greeting},\n\nInvoice {invoice} for {amount} was due on {due} and is now "
            "{days} days overdue. Please arrange payment this week and send us the remittance "
            "details.\n\nRegards"
        ),
    },
    "61_90": {
        "subject": "Second notice: invoice {invoice} ({amount}) is {days} days overdue",
        "body": (
            "Dear {greeting},\n\nInvoice {invoice} for {amount}, due on {due}, is still unpaid "
            "after {days} days. Please settle it now or tell us by return when it will be paid."
            "\n\nRegards"
        ),
    },
    "90_plus": {
        "subject": "Final reminder: invoice {invoice} ({amount}) is {days} days overdue",
        "body": (
            "Dear {greeting},\n\nDespite our earlier reminders, invoice {invoice} for {amount}, "
            "due on {due}, remains unpaid after {days} days. Please settle it within 7 days or "
            "contact us to agree a date.\n\nRegards"
        ),
    },
}
# What each candidate does ("does" for the selector, the next action on Next steps), the tasks it
# asks a person to do, and the messages it proposes (our own templates; values from records).
DESK_COLLECTIONS: Final[dict[str, str]] = {
    "no_invoice_number": "(draft)",
    "no_ref": "(no reference)",
    "no_blocker": "see the claim",
    "no_buyer": "the buyer",
    "no_bank": "the bank",
    # Candidate labels.
    "remind_buyer": "Send a payment reminder to {buyer} for invoice {invoice}",
    "wait_reminder": "Hold payment reminders for invoice {invoice} while a complaint is open",
    "wait_complaint": "Wait until the complaint is resolved",
    "ask_chase": "Ask a person to chase payment of invoice {invoice}",
    "ask_short": "Book {amount} {currency} as bank charges or ask the buyer",
    "message_short": "Ask {buyer} about the short payment",
    "ask_match": "Ask a person to match the payment to an invoice",
    "ask_advance": "Ask a person to apply the advance",
    "ask_realise": "Ask a person to record the realisation of the proceeds",
    "ask_incentive": "Ask a person to clear the incentive claim's blockers",
    "wait_maturity": "Wait until bill {ref} matures",
    "ask_maturity": "Ask a person to follow up bill {ref} with the bank",
    "message_bank": "Ask {bank} about the proceeds of bill {ref}",
    # Task titles and details (a person's to-do on the invoice).
    "task_chase": "Chase {buyer} for payment of invoice {invoice}",
    "task_short": "Book {amount} short on invoice {invoice} as bank charges or ask the buyer",
    "task_short_detail": "The difference is within the bank-charges tolerance of the payment "
    "settings. Book it as bank charges on the payment's allocation, or ask the buyer to pay it.",
    "task_match": "Match the payment of {amount} from the buyer (invoice {invoice} is open)",
    "task_advance": "Apply the advance of {amount} to invoice {invoice} if it belongs to it",
    "task_realise": "Record the realisation of the proceeds of invoice {invoice} (due {date})",
    "task_incentive": "Clear the blockers: {title}",
    "task_maturity": "Follow up bill {ref} (invoice {invoice}) with the bank: it has matured",
    # Messages.
    "short_subject": "Invoice {invoice}: {short} short",
    "short_body": (
        "Dear {greeting},\n\nThank you for your payment of {received} against invoice {invoice}. "
        "It is {short} short of the invoice amount, probably bank charges deducted on the way. "
        "Could you confirm whether you will send the difference, or whether the charges were "
        "on your side?\n\nKind regards"
    ),
    "maturity_subject": "Bill {ref}: proceeds due on {date}",
    "maturity_body": (
        "Dear {greeting},\n\nBill {ref} for {amount} (our invoice {invoice}) matured on {date}. "
        "Please let us know when the proceeds will be credited to our account.\n\nKind regards"
    ),
    # Reasoning shown on the approval.
    "reminder_trigger": "Invoice {invoice} has {amount} open (due {due}).",
    "reminder_reasoning": "Next step on the reminder ladder: {stage}.",
    "reminder_if_approved": "A payment reminder goes to {buyer}'s contact from master data.",
    "short_trigger": "Received {received} against invoice {invoice}: {short} short.",
    "short_reasoning": "The difference is within the bank-charges tolerance; the buyer can "
    "confirm whether they will pay it.",
    "maturity_trigger": "Bill {ref} for {amount} matured on {date}; invoice {invoice} is unpaid.",
    "maturity_reasoning": "The proceeds of a matured bill are due from the bank.",
    "message_if_approved": "The message goes to {party}'s contact from master data.",
}
# --- end #82

# --- #717 usage limits
AI_USAGE["allowance_locked"] = "EximFlow set this limit. Contact us to change it."
USAGE_LIMITS: Final[dict[str, str]] = {
    "workspace_not_found": "We could not find that workspace.",
    "seat_limit_reached": (
        "This workspace has reached its limit of {limit} members. Contact us to add more."
    ),
    "audit_set": "EximFlow set the {key} limit",
    "audit_cleared": "EximFlow removed the {key} limit override",
}
# --- end #717

# --- #709 credits pause: the at-zero pause, the runaway cap and the support alert (ADR 0760)
AI_FEATURE_ERRORS["credits_exhausted"] = (
    "{name} is paused: this month's AI credits are used up. {manual}"
)
AI_FEATURE_ERRORS["credits_cap_reached"] = (
    "{name} is paused: this month's AI use reached the safety limit for this workspace. {manual}"
)
AI_FEATURE_REASONS["credits_exhausted"] = "Paused: AI credits used up"
AI_FEATURE_REASONS["credits_cap_reached"] = "Paused: AI use reached the monthly safety limit"
AI_CREDIT_ALERTS: Final[dict[str, str]] = {
    "exhausted_subject": "AI credits used up: {workspace}",
    "exhausted_summary": "AI credits used up: {workspace}",
    "exhausted_body": (
        "Workspace: {workspace} ({tenant_id})\n"
        "Credits this cycle: {cycle_credited} (since {cycle_started_at})\n"
        "Used up at: {armed_at}\n"
        "\nIts credit policy keeps AI working at 0 credits, so its members see no change. "
        "Usage from now on is recorded as unfunded until credits are added.\n"
        "\nAdd credits or change its policy in the platform console: /ops/credits\n"
    ),
    "cap_subject": "AI use reached the safety limit: {workspace}",
    "cap_summary": "AI use reached the safety limit: {workspace}",
    "cap_body": (
        "Workspace: {workspace} ({tenant_id})\n"
        "AI credits used this cycle: {used} (since {cycle_started_at})\n"
        "Safety limit: {cap} ({multiple} x the larger of the monthly grant {grant} and the "
        "{cycle_credited} credits this cycle)\n"
        "\nAI features that use credits are paused for this workspace until more credits are "
        "added, its limit is raised or the next cycle starts. Manual work carries on.\n"
        "\nAdd credits or change its policy in the platform console: /ops/credits\n"
    ),
}
# --- end #709

# --- #675 tally read-back (ADR 0733)
TALLY.update(
    {
        "ledger_renamed": "Tally ledger {old} was renamed {new}; vouchers now post to {new}",
        "ledger_matched": "Linked to the Tally ledger {name}",
        "stock_item_renamed": "Tally stock item {old} was renamed {new}",
        "stock_item_matched": "Linked to the Tally stock item {name}",
        "review_opened": "Tally name {name} needs a decision",
        "review_resolved": "Tally name {name} reviewed: {action}",
        "review_not_found": "Tally review not found.",
        "review_closed": "This review was already settled.",
        "party_already_linked": "That party already has a Tally ledger.",
        "product_already_linked": "That product already has a Tally stock item.",
        "tally_name_unknown": "That name isn't in the latest list read from Tally.",
        "resolve_target_required": "Say which record to link, or choose to ignore this name.",
        "product_not_found": "Choose a product from this workspace.",
        "ledger_already_linked": "That Tally ledger already belongs to another party.",
        "stock_item_already_linked": "That Tally stock item already belongs to another product.",
    }
)
# --- end #675

# --- #35 holiday overrides
HOLIDAY_OVERRIDES: Final[dict[str, str]] = {
    "not_found": "Holiday change not found.",
    "country_unknown": "{country} is not a country code we know.",
    "subdivision_unknown": "{country} has no region called {subdivision} in its calendar.",
    "exists": "{day} already has a holiday change for {country}. Remove it first.",
    "added": "Added a holiday on {day} for {country}",
    "removed": "Made {day} a working day for {country}",
    "archived": "Removed the holiday change on {day} for {country}",
}
# --- end #35


# --- #322 claim evidence
CLAIMS.update(
    {
        "document_not_found": "We couldn't find that document in this workspace.",
        "evidence_not_found": "We couldn't find that evidence on this claim.",
        "evidence_file_or_document": "Send either a file or an existing document, not both and "
        "not neither.",
        "evidence_duplicate": "That document is already attached to this claim.",
        "survey_report_unknown": "The survey report must be one of this claim's evidence files.",
        "evidence_added": "{kind} added: {name}",
        "evidence_removed": "Evidence removed: {name}",
        "evidence_added_audit": "Evidence {name} added to claim {ref}",
        "evidence_removed_audit": "Evidence {name} removed from claim {ref}",
        "former_member": "Former member",
        "document_not_current": "That document has a newer version; attach the current one.",
    }
)
CLAIM_EVIDENCE_KIND_LABELS: Final[dict[str, str]] = {
    "photo": "Photo",
    "survey_report": "Survey report",
    "lab_report": "Lab report",
    "invoice": "Invoice",
    "packing_list": "Packing list",
    "bill_of_lading": "Bill of lading",
    "delivery_receipt": "Delivery receipt",
    "correspondence": "Correspondence",
    "credit_note": "Credit note",
    "other": "Other",
}
CLAIM_EVENTS.update(
    {
        "claim.evidence_added": "Claim evidence added",
        "claim.evidence_removed": "Claim evidence removed",
    }
)
# --- end #322


# --- #264 report schedules (RPT-15, ADR 0393)
ACTION_LABELS.update(
    {"approve_report_schedule": "Approve a scheduled report to outside recipients"}
)
REPORT_SCHEDULES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that report schedule.",
    "unknown_report": "The report {report} isn't available in this workspace.",
    "dashboard_not_found": "We couldn't find that dashboard.",
    "target_not_readable": "You can't schedule {target}: you can't open it.",
    "saved_view_mismatch": "The saved view isn't a view of the {report} report.",
    "format_not_supported": "A dashboard can be sent as Excel or PDF, not CSV.",
    "cadence_invalid": "Check the schedule's timing: {problem}",
    "recipient_not_member": "One recipient isn't an active member of this workspace.",
    "recipient_needs_address": "Give each recipient a member or an email address.",
    "duplicate_recipient": "{email} is listed twice.",
    "change_not_allowed": "Only the person who made this schedule, or a workspace admin, can change it.",
    "schedule_rejected": (
        "This schedule's outside recipients were rejected. Change them to ask for approval again."
    ),
    "not_active": "Only an active schedule can be paused.",
    "not_paused": "Only a paused schedule can be resumed.",
    "not_archived": "This schedule isn't archived.",
    "schedule_changed": (
        "This schedule changed after the approval was asked for. Decide its newer approval instead."
    ),
    "approval_summary": "Email {target} {cadence} to {emails}",
    "approval_trigger": "{name} scheduled {target} to be emailed {cadence}.",
    "approval_reasoning": (
        "Outside recipients: {emails}. Format: {format}. Once approved, every run of this "
        "schedule goes to these addresses with no new approval, until its report, format, "
        "outside recipients, subject or message change."
    ),
    "approval_if_approved": (
        "The schedule becomes active and the report is emailed on its schedule to the "
        "recipients listed."
    ),
    "superseded": "The schedule changed; a new approval was asked for.",
    "no_longer_needed": "The schedule no longer has outside recipients.",
    "target_report": "the {report} report",
    "target_dashboard": "the {dashboard} dashboard",
    "target_dashboard_other": "another member's personal dashboard",
    "cadence_daily": "daily at {time} ({timezone})",
    "cadence_weekly": "every {days} at {time} ({timezone})",
    "cadence_monthly": "monthly on day {day} at {time} ({timezone})",
    "cadence_month_end": "monthly on the last day at {time} ({timezone})",
    "audit_created": "Added report schedule {name}",
    "audit_updated": "Updated report schedule {name}",
    "audit_paused": "Paused report schedule {name}",
    "audit_resumed": "Resumed report schedule {name}",
    "audit_archived": "Archived report schedule {name}",
    "audit_restored": "Restored report schedule {name}",
    "audit_approved": "Approved outside recipients of report schedule {name}",
    "audit_rejected": "Rejected outside recipients of report schedule {name}",
}
REPORT_SCHEDULE_WEEKDAYS: Final[dict[int, str]] = {
    1: "Mon",
    2: "Tue",
    3: "Wed",
    4: "Thu",
    5: "Fri",
    6: "Sat",
    7: "Sun",
}
EVENT_LINES.update(
    {
        "report_schedule.created": "Report schedule added",
        "report_schedule.updated": "Report schedule changed",
        "report_schedule.paused": "Report schedule paused",
        "report_schedule.resumed": "Report schedule resumed",
        "report_schedule.archived": "Report schedule archived",
        "report_schedule.restored": "Report schedule restored",
        "report_schedule.approved": "Report schedule's outside recipients approved",
        "report_schedule.rejected": "Report schedule's outside recipients rejected",
    }
)
SUBJECT_LABELS.update({"report_schedule": "Report schedule"})
# --- end #264

# --- #716 platform AI override (ADR 0706)
AI_FEATURE_ERRORS["platform_override"] = (
    "{name} is turned off for this workspace by EximFlow. {manual} Contact us to turn it back on."
)
AI_FEATURE_REASONS["platform_override"] = "Off: turned off by EximFlow"
AI_OVERRIDE: Final[dict[str, str]] = {
    "audit_set": "EximFlow turned AI, or some AI features, off for this workspace",
    "audit_cleared": "EximFlow removed its AI override for this workspace",
}
EVENT_LINES["workspace.ai_override_changed"] = "EximFlow changed this workspace's AI settings"
SUBJECT_LABELS["ai_override"] = "AI override"
# --- end #716


# --- #652 owner dashboard pipeline
PIPELINE_STAGE_LABELS: Final[dict[str, str]] = {
    "quoted": "Quoted",
    "ordered": "Ordered",
    "in_production": "In production",
    "ready_to_ship": "Ready to ship",
    "on_the_water": "On the water",
}
# --- end #652


# --- #668 alert kinds
ALERT_FEED.update(
    {
        "ebrc_missing": {
            "title": "Realisation certificate missing for {ref}",
            "message": "{amount} realised on {date} · no certificate filed yet",
        },
        "lc_shipment_date_near": {
            "title": "LC {lc} must ship by {date}",
            "message": "Nothing shipped yet · {when}",
        },
        "lc_presentation_closing": {
            "title": "Present documents under LC {lc} by {date}",
            "message": "Shipped on board {shipped} · {period}-day window · {when}",
        },
        "lc_amendment_pending": {
            "title": "LC {lc} amendment {number} needs your decision",
            "message": "Received {arrived} · accept or reject it",
        },
        "forward_cover_maturing": {
            "title": "Forward {ref} matures on {date}",
            "message": "{amount} still unused · {when}",
        },
        "incentive_not_credited": {
            "title": "{programme} for {shipment}: {amount} not credited",
            "message": "{state}",
        },
    }
)


# --- #182 portal session (ADR 0410 §5)
PORTAL: Final[dict[str, str]] = {
    "sign_in_required": "Sign in to the portal to continue.",
    # One neutral message for every refused portal sign-in (ADR 0410 §5).
    "not_invited": "This sign-in has no portal access. Ask your contact for an invitation.",
    "access_suspended": "Your portal access is paused. Ask your contact to restore it.",
    "workspace_required": "Choose which company's portal to open.",
    "workspace_suspended": "This workspace is suspended.",
    "sign_in_unavailable": "We couldn't confirm your sign-in just now. Try again in a minute.",
    "activated": "{name} signed in to the portal for the first time",
}
EVENT_LINES.update({"external_user.activated": "Outside person signed in to the portal"})
# --- end #182


# --- #179 AI twins base: compliance assistance, AI suggestions, the twins' document types
AI_FEATURE_NAMES.update({"compliance_assist": "Compliance suggestions"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "compliance_assist": (
            "Suggests HS and export-control codes and explains possible screening matches, each "
            "with its evidence. A person accepts or dismisses every suggestion: AI never clears a "
            "match or decides a code."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {
        "compliance_assist": "Choose the code and review each screening match yourself.",
    }
)
AI_SUGGESTIONS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that suggestion.",
    "evidence_required": "A suggestion needs evidence: what it was read from.",
    "evidence_invalid": (
        "Each piece of evidence needs its source and a quote or a place in it (page, field...)."
    ),
    "subject_unknown": "We can't attach suggestions to a {subject_type}.",
    "confidence_invalid": "Confidence must be between 0 and 1.",
    "already_decided": "This suggestion was already {status}.",
    "no_applier": (
        "Suggestions on a {subject_type} can't be applied here yet. Make the change on the "
        "record itself, then dismiss the suggestion."
    ),
    "accepted": "Accepted a suggestion on {subject_type} {field}",
    "dismissed": "Dismissed a suggestion on {subject_type} {field}",
}
AI_SUGGESTION_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Waiting for a person",
    "accepted": "Accepted",
    "dismissed": "Dismissed",
    "superseded": "Replaced by a newer suggestion",
}
DOCUMENT_TYPES.update(
    {
        "SPEC": "Product specification",
        "PRODUCT_CERT": "Product certificate",
        "KYC_ID": "Identity document (KYC)",
        "KYC_REGISTRATION": "Company registration document (KYC)",
        "KYC_ADDRESS": "Proof of address (KYC)",
        "SUPPLIER_BILL": "Supplier's bill for goods",
        "VENDOR_BILL": "Service bill (forwarder, broker)",
        "DEAL_CONFIRMATION": "FX deal confirmation",
        "GUARANTEE": "Bank guarantee",
        "INSURER_LIMIT": "Credit insurer's limit decision",
        "BANK_DISCREPANCY": "Bank discrepancy notice",
        "BOE_IN": "Bill of entry (India)",
        "CUSTOMS_DRAFT_IN": "Draft shipping bill / checklist (India)",
        "PROCEEDS_CERT_IN": "Export proceeds certificate (India: e-BRC / FIRA)",
        "BOE_AE": "Bill of entry (UAE)",
        "CUSTOMS_DRAFT_AE": "Draft customs declaration (UAE)",
        "CUSTOMS_DRAFT_EU": "Draft customs declaration (EU)",
    }
)
# --- end #179


# --- #291 rrq letter (ADR 0375)
DOCUMENT_TYPES.update({"REALISATION_REQUEST": "Letter to the bank: realisation request"})
REALISATION_REQUESTS.update(
    {
        "letter_missing": "Draft the letter to the bank first.",
        "letter_not_final": "Finalise the letter to the bank before sending it.",
        "request_not_draft": "Only a draft request can be sent; this one is {status}.",
        "bank_party_role": "{name} is not a bank. Pick a party with the bank role.",
        "bank_party_not_found": "The bank isn't in this workspace.",
        "send_summary": "Send the letter for request {ref} to {bank}",
        "send_trigger": "A team member asked to send the letter for realisation request {ref} to the bank.",
        "send_reasoning": "The letter was drafted from the request and finalised by a person.",
        "send_if_approved": "The letter goes by email to the contacts you picked at {bank}; the request becomes sent.",
        "send_subject": "{kind} request {ref}",
        "send_body": (
            "Please find attached our letter {number} regarding {kind} request {ref}."
            " We look forward to your reply."
        ),
        "letter_wrong_subject": (
            "The letter to the bank is drafted from a realisation request, and only from one."
        ),
        "letter_use_letter_route": (
            "Draft the letter to the bank from the request: POST"
            " /realisation-requests/{realisation_request_id}/letter."
        ),
        "send_in_progress": (
            "The letter for this request is already approved and on its way to the bank."
        ),
        "letter_drafted": "Drafted the letter to the bank for request {ref}",
        "letter_sent": "Letter to the bank for request {ref} was sent",
        "letter_subject_extension": "Request for extension of the realisation period",
        "letter_subject_write_off": "Request for write-off of unrealised export proceeds",
        "letter_subject_reduction": "Request for reduction in value of export proceeds",
    }
)
REALISATION_REQUEST_EVENTS.update(
    {
        "realisation_request.letter_drafted": "Letter to the bank drafted",
        "realisation_request.send_proposed": "Letter to the bank proposed for sending",
    }
)
# --- end #291 rrq letter


# --- #647 checklist check (ADR 0720)
CUSTOMS.update(
    {
        "checklist_reading": (
            "This checklist is still being read. Compare it once the reading has finished."
        ),
        "finding_not_found": "That difference isn't part of this checklist version.",
        "finding_not_decidable": (
            "Only differences (blocking or worth a check) take a decision; this field agrees or "
            "has nothing to compare."
        ),
        "checklist_blocking_differences": (
            "{count} blocking difference(s) are still open. Decide each one (the broker is right, "
            "or not important) or return the checklist to the broker."
        ),
        "checklist_compared": (
            "{ref}: customs checklist version {version} compared with our records: "
            "{blocking} blocking, {check} worth a check"
        ),
        "finding_decided": "{ref}: checklist version {version}, {field}: {decision}",
        "line_item": "Item {n}",
        "line_item_field": "Item {n}: {field}",
        "checklist_row": "Checklist item {n} (not in our records)",
    }
)
CUSTOMS_CHECK_DECISIONS: Final[dict[str, str]] = {
    "ask_broker": "ask the broker to correct it",
    "broker_right": "the broker is right",
    "dismissed": "not important",
}
CUSTOMS_CHECK_FIELDS: Final[dict[str, str]] = {
    "invoice.number": "Invoice number",
    "invoice.date": "Invoice date",
    "invoice.currency": "Invoice currency",
    "invoice.amount": "Invoice value",
    "incoterm": "Incoterm",
    "buyer.name": "Buyer",
    "transport.pol": "Port of loading",
    "transport.pod": "Port of discharge",
    "goods.destination_country": "Country of destination",
    "goods.hs_code": "HS code",
    "goods.packages_count": "Packages",
    "goods.net_weight_kg": "Net weight (kg)",
    "goods.gross_weight_kg": "Gross weight (kg)",
    "goods.marks": "Marks and numbers",
    "customs.exchange_rate": "Exchange rate",
    "customs.value": "Declared value (FOB)",
    "shipper.customs_id": "IEC",
    "shipper.tax_id": "GSTIN",
    "shipper.bank_code": "AD code",
    "customs.export_tax_basis": "IGST basis (LUT)",
    "customs.duty_remission_claimed": "RoDTEP declared",
    "customs.exporter_declaration": "Exporter's declaration",
    "line.hs_code": "HS code",
    "line.quantity": "Quantity",
    "line.amount": "Value",
    "line": "Item",
}
# --- end #647


# --- #107 AI highlights on a report: the AI run's one-line summary
AI_RUN_TASK_SUMMARIES["report_summary"] = "Wrote highlights for a report"
# --- end #107


# --- #682 onboarding import API: errors, audit lines and activity lines (IMX-05)
ONBOARDING_IMPORT.update(
    {
        "closed": "This import is closed. Start a new import to add more files.",
        "reading": "Some files are still being read. Close the import when they are done.",
        "too_many_files": (
            "An import holds at most {limit} files. This one has {existing}; start a new import "
            "for the rest."
        ),
        "too_many_files_per_request": "Upload at most {limit} files at a time.",
        "no_files": "Choose at least one file to upload.",
        "empty_file": "These files are empty: {names}. Choose files with content.",
        "file_not_found": "This file isn't part of the import.",
        "file_not_stored": "This file wasn't kept, so it can't be downloaded.",
        "audit.created": "Started an import from old documents: {name}",
        "audit.files_added": "Added {count} files to the import ({queued} to read)",
        "audit.file_read": "Read {filename}: {status}",
        "audit.consolidated": "Prepared the proposals of the import for review",
        "audit.closed": "Closed the import",
        "default_name": "Import from old documents",
    }
)
EVENT_LINES.update(
    {
        "onboarding_import.created": "Import from old documents started",
        "onboarding_import.files_added": "Files added to the import: {queued} to read",
        "onboarding_import.file_read": "File of the import read: {status}",
        "onboarding_import.ready": "Import ready to review: {proposed} proposals",
        "onboarding_import.closed": "Import from old documents closed",
    }
)
SUBJECT_LABELS.setdefault("onboarding_import", "Import from old documents")
# --- end #682


# --- #674 component demand (ADR 0731)
DEMAND: Final[dict[str, str]] = {
    "not_found": "We couldn't find that component demand.",
    "sales_order_not_found": "We couldn't find that sales order.",
    "demand_not_found": "We couldn't find some of the component demand on this order. Reload.",
    "demand_not_open": (
        "Sales order {ref} is no longer confirmed or partly shipped, so its demand can't be"
        " ordered."
    ),
    "share_exceeds_open": (
        "Line {line_no}: {quantity} {unit} is more than the {open} {unit} still open on {ref}."
    ),
    "share_product_mismatch": (
        "Line {line_no}: this demand is for another component than the line's product."
    ),
    "shares_exceed_line": "Line {line_no}: the shares add up to more than the line's quantity.",
    "demand_mixed_entities": (
        "This demand comes from sales orders of different legal entities."
        " Raise one purchase order per entity."
    ),
    "demand_repeated": "The same demand is listed more than once. Give each demand one share.",
    "line_unit_not_component_unit": (
        "Line {line_no}: order {sku} in {unit}, the unit it is kept in."
    ),
    "demand_not_flagged": "This demand doesn't need a review.",
    "audit_linked": "Purchase order {ref} serves {shares} component demand rows",
    "audit_reviewed": "Component demand for {sku} on sales order {ref} reviewed",
}
EVENT_LINES["purchase_order.demand_linked"] = "Purchase order linked to component demand"
EVENT_LINES["component_demand.reviewed"] = "Component demand reviewed"
# --- end #674

# --- #687 onboarding reading
AI_RUN_TASK_SUMMARIES["onboarding_read"] = "Read an old document into proposed records"
AI_RUN_TASK_SUMMARIES["onboarding_read_vision"] = (
    "Read a scanned old document into proposed records"
)
# --- end #687

# --- #689 onboarding consolidation
ONBOARDING_IMPORT.update(
    {
        "issue.required": "{label} is required.",
        "issue.registration_invalid": (
            "This number doesn't match any registration type of this country."
        ),
        "issue.registration_type_invalid": "This number isn't valid for the registration type.",
        "issue.registration_type_unclear": (
            "This number fits more than one registration type ({candidates}). Choose the type."
        ),
        "issue.registration_valid_to_required": (
            "{name} lapses, so it needs the date it is valid until."
        ),
        "issue.date_invalid": "Enter the date as YYYY-MM-DD.",
        "issue.duplicate_registration": "Already on file as {name}.",
        "issue.duplicate_bank_account": "An account with the same number is already on file.",
        "issue.template_invalid": "This number format isn't valid.",
        "issue.reset_invalid": "Choose never, calendar year or fiscal year.",
        "issue.next_value_invalid": "The next number must be 1 or more.",
        "issue.sku_generated": "No SKU was printed, so one was made from the name. Check it.",
        "issue.from_document_terms": "Taken from the terms printed on the documents. Check it.",
        "issue.type_code_inferred": "The registration type was worked out from the number. Check it.",
    }
)
# --- end #689

# --- #690 onboarding review: proposals edited, accepted, linked or rejected (IMX-05)
ONBOARDING_REVIEW: Final[dict[str, str]] = {
    "proposal_not_found": "This proposed record isn't part of the import.",
    "closed": "This import is closed. Its proposals can't be changed any more.",
    "proposal_decided": "This proposed record was already {status}. It can't be changed.",
    "kind_forbidden": "You don't have permission to add {kind}.",
    "field_unknown": "{field} isn't a field of a proposed {kind}.",
    "value_too_long": "{field} can be at most {limit} characters.",
    "proposal_invalid_one": "Fix 1 field before accepting: {messages}",
    "proposal_invalid_many": "Fix {count} fields before accepting: {messages}",
    "field_missing": "{label} is missing.",
    "field_invalid": "{label}: {detail}",
    "series_unknown": "{value} isn't a numbering series.",
    "ids_unique": "Each proposal can be listed only once.",
    "duplicate_not_found": (
        "The existing record this matches isn't available any more. Accept it as a new record "
        "or reject it."
    ),
    "audit.edited": "Changed a proposed {kind}: {fields}",
    "audit.accepted": "Accepted a proposed {kind}",
    "audit.linked": "Linked a proposed {kind} to the existing record",
    "audit.rejected": "Rejected a proposed {kind}",
    "status.created": "accepted",
    "status.linked": "linked to an existing record",
    "status.rejected": "rejected",
}
ONBOARDING_PROPOSAL_KINDS: Final[dict[str, str]] = {
    "party": "party",
    "product": "product",
    "company_registration": "registration",
    "company_bank_account": "bank account",
    "numbering_series": "numbering series",
}
# Proposal fields that aren't spreadsheet import fields (those use `IMPORT_FIELD_LABELS`).
ONBOARDING_PROPOSAL_FIELD_LABELS: Final[dict[str, str]] = {
    "default_incoterm": "Default Incoterm",
    "default_incoterm_place": "Default Incoterm place",
    "type_code": "Registration type",
    "number": "Number",
    "country": "Country",
    "issuer": "Issued by",
    "valid_to": "Valid until",
    "label": "Account label",
    "currency": "Currency",
    "account_holder": "Account holder",
    "bank_name": "Bank name",
    "bank_address": "Bank address",
    "account_number": "Account number",
    "iban": "IBAN",
    "swift_bic": "SWIFT/BIC",
    "routing_code": "Routing code",
    "routing_type": "Routing code type",
    "ad_code": "AD code",
    "key": "Series",
    "template": "Number format",
    "reset": "Restarts",
    "next_value": "Next number",
}
EVENT_LINES.update(
    {
        "onboarding_proposal.edited": "Proposed record changed: {fields}",
        "onboarding_proposal.accepted": "Proposed {kind} accepted",
        "onboarding_proposal.linked": "Proposed {kind} linked to an existing record",
        "onboarding_proposal.rejected": "Proposed {kind} rejected",
    }
)
SUBJECT_LABELS.setdefault("onboarding_proposal", "Proposed record")
# --- end #690


# --- #223 margin (ADR 0371 "Profit")
MARGIN_LINE_LABELS: Final[dict[str, str]] = {
    "revenue": "Revenue",
    "product_cost": "Goods",
    "freight": "Freight",
    "customs_broker": "Customs broker",
    "inland": "Inland transport",
    "insurance": "Insurance premium",
    "inspection": "Inspection",
    "bank_charges": "Bank charges",
    "fx": "Exchange gain or loss",
    "incentives": "Export incentives",
    "other": "Other costs",
}
MARGIN_PROVISIONAL_REASONS: Final[dict[str, str]] = {
    "money_track_open": "The money for this shipment is not fully received yet.",
    "invoice_unpaid": "An invoice is unpaid or only partly paid.",
    "incentive_not_credited": "An export incentive is claimed but not credited yet.",
    "actual_missing": "A costed category has no bill yet.",
}
# --- end #223

# --- #685 REX statements on origin (ADR 0713)
ORIGIN_CERTIFICATES.update(
    {
        "rex_number_required": (
            "Add the company's REX number (company setup) before making a statement on origin."
        ),
        "origin_criterion_required": (
            "Line {line_no} needs its origin criterion: a statement on origin states one for"
            " every line."
        ),
    }
)
# --- end #685

# --- #686 origin criteria per line (ADR 0713 "Draft print and criteria")
ORIGIN_CERTIFICATES["origin_criterion_unknown"] = (
    "Line {line_no}: '{criterion}' isn't an origin criterion of this form. Choose one of:"
    " {allowed}."
)
# --- end #686


# --- #700 Purser answer language
PURSER["answer_language_unsupported"] = "Purser can't answer in that language yet."
# --- end #700

# --- #681 reissue (ADR 0711)
REISSUE: Final[dict[str, str]] = {
    "not_issued": "Only an issued document can be reissued. Finalise this one first.",
    "superseded": "A newer version of this document exists. Reissue that one instead.",
    "not_supported": "{name} can't be reissued here. Draft it again from its own screen.",
    "unchanged": "Nothing differs from the issued document, so there is no new version to draft.",
    "nothing_out_of_date": "None of the documents in this set is out of date.",
    "audit": "Reissued {name} from today's data (was out of date: {was_out_of_date})",
    "set_audit": "Reissued {count} out-of-date documents in {name}",
}
EVENT_LINES["document.reissued"] = "Document {document_type_code} reissued from today's data"
# --- end #681 reissue

# --- #632 Purser quotation handler
OUTBOX_ERRORS.update(
    {
        "quotation_entity_out_of_scope": (
            "Not done: the person who approved this can no longer work in this company's records."
        ),
        "quotation_draft_invalid": (
            "Not done: the drafted quotation can't be created as it stands. Create it in Sales → "
            "Quotations."
        ),
    }
)
PURSER["quotation_from_approval"] = (
    "Drafted with Purser and approved by {name}. Prices from: {refs}."
)
# --- end #632

# --- #680 CB_AUTH and AD_LETTER (ADR 0710)
COMPOSE_PACK_LETTERS: Final[dict[str, str]] = {
    "purpose_required": "Choose what the letter is for: {purposes}.",
    "purpose_unknown": "This letter can't be drafted for '{purpose}'. Choose one of: {purposes}.",
    "purpose_not_supported": "This document has no purpose to choose; leave it out.",
    "customs_broker_required": (
        "Add the shipment's customs broker first: the letter of authority is addressed to it."
    ),
    "shipping_bill_required": (
        "Record the shipment's shipping bill number first: the letter quotes it."
    ),
    "no_remittance_allocated": (
        "Map an inward remittance to this shipment first: the letter lists the remittances."
    ),
}
DOCUMENT_TYPES.update(
    {
        "CB_AUTH": "Letter of authority to the customs broker",
        "AD_LETTER": "Letter to the AD bank",
    }
)
# --- end #680
