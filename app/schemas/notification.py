"""Notifications (SH-05) and notification preferences (SH-07)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core import copy
from app.core.record_constants import NotificationKind
from app.schemas.common import StrictModel
from app.schemas.pagination import Page


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: NotificationKind
    kind_label: str = ""
    # The record it opens: a subject kind (shipment, invoice ...), `approval` or `export`.
    subject_type: str | None
    subject_id: uuid.UUID | None
    title: str
    body: str | None
    actor_id: uuid.UUID | None
    read_at: datetime | None
    created_at: datetime

    @model_validator(mode="after")
    def _label(self) -> NotificationRead:
        self.kind_label = copy.NOTIFICATION_KIND_LABELS.get(self.kind.value, self.kind.value)
        return self


class NotificationPage(Page[NotificationRead]):
    unread_count: int


class ReadAllResult(BaseModel):
    marked: int


class ChannelChoice(StrictModel):
    in_app: bool = True
    email: bool = False
    # --- #98 web push: left out, the kind keeps its default.
    push: bool | None = None


class KindPreferenceRead(BaseModel):
    kind: NotificationKind
    label: str
    in_app: bool
    email: bool
    push: bool = False


class NotificationPreferencesRead(BaseModel):
    kinds: list[KindPreferenceRead]
    daily_digest: bool
    digest_hour: int
    email_available: bool
    push_available: bool = False
    version: int


class NotificationPreferencesWrite(StrictModel):
    # Kinds left out keep their defaults.
    channels: dict[NotificationKind, ChannelChoice] = Field(default_factory=dict)
    daily_digest: bool = False
    digest_hour: Annotated[int, Field(ge=0, le=23)] = 8
