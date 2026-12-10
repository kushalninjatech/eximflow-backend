"""#711 ops credits (ADR 0702): operator refusals and the resolved-request notice

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

OPS_CREDITS: Final[dict[str, str]] = {
    "workspace_not_found": "No such workspace.",
    "request_not_found": "No such credit request in this workspace.",
    "request_closed": "This credit request has already been answered.",
    "idempotency_key_required": (
        "Send an Idempotency-Key header (at most 150 characters) so the change is made only once."
    ),
    "request_granted": "{amount} AI credits were added. Balance: {balance}.",
    "request_declined": "Your request {reference} for more AI credits was not approved.",
    "state_granted": "request approved",
    "state_declined": "request declined",
    "default_top_up_reason": "Top-up request {reference}",
}
