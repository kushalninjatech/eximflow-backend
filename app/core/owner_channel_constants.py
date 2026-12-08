"""Owner channel, phone approvals and voice notes (ADR 0210 §7, ADR 0463): the fixed value sets.

Pure data (stdlib only). Every value set here is mirrored by a CHECK constraint in migration 0597
(ADR 0006). Free text on the owner channel never approves anything: only a one-time button token
(`ApprovalTokenAction`) does, within `APPROVAL_TOKEN_TTL`.
"""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Final


class UserChannelKind(StrEnum):
    """A personal channel a user links to their account (`user_channels.channel`)."""

    WHATSAPP = "whatsapp"


class ApprovalTokenAction(StrEnum):
    """What a one-time approval button does (`approval_action_tokens.action`)."""

    APPROVE = "approve"
    REJECT = "reject"
    # Opens the app to approve there (amounts over the phone limit, tier C).
    STEP_UP = "step_up"


class VoiceNoteOrigin(StrEnum):
    """Where a voice note came from. Party notes are untrusted input (ADR 0210 §7)."""

    OWNER_APP = "owner_app"
    OWNER_WHATSAPP = "owner_whatsapp"
    PARTY_WHATSAPP = "party_whatsapp"
    UPLOAD = "upload"


class VoiceNoteStatus(StrEnum):
    STORED = "stored"
    TRANSCRIBING = "transcribing"
    TRANSCRIBED = "transcribed"
    FAILED = "failed"


class VoiceProposalKind(StrEnum):
    """What a voice note suggests; a person accepts or rejects each one."""

    TASK = "task"
    NOTE = "note"
    MEMORY = "memory"
    REPLY = "reply"
    QUESTION = "question"


class VoiceProposalStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


# A button token is valid this long after it is sent (ADR 0210 §7).
APPROVAL_TOKEN_TTL: Final = timedelta(minutes=15)
# A number change or provider re-registration suspends phone approvals this long (ADR 0210 §7).
PHONE_RELINK_SUSPENSION: Final = timedelta(hours=24)
# E.164 phone number: "+", country code, up to 15 digits in all.
E164_PATTERN: Final = r"^\+[1-9][0-9]{6,14}$"
