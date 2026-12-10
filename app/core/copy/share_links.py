"""#214 share links

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

SHARE_LINKS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that share link.",
    "shipment_not_found": "We couldn't find that shipment.",
    "expiry_out_of_range": "Pick an expiry date in the future and no more than {days} days ahead.",
    "document_set_empty": "Choose at least one document to share.",
    "documents_not_on_shipment": "Some of the chosen documents don't belong to this shipment.",
    "document_ids_not_allowed": (
        "A link to the whole shipment shows its documents. To share some of them, choose "
        "'Selected documents'."
    ),
    "shipment_not_shareable": "This shipment is {state}, so it can't be shared.",
    "state_archived": "archived",
    "state_cancelled": "cancelled",
    "share_commercial_not_allowed": (
        "Your role can't see commercial values, so you can't share them. Turn off 'Show "
        "commercial values'."
    ),
    "share_link_needs_approver": (
        "Sharing commercial values or allowing downloads needs someone who can approve. Ask a "
        "colleague who approves to create this link, or turn those options off."
    ),
    "token_shown_once": (
        "This link was already created and its address is shown only once. Revoke it and "
        "create a new one."
    ),
    "former_member": "A former member",
    "audit_created": "Shared shipment {shipment_ref} with {recipient_name} (link ending {hint})",
    "audit_revoked": "Revoked the link for {recipient_name} (ending {hint})",
}
EVENT_LINES.update(
    {
        "share_link.created": "Shared with {recipient_name}",
        "share_link.revoked": "Share link for {recipient_name} revoked",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
