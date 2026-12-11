"""#662 template from a sample."""

from __future__ import annotations

from typing import Final

from app.core.copy.ai_runs_api import AI_RUN_TASK_SUMMARIES

AI_RUN_TASK_SUMMARIES["template_from_sample"] = "Drafted a template from a sample"

TEMPLATE_SAMPLES: Final[dict[str, str]] = {
    "document_not_found": "The sample document was not found.",
    "document_not_ready": "The sample is still being prepared. Try again in a moment.",
    "sample_format_unsupported": (
        "This file type can't be used as a sample. Upload a PDF, a scan or photo (PNG, JPEG, "
        "TIFF), a Word file (.docx) or an Excel file (.xlsx)."
    ),
    "sample_too_long": (
        "The sample is too long: use a sample of at most {pages} pages, or a shorter file."
    ),
    "draft_failed": (
        "We couldn't draft a template from your sample. Try a clearer sample, or build the "
        "template in the designer."
    ),
    "draft_refused": (
        "We couldn't draft a template from your sample that prints every value this document "
        "must show: {reason} Build the template in the designer instead."
    ),
    "draft_deferred": "Drafting from a sample is busy right now. Try again in a minute.",
    "run_not_found": "That template draft was not found.",
    "default_name": "From sample: {filename}",
}


# Same wrapping as every copy module (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
