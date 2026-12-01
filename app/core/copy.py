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
        *VALIDATION_MESSAGES.values(),
    ]
