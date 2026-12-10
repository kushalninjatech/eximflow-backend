"""#663 onboarding import (ADR 0724): the AI switch and why a file needs a person

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import AI_FEATURE_DESCRIPTIONS, AI_FEATURE_MANUAL, AI_FEATURE_NAMES

AI_FEATURE_NAMES.update({"onboarding_import": "Read old documents into your setup"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "onboarding_import": (
            "Reads invoices, packing lists and other old documents you upload and proposes "
            "buyers, suppliers, products and settings for you to accept."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {
        "onboarding_import": (
            "Import spreadsheets in Settings › Import, or add records by hand."  # noqa: RUF001
        ),
    }
)
ONBOARDING_IMPORT: Final[dict[str, str]] = {
    "not_found": "This import doesn't exist.",
    "file_reason.ai_off": (
        "Reading documents with AI is off. Import a spreadsheet or add these records by hand."
    ),
    "file_reason.budget_reached": (
        "This import reached its AI budget, so this file wasn't read. Add its records by hand."
    ),
    "file_reason.no_text": "We couldn't find any text in this file. Add its records by hand.",
    "file_reason.render_failed": "We couldn't open the pages of this file. Try another copy.",
    "file_reason.too_large": "This file is too large to read. Split it or upload a smaller copy.",
    "file_reason.too_many_pages": (
        "This file has too many pages to read. Upload the pages you need as a separate file."
    ),
    "file_reason.unsupported_type": (
        "We can't read this type of file. Upload a PDF, an image, a spreadsheet or a Tally export."
    ),
    "file_reason.virus_found": "This file looks unsafe, so it wasn't opened.",
    "file_reason.empty": "This file is empty.",
    "file_reason.spreadsheet_kind_unclear": (
        "We couldn't tell what this spreadsheet lists. Open it in Import and choose what it holds."
    ),
    "file_reason.spreadsheet_unreadable": (
        "We couldn't read this spreadsheet. Save it as .xlsx or .csv and upload it again."
    ),
    "file_reason.tally_unreadable": (
        "We couldn't read this Tally export. Export the masters as XML and upload them again."
    ),
    "file_reason.read_failed": "Something went wrong while reading this file. Try again later.",
    "file_reason.not_supported_yet": (
        "We can't read this kind of file yet. Add its records by hand or import a spreadsheet."
    ),
}
