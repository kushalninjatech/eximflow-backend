"""#693 Draft with AI: the registration and company_profile kinds."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_registration"] = "Company registration"
AI_DRAFTS["kind_company_profile"] = "Company profile"
AI_DRAFTS["source_document_record"] = "Document {filename}"
AI_DRAFT_FIELDS["type_code"] = "Registration type"
AI_DRAFT_FIELDS["number"] = "Registration number"
AI_DRAFT_FIELDS["issuer"] = "Issued by"
AI_DRAFT_FIELDS["valid_from"] = "Valid from"
AI_DRAFT_FIELDS["valid_to"] = "Valid to"
AI_DRAFT_FIELDS["document_id"] = "Certificate"
AI_DRAFT_FIELDS["trade_name"] = "Trade name"
AI_DRAFT_FIELDS["address_line1"] = "Address line 1"
AI_DRAFT_FIELDS["address_line2"] = "Address line 2"
AI_DRAFT_FIELDS["address_city"] = "City"
AI_DRAFT_FIELDS["address_region"] = "State or region"
AI_DRAFT_FIELDS["address_postal_code"] = "Postal code"
AI_DRAFT_FIELDS["address_country"] = "Country"
AI_DRAFT_MISSING["registration_type_unknown"] = "Not a registration type for this country"
AI_DRAFT_MISSING["registration_invalid"] = "Number is not valid for this registration type"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
