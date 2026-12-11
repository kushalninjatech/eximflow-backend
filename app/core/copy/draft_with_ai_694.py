"""#694 Draft with AI: the shipment_booking and packing_list kinds."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_shipment_booking"] = "Shipment booking"
AI_DRAFTS["kind_packing_list"] = "Packing list"
AI_DRAFTS["source_shipment_line"] = "Shipment line {no}"
AI_DRAFTS["source_shipment_booking"] = "Booking on shipment {ref}"
for _key, _label in {
    "carrier_id": "Carrier",
    "forwarder_id": "Forwarder",
    "booking_number": "Booking number",
    "booking_request_ref": "Booking request reference",
    "vessel_name": "Vessel",
    "vessel_imo": "Vessel IMO number",
    "voyage_no": "Voyage",
    "service_code": "Service",
    "etd": "ETD",
    "eta": "ETA",
    "si_cutoff": "SI cut-off",
    "vgm_cutoff": "VGM cut-off",
    "doc_cutoff": "Documents cut-off",
    "cy_cutoff": "CY cut-off",
    "dg_cutoff": "DG cut-off",
    "empty_pickup_depot": "Empty pick-up depot",
    "free_days_origin": "Free days at origin",
    "free_days_destination": "Free days at destination",
    "pack_line": "Shipment line",
    "pack_from": "First package",
    "pack_to": "Last package",
    "pack_type": "Package type",
    "pack_marks": "Marks",
    "pack_batch": "Batch",
    "pack_quantity": "Quantity per package",
    "pack_quantity_unit": "Quantity unit",
    "pack_net": "Net weight per package",
    "pack_gross": "Gross weight per package",
    "pack_weight_unit": "Weight unit",
    "pack_length": "Length",
    "pack_width": "Width",
    "pack_height": "Height",
    "pack_dimension_unit": "Dimension unit",
    "shipping_marks": "Shipping marks",
}.items():
    AI_DRAFT_FIELDS[_key] = _label
AI_DRAFT_MISSING["port_timezone_unknown"] = "The port's time zone is not known"
AI_DRAFT_MISSING["ambiguous_date"] = "The date can be read two ways"
AI_DRAFT_MISSING["no_shipment_line"] = "No line of this shipment matches"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
