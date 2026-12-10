"""#410 application-level external invitations

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import OUTBOX_KIND_LABELS

OUTBOX_KIND_LABELS.update(
    {
        "auth.external_invitation.create": "Invite an outside person",
        "auth.external_invitation.revoke": "Withdraw an outside person's invitation",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
