"""Tax returns read back for the refund pre-check (#864): uploads, their export lines and the
check of the open refund claims against them (screen INC-04)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.packs.tax_returns import TaxReturnField


class TaxReturnUploadRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    entity_id: uuid.UUID
    pack_code: str
    kind_code: str
    tax_id: str
    period: str
    version: int
    superseded_at: datetime | None
    filename: str
    sha256: str
    line_count: int
    created_at: datetime
    created_by: uuid.UUID | None


class TaxReturnLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_no: int
    tax_paid: bool
    invoice_number: str
    invoice_date: date | None
    currency: str
    invoice_value: Decimal | None
    taxable_value: Decimal | None
    tax_amount: Decimal | None
    cess_amount: Decimal | None
    port_code: str | None
    declaration_number: str | None
    declaration_date: date | None


class TaxReturnMatchStatus(StrEnum):
    MATCHED = "matched"
    MISMATCH = "mismatch"
    MISSING_FROM_RETURN = "missing_from_return"
    NOT_IN_RECORDS = "not_in_records"


class TaxReturnFieldDiff(BaseModel):
    field: TaxReturnField
    return_value: str | None
    our_value: str | None
    refund_error: str | None
    fix: str


class TaxReturnCheckRow(BaseModel):
    status: TaxReturnMatchStatus
    claim_id: uuid.UUID | None
    declaration_id: uuid.UUID | None
    shipment_id: uuid.UUID | None
    invoice_id: uuid.UUID | None
    # Ours, else the return line's.
    declaration_number: str | None
    declaration_date: date | None
    invoice_number: str | None
    line: TaxReturnLineRead | None
    diffs: list[TaxReturnFieldDiff]  # empty unless status is mismatch


class TaxReturnCheckCounts(BaseModel):
    matched: int
    mismatch: int
    missing_from_return: int
    not_in_records: int


class TaxReturnCheckRead(BaseModel):
    kind_code: str
    period: str
    entity_id: uuid.UUID
    tax_id: str | None
    upload: TaxReturnUploadRead | None  # the current version; None: nothing uploaded
    counts: TaxReturnCheckCounts
    # Order: mismatch, missing_from_return, not_in_records, matched; then declaration number.
    rows: list[TaxReturnCheckRow]
