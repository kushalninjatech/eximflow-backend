"""#97 Draft with AI: the product kind and its HS code suggestion."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_product"] = "Product"
AI_DRAFTS["source_workspace_country"] = "Workspace country {country}"
AI_DRAFTS["hs_also_possible"] = "Also possible: {codes}"
AI_DRAFT_FIELDS["sku"] = "SKU"
AI_DRAFT_FIELDS["origin_country"] = "Country of origin"
AI_DRAFT_FIELDS["default_packing"] = "Default packing"
AI_DRAFT_FIELDS["technical_name"] = "Technical name"
AI_DRAFT_FIELDS["cas_number"] = "CAS number"
AI_DRAFT_FIELDS["grade"] = "Grade"
AI_DRAFT_FIELDS["customs_description"] = "Customs description"
AI_DRAFT_FIELDS["net_weight_per_unit"] = "Net weight per unit"
AI_DRAFT_FIELDS["weight_unit"] = "Weight unit"
AI_DRAFT_FIELDS["hs_code"] = "HS code"
AI_DRAFT_FIELDS["hs_country"] = "HS code country"
AI_DRAFT_MISSING["no_valid_hs_code"] = "No HS code that passes the tariff checks was suggested"
AI_DRAFT_MISSING["hs_suggest_unavailable"] = "HS code suggestions are not available right now"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
