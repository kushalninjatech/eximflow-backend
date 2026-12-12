"""#681 reissue (ADR 0711)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

REISSUE: Final[dict[str, str]] = {
    "not_issued": "Only an issued document can be reissued. Finalise this one first.",
    "superseded": "A newer version of this document exists. Reissue that one instead.",
    "not_supported": "{name} can't be reissued here. Draft it again from its own screen.",
    "unchanged": "Nothing differs from the issued document, so there is no new version to draft.",
    "nothing_out_of_date": "None of the documents in this set is out of date.",
    "audit": "Reissued {name} from today's data (was out of date: {was_out_of_date})",
    "set_audit": "Reissued {count} out-of-date documents in {name}",
}
EVENT_LINES["document.reissued"] = "Document {document_type_code} reissued from today's data"
