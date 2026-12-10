"""Onboarding import review (#690, ADR 0724): a person edits, accepts, links or rejects what an
import proposes. Reads are `OnboardingProposalRead` (app.schemas.onboarding_import)."""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

from app.core import copy
from app.core.onboarding_constants import ProposalStatus
from app.schemas.common import StrictModel

MAX_EDIT_FIELDS = 40
MAX_DECIDE_IDS = 200
# Longer values are refused by the service (422 `value_too_long`), not by the schema.
MAX_VALUE_CHARS = 2000


class ProposalDecision(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"


class ProposalEdit(StrictModel):
    # Field -> new value; `null` or `""` clears it. Keys come from `PROPOSAL_FIELDS[kind]`.
    values: Annotated[dict[str, str | None], Field(min_length=1, max_length=MAX_EDIT_FIELDS)]


class ProposalAccept(StrictModel):
    # Create a new record even when the proposal duplicates an existing one.
    as_new: bool = False


class ProposalsDecide(StrictModel):
    decision: ProposalDecision
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_DECIDE_IDS)]
    as_new: bool = False

    @field_validator("ids")
    @classmethod
    def _unique(cls, v: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(v)) != len(v):
            raise ValueError(copy.ONBOARDING_REVIEW["ids_unique"])
        return v


class DecideError(BaseModel):
    code: str
    message: str


class DecideResult(BaseModel):
    id: uuid.UUID
    # The proposal's status after the decision; null when the id isn't part of the import.
    status: ProposalStatus | None
    error: DecideError | None = None


class DecideResults(BaseModel):
    # In request order.
    results: list[DecideResult]
