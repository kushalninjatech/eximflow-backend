"""Problem codes of the owner channel on WhatsApp (AI-15, #124).

Raise sites: `app/services/owner_channel_service.py`.
"""

from __future__ import annotations

from typing import Final

from app.core.problem_codes import ProblemCode

OWNER_WHATSAPP_UNAVAILABLE: Final = ProblemCode(
    "owner_whatsapp_unavailable",
    409,
    "WhatsApp alerts are not switched on for this deployment.",
)
OWNER_WHATSAPP_NOT_LINKED: Final = ProblemCode(
    "owner_whatsapp_not_linked",
    409,
    "No WhatsApp number is linked to the caller.",
)
OWNER_WHATSAPP_NUMBER_TAKEN: Final = ProblemCode(
    "owner_whatsapp_number_taken",
    409,
    "The number is already linked to another account.",
)
LINK_CODE_INVALID: Final = ProblemCode(
    "link_code_invalid",
    422,
    "The code is wrong, or no code was asked for.",
    {"attempts_left": 4},
)
LINK_CODE_EXPIRED: Final = ProblemCode(
    "link_code_expired",
    422,
    "The code has expired; ask for a new one.",
)
LINK_CODE_ATTEMPTS_EXCEEDED: Final = ProblemCode(
    "link_code_attempts_exceeded",
    429,
    "Too many wrong codes; ask for a new one.",
)
LINK_CODE_RATE_LIMITED: Final = ProblemCode(
    "link_code_rate_limited",
    429,
    "Too many codes asked for in the last hour.",
)
OWNER_WHATSAPP_PREFS_INVALID: Final = ProblemCode(
    "owner_whatsapp_prefs_invalid",
    422,
    "Unknown alert kind, unknown time zone, or quiet hours without both ends.",
    {"field": "timezone"},
)
