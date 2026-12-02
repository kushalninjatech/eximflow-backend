"""The consistency view of a shipment's documents (DOC-09, ADR 0125): the document check's field
matrix as a table, one row per field, one column per document or record, each cell with its
value, where it came from and the mismatches it is part of."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.rules_constants import DiscrepancyStatus, Severity

ColumnKind = Literal[
    "master", "booking", "document", "letter_of_credit", "customs_declaration", "transport_document"
]
# ok: has a value no finding disputes; mismatch: a blocking or warning finding is about this
# value; info: only an info finding (an unreadable value); missing: a value is required here and
# absent; empty: no value and nothing asks for one.
CellStatus = Literal["ok", "mismatch", "info", "missing", "empty"]
# subject: the finding is about this value; reference: the value the others are compared with;
# lc: the letter of credit's term the value is held to.
FlagRole = Literal["subject", "reference", "lc"]
CellValue = bool | int | str | list[str] | dict[str, int] | None


class ConsistencyColumn(BaseModel):
    """A source of values: our records, the booking, a document, or a record kept on its own
    (the letter of credit, the export declaration, the transport document)."""

    source: str = Field(description="Matrix source key: MASTER, BOOKING, CI, BL_DRAFT, LC, ...")
    kind: ColumnKind
    label: str
    # The screen always shows invoice, packing list, BL, LC and export declaration; `present`
    # says whether the shipment has one yet.
    core: bool
    present: bool
    document_id: uuid.UUID | None = None
    document_version: int | None = None
    document_number: str | None = None
    document_status: str | None = None
    generated: bool = False
    locked: bool = False
    record_id: uuid.UUID | None = None
    record_ref: str | None = None


class ConsistencyFlag(BaseModel):
    rule_key: str
    rule_name: str
    severity: Severity
    role: FlagRole
    explanation: str
    suggested_fix: str | None = None
    reference: str | None = Field(default=None, description="The rule's citation (UCP 600 ...)")
    # The recorded discrepancy behind this finding (accept, dismiss, request a correction) and
    # its state; null until a document check run records it.
    discrepancy_id: uuid.UUID | None = None
    decision: DiscrepancyStatus | None = None


class ConsistencyCell(BaseModel):
    source: str
    value: str | None = Field(default=None, description="As shown: lists joined, numbers plain")
    raw: CellValue = None
    document_id: uuid.UUID | None = None
    evidence_ref: str | None = None
    # A received document's value: its review status (`needs_review` = not confirmed yet).
    field_status: str | None = None
    status: CellStatus
    severity: Severity | None = None
    flags: list[ConsistencyFlag] = Field(default_factory=list)


class ConsistencyRow(BaseModel):
    field_key: str
    label: str
    status: Literal["ok", "mismatch", "info"]
    severity: Severity | None = None
    # One cell per column, in the columns' order.
    cells: list[ConsistencyCell]


class ConsistencySummary(BaseModel):
    fields: int
    mismatched_fields: int
    blocking: int
    warnings: int
    info: int
    # Findings no document check run has recorded yet (run the check to decide them).
    unrecorded: int
    open_discrepancies: int


class ConsistencyRead(BaseModel):
    shipment_id: uuid.UUID
    shipment_ref: str
    computed_at: datetime
    as_of: date
    rules_source: Literal["tenant", "starter"]
    letter_of_credit_id: uuid.UUID | None = None
    # The last recorded document check (POST /shipments/{id}/check-runs, or a drafted document).
    last_check_run_id: uuid.UUID | None = None
    last_check_run_at: datetime | None = None
    # SHA-256 of the field matrix: unchanged means the documents and records are as they were.
    matrix_sha256: str
    columns: list[ConsistencyColumn]
    rows: list[ConsistencyRow]
    summary: ConsistencySummary
