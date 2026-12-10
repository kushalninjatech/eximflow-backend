"""#689 onboarding consolidation

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.onboarding_import import ONBOARDING_IMPORT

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
