"""#173 external users

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

EXTERNAL_USERS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that outside person.",
    "party_not_found": "Choose a company from your parties.",
    "exists": "{email} already has portal access in this workspace.",
    "exists_race": "That address already has portal access in this workspace.",
    "party_role_mismatch": "{party} isn't marked as a {role}. Add that role to the party first.",
    "access_record_not_found": (
        "Some of the chosen records aren't {party}'s, or can't be shared with a {kind}."
    ),
    "not_invited": "Only someone who hasn't signed in yet can be sent the invitation again.",
    "invited": "Invited {name} ({email}) to the portal",
    "invite_resent": "Sent the portal invitation to {email} again",
    "updated": "Updated portal access for {name}",
    "archived": "Removed portal access for {name}",
    "invite_withdrawn": "Withdrew the portal invitation to {email}",
    "invite_sending": "The portal invitation is being sent right now. Try again in a moment.",
    "someone": "Someone",
}
EXTERNAL_USER_KIND_LABELS: Final[dict[str, str]] = {
    "cha": "customs broker",
    "forwarder": "freight forwarder",
    "buyer": "buyer",
    "supplier": "supplier",
}
EXTERNAL_USER_ROLE_LABELS: Final[dict[str, str]] = {
    "customs_broker": "customs broker",
    "freight_forwarder": "freight forwarder",
    "customer": "customer",
    "supplier": "supplier",
}
EVENT_LINES.update(
    {
        "external_user.invited": "Outside person invited to the portal",
        "external_user.updated": "Outside person's portal access changed",
        "external_user.archived": "Outside person's portal access removed",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
