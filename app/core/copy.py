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
        *VALIDATION_MESSAGES.values(),
        *FIELD_GROUPS.values(),
        *DOCUMENTS.values(),
    ]
