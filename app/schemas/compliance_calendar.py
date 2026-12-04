"""Compliance calendar (CMP-01): the workspace's regulatory deadlines in one dated list."""

from __future__ import annotations

import uuid
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ComplianceKind(StrEnum):
    """The kinds the frontend knows (`ComplianceKind`). The last three have no source yet (E09
    licences and scrips): they are accepted and return nothing."""

    REGISTRATION_RENEWAL = "registration_renewal"
    CERTIFICATE_EXPIRY = "certificate_expiry"
    CLAIM_DEADLINE = "claim_deadline"
    REALISATION_DEADLINE = "realisation_deadline"
    LICENCE_EXPIRY = "licence_expiry"
    EO_DUE = "eo_due"
    SCRIP_EXPIRY = "scrip_expiry"


# Deadlines about money: only members who may read finance data see them.
FINANCE_KINDS: frozenset[ComplianceKind] = frozenset(
    {ComplianceKind.CLAIM_DEADLINE, ComplianceKind.REALISATION_DEADLINE}
)


class ComplianceItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(description="`<kind>:<record id>`; stable across calls")
    kind: ComplianceKind
    kind_label: str
    title: str
    due_on: date
    subject_type: str = Field(description="The record kind the deadline belongs to")
    subject_id: uuid.UUID
    href: str = Field(description="The frontend route of the record")
    pack_code: str
    done: bool = False


class ComplianceCalendar(BaseModel):
    items: list[ComplianceItem]
