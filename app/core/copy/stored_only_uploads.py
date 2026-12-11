"""#812 stored-only upload types (HEIC, DOCX, XLSX, MSG, EML)."""

from __future__ import annotations

from app.core.copy.base import DOCUMENTS

DOCUMENTS.update(
    {
        "unsupported_upload_type": (
            "Upload a PDF, an image (PNG, JPEG, TIFF or HEIC), a Word or Excel file "
            "(.docx, .xlsx) or an email (.msg, .eml)."
        ),
        "no_preview": (
            "Stored as uploaded: there's no page preview for this type of file. "
            "Download it to open it."
        ),
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
