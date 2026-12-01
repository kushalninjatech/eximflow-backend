"""Typed output of the recovery-wording task (ExceptionPlanner, BUILD_PROMPT §8.12).

The model only words messages for options computed deterministically from our records; it never
chooses recipients, amounts or options. Each message names the option and recipient role it is for.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.core.tracking_constants import MessageRecipientRole, RecoveryOptionKey


class WordedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    option: RecoveryOptionKey
    recipient: MessageRecipientRole
    topic: str = Field(max_length=60, description="The topic slot given in the request.")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)


class RecoveryWording(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    messages: list[WordedMessage] = Field(max_length=12)
