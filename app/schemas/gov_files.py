"""Government data files (ADR 0396): the kinds a workspace's packs declare, a request to draft a
file from records, and a run (a drafted file, or a response file read back with its rows)."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.packs.facts import FactStatus
from app.packs.gov_files import GovFileDirection, GovFileFormat, GovFileRecordType
from app.schemas.common import StrictModel

# Checked against the packs by the service (422 `gov_file_kind_unknown`), so only normalised here.
KindCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=48)
]
MAX_RECORDS = 100


class GovFileOutcome(StrEnum):
    """What happened to one row of an imported response file."""

    APPLIED = "applied"
    ALREADY_RECORDED = "already_recorded"  # the same reference was already on the invoice
    CONFLICT = "conflict"  # a different reference is there, or the invoice takes none any more
    NOT_FOUND = "not_found"  # no visible invoice with this number in a pack that has the kind
    INVALID = "invalid"  # the pack flagged the row, or the scheme refused the reference


PROBLEM_OUTCOMES = frozenset(
    {GovFileOutcome.CONFLICT, GovFileOutcome.NOT_FOUND, GovFileOutcome.INVALID}
)


class GovFileKindRead(BaseModel):
    code: str
    name: str
    direction: GovFileDirection
    record_type: GovFileRecordType
    format: GovFileFormat
    schema_version: str
    # `to_verify`: the format has not been checked on a primary source yet.
    status: FactStatus
    pack: str  # the country (or `EU`, `_global`) whose pack declares it
    member_state: str | None
    required_fields: list[str]


class GovFileGenerate(StrictModel):
    kind_code: KindCode
    record_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_RECORDS)

    @field_validator("record_ids")
    @classmethod
    def _once(cls, v: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(v)) != len(v):
            raise ValueError("Each record is listed once.")
        return v


class GovFileRowRead(BaseModel):
    """One row of a response file: `line` as the pack numbered it, `identifier` our invoice
    number, `record_id` the invoice it matched."""

    line: int
    identifier: str | None
    record_id: uuid.UUID | None
    outcome: GovFileOutcome
    message: str | None


class GovFileRunRead(BaseModel):
    id: uuid.UUID
    kind_code: str
    pack: str
    direction: GovFileDirection
    record_type: GovFileRecordType
    record_ids: list[uuid.UUID]
    document_id: uuid.UUID | None
    # Only on the generate response; lists give `document_id` (GET /documents/{id}/download).
    download_url: str | None = None
    expires_at: datetime | None = None
    row_count: int
    applied_count: int
    problem_count: int
    # Rows of an import that need a person (not found, conflict, invalid).
    problems: list[GovFileRowRead]
    # Every row of an import, on the import response only.
    rows: list[GovFileRowRead] | None = None
    created_by: uuid.UUID | None
    created_at: datetime
