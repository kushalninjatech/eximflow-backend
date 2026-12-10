"""#308 cases

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import MATCHED_ON_LABELS, SUBJECT_LABELS, TIMER_KIND_LABELS

CASES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that case.",
    "party_not_found": "We couldn't find that party in this workspace.",
    "owner_not_found": "The owner must be an active member of this workspace.",
    "owner_cannot_write": "The owner gets the case's deadline alert, so choose someone who can "
    "edit cases.",
    "resolution_note_required": "Say how the case was resolved before you resolve it.",
    "transition_not_allowed": "A case can't move from {status} to {to}.",
    "link_subject_not_found": "We couldn't find that {kind} in this workspace.",
    "link_not_found": "We couldn't find that link on this case.",
    "thread_already_has_case": "This conversation already has a case.",
    "no_party": "Link this conversation to a customer or supplier before opening a case.",
    "thread_link_fixed": "The conversation a case was opened from stays linked to it.",
    "case_closed": "This case is closed. Reopen it to change it.",
    "no_subject": "Case from the inbox",
    "created": "Case {ref} opened: {subject}",
    "updated": "Case {ref} changed",
    "status_changed": "Case {ref} moved from {status} to {to}",
    "link_added": "Case {ref}: linked a {kind}",
    "link_removed": "Case {ref}: unlinked a {kind}",
    "settings_changed": "Case response targets changed",
    "overdue_what": "“{subject}” is past its response target",
    "overdue_when": "(due {date})",
    "overdue_detail": "Case {ref} was due for a response by {date} and is still open.",
}
CASE_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "waiting_on_party": "Waiting on the other party",
    "waiting_on_us": "Waiting on us",
    "resolved": "Resolved",
    "closed": "Closed",
    "reopened": "Reopened",
}
CASE_EVENTS: Final[dict[str, str]] = {
    "case.created": "Case opened",
    "case.updated": "Case changed",
    "case.status_changed": "Case status changed",
    "case.link_added": "Record linked to a case",
    "case.link_removed": "Record unlinked from a case",
    "case.overdue": "Case past its response target",
    "case_settings.changed": "Case response targets changed",
}
SUBJECT_LABELS.update({"case": "Case"})
MATCHED_ON_LABELS.update({"subject": "Subject"})
TIMER_KIND_LABELS.update({"case.overdue": "a case's response target passing"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
