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


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *DOCUMENT_TYPES.values(),
        *SOURCE_LABELS.values(),
        *FIELD_LABELS.values(),
        *RULES.values(),
        *RULE_PACKS.values(),
        *CHECKS.values(),
        *LETTERS_OF_CREDIT.values(),
    ]
