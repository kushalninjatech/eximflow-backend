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
    "purchase_needs_confirmed": "Confirm the sales order before ordering from suppliers.",
    "missing_price": "the price on line {n}",
    "missing_freight": "freight",
    "missing_insurance": "insurance",
    "expiry_needs_date": "Set how long the quotation is valid before sending it.",
    "validity_past": "The validity date has already passed. Choose a later date.",
}


STAGE_LABELS: Final[dict[str, str]] = {
    "planning": "Planning",
    "booking": "Booking",
    "docs": "Documents",
    "customs": "Customs",
    "at_sea": "At sea",
    "arrived": "Arrived",
    "payment": "Payment",
    "closed": "Closed",
    "on_hold": "On hold",
    "cancelled": "Cancelled",
}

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
    "shipment.stage_changed": "Stage changed",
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
    "shipment.schedule_changed": "Sailing schedule changed",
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

REMINDERS: Final[dict[str, str]] = {
    "task_title": "{label} for {ref} in {hours} h",
    "task_detail": "{label} is at {at} UTC. Make sure it is done in time.",
}


def illegal_transition(from_stage: str, to_stage: str) -> str:
    return (
        f"A shipment can't move from {STAGE_LABELS.get(from_stage, from_stage)}"
        f" to {STAGE_LABELS.get(to_stage, to_stage)}."
    )


_REQUIREMENT_LABELS: Final[dict[str, str]] = {
    "cargo_lines": "at least one cargo line",
    "confirmed_booking": "a confirmed booking",
    "reason": "a reason",
}


def requirement_label(code: str) -> str:
    if code.startswith("milestone:"):
        milestone = code.split(":", 1)[1]
        return f'the milestone "{MILESTONE_LABELS.get(milestone, milestone)}"'
    return _REQUIREMENT_LABELS.get(code, code)


def guard_failed(from_stage: str, to_stage: str, missing: tuple[str, ...]) -> str:
    needs = ", ".join(requirement_label(m) for m in missing)
    return f"To move to {STAGE_LABELS.get(to_stage, to_stage)} this shipment needs {needs}."


# ---------------------------------------------------------------- rule packs and document checks

DOCUMENT_TYPES: Final[dict[str, str]] = {
    "PI": "Proforma invoice",
    "CI": "Commercial invoice",
    "PL": "Packing list",
    "SI": "Shipping instructions",
    "VGM": "Verified gross mass declaration",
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
    "SHIPPING_ADVICE": "Shipping advice",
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
    "held": "Held for review: no automation will act on this until someone checks it",
}

INBOX: Final[dict[str, str]] = {
    "thread_not_found": "We couldn't find that conversation.",
    "message_not_found": "We couldn't find that message.",
    "body_missing": "The text of this message isn't available.",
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
}

SCAN_FINDING_LABELS: Final[dict[str, str]] = {
    "other_customer_price": "Mentions a price quoted to another customer",
    "bank_details_to_non_bank": "Contains bank details, and the recipient isn't a bank",
    "unexpected_link": "Contains a link to an unknown website",
    "injected_instructions": "Contains text that reads like instructions to the AI",
    "copied_instructions": "Copies instructions from the message it replies to",
    "first_contact": "First message to this recipient",
    "scan_blocked": "Blocked by the outbound check",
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
    "policy_updated": '{automation} now set to "{level}" for {action}',
    "message_sent": "Sent: {summary}",
    "message_failed": "Couldn't send: {summary}",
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
}

OUTBOX_ERRORS: Final[dict[str, str]] = {
    "quiet_hours": "Waiting for the recipient's working hours.",
    "rate_limited": "Waiting: many messages to this recipient recently.",
    "recipient_changed": "Not sent: the recipient's contact details changed after approval.",
    "blocked": "Not sent: the outbound check found a problem.",
    "no_handler": "Not sent: nothing can carry out this kind of action yet.",
    "rate_limiter_down": "Waiting: send limits can't be checked right now.",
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
    "stage_behind": "{ref} sailed while the shipment is still in {stage}",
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
    "sailed_before_clearance": "Record the export clearance so the shipment can move to At sea.",
    "stage_behind": "Bring the shipment's stage up to date.",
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


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *STAGE_LABELS.values(),
        *RISK_LABELS.values(),
        *CUTOFF_LABELS.values(),
        *MILESTONE_LABELS.values(),
        *CALENDAR_LABELS.values(),
        *SHIPMENT_EVENTS.values(),
        *SHIPMENT.values(),
        *RISK_REASONS.values(),
        *REMINDERS.values(),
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
        *INTEGRATIONS.values(),
        *RISK.values(),
        *INBOX.values(),
        *IMPORTS.values(),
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
    ]
