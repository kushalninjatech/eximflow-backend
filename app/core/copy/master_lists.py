"""#42 master lists (ADR 0255)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS

MASTER_LISTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that entry.",
    "code_taken": "Another {kind} in your list already uses the code {code}.",
    "code_is_standard": "{code} is a standard {kind} code. Pick a code of your own.",
    "not_for_kind": "This field doesn't apply to {kind} entries.",
    "required": "This field is required for {kind} entries.",
    "base_code": "{code} isn't a standard unit of the same kind.",
    "nearest_port": "{code} isn't a UN/LOCODE we know.",
    "country_code": "{code} isn't a country we know.",
    "created": "{kind} {code} added to your lists",
    "updated": "{kind} {code} updated",
    "archived": "{kind} {code} archived",
    "restored": "{kind} {code} restored",
}
MASTER_LIST_KIND_LABELS: Final[dict[str, str]] = {
    "unit": "Unit",
    "package_type": "Package type",
    "place": "Place",
}
SUBJECT_LABELS.update({"master_list_entry": "Master-list entry"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
