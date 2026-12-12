"""Owner channel on WhatsApp (AI-15, #124): linking a member's phone and what they get on it."""

from __future__ import annotations

from datetime import datetime, time
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.core.owner_channel_constants import E164_PATTERN, UserChannelKind


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChannelPrefs(BaseModel):
    """What the member gets on the channel in this workspace (`kinds` are `OwnerAlertKind`s)."""

    kinds: list[str] = Field(default_factory=list)
    quiet_hours_start: time | None = None
    quiet_hours_end: time | None = None
    timezone: str | None = None


class ChannelRead(BaseModel):
    channel: UserChannelKind
    # The number with all but the last four digits hidden, e.g. "+91******2345".
    address_masked: str
    verified: bool
    # Phone approvals are paused after a number change (ADR 0210 §7).
    suspended: bool
    prefs: ChannelPrefs


class WhatsAppLinkCreate(_In):
    phone: Annotated[str, Field(pattern=E164_PATTERN, max_length=16)]


class WhatsAppLinkStarted(BaseModel):
    expires_at: datetime


class WhatsAppVerify(_In):
    code: Annotated[str, Field(min_length=1, max_length=16)]


class WhatsAppPreferencesUpdate(_In):
    kinds: Annotated[list[str], Field(max_length=20)]
    quiet_hours_start: time | None = None
    quiet_hours_end: time | None = None
    timezone: Annotated[str, Field(max_length=64)] | None = None


class OwnerWebhookReceipt(BaseModel):
    """`processed` (at least one message stored), `duplicate`, `ignored`."""

    status: str
