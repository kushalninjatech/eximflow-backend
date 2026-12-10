"""#864 IGST refund pre-check: tax returns read back and checked against the refund claims."""

from __future__ import annotations

from typing import Final

TAX_RETURNS: Final[dict[str, str]] = {
    "tax_return_kind_unknown": "There's no tax return of that kind for this workspace.",
    "tax_return_format": (
        "{name} is read from the {format} file downloaded from the tax portal (for GSTR-1, the "
        "JSON from the GST portal). Upload that file."
    ),
    "tax_return_too_large": "The file is larger than {limit_mb} MB.",
    "tax_return_unreadable": "We couldn't read this file: {detail}",
    "tax_return_tax_id_unknown": (
        "No company in this workspace holds the {type} {tax_id}. Add it under registrations first."
    ),
    "tax_return_tax_id_ambiguous": (
        "More than one company in this workspace holds the {type} {tax_id}, so we can't tell "
        "whose return this is."
    ),
    "upload_conflict": (
        "Someone uploaded this return for the same period at the same moment. Check the uploads "
        "and upload again if you need to."
    ),
    "upload_not_found": "We couldn't find that tax return upload.",
    "reason_empty": "the file is empty",
    "reason_unreadable": "it isn't in this return's format",
    "uploaded": "{name} for {period} uploaded (version {version}, {count} export lines)",
}
TAX_RETURN_EVENTS: Final[dict[str, str]] = {
    "tax_return.uploaded": "Tax return uploaded",
}

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
