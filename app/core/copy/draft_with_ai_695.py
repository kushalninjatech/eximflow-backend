"""#695 Draft with AI: the product_dg and party_document_requirements kinds."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_product_dg"] = "Dangerous goods data"
AI_DRAFTS["kind_party_document_requirements"] = "Buyer document requirement"
AI_DRAFTS["flash_point_converted"] = "{celsius} °C (stated as {fahrenheit} °F)"
for _key, _label in {
    "un_number": "UN number",
    "proper_shipping_name": "Proper shipping name",
    "imdg_class": "Hazard class",
    "subsidiary_risk": "Subsidiary risk",
    "packing_group": "Packing group",
    "flash_point_c": "Flash point (°C)",
    "ems": "EmS",
    "document_type_code": "Document",
    "originals": "Originals",
    "copies": "Copies",
    "legalisation": "Legalisation",
    "wording": "Wording",
    "labelling": "Labelling",
    "lead_time_days": "Lead time (days)",
    "notes": "Notes",
}.items():
    AI_DRAFT_FIELDS[_key] = _label
AI_DRAFT_MISSING["un_number_unknown"] = "Not in our dangerous-goods list: check the UN number"
AI_DRAFT_MISSING["document_type_unknown"] = "Not a document type we know"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
