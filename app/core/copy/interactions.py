"""#319 interactions: edit, archive, follow-up task

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import EVENT_LINES, INTERACTIONS, RECORD_EVENT_LINES

INTERACTIONS.update(
    {
        "not_found": "We couldn't find that call or meeting log.",
        "not_author": "Only the person who logged this can change it.",
        "edit_window_closed": (
            "A log can only be corrected for {days} days. Add a new note to correct it now."
        ),
        "archived": "This log was removed. Nothing about it can change.",
        "next_step_at_required": "Pick a date for the next step to create a follow-up task.",
        "follow_up_title": "Follow up: {kind_label}",
        "archive_not_allowed": "Only the person who logged this, or a workspace admin, can remove it.",
    }
)
RECORD_EVENT_LINES.update(
    {
        "interaction.updated": "Edited: {kind_label}",
        "interaction.archived": "Removed: {kind_label}",
    }
)
EVENT_LINES.update(
    {
        "interaction.updated": RECORD_EVENT_LINES["interaction.updated"],
        "interaction.archived": RECORD_EVENT_LINES["interaction.archived"],
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
