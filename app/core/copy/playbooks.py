"""#185 playbooks

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS

PLAYBOOKS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that playbook.",
    "name_taken": "A playbook called “{name}” already exists. Pick another name.",
    "name_taken_race": "A playbook with that name already exists. Pick another name.",
    "archived": "This playbook is archived. Create a new one instead.",
    "assignee_not_member": "A step's assignee must be an active member of this workspace.",
    "step_id_repeated": "Each step can appear once in the list.",
    "created": "Added playbook {name}",
    "updated": "Updated playbook {name}",
    "archived_summary": "Archived playbook {name}",
}
PLAYBOOK_EVENTS: Final[dict[str, str]] = {
    "playbook.created": "Playbook added",
    "playbook.updated": "Playbook changed",
    "playbook.archived": "Playbook archived",
}
SUBJECT_LABELS.update({"playbook": "Playbook"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
