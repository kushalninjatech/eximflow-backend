"""Export proceeds countdown per shipping bill (#865, RLS-01): field names match the frontend.

Amounts are per currency (never added across currencies), strings with 4 decimals."""

from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel

from app.core.export_proceeds_constants import (
    DueDateBasis,
    NextAction,
    ProceedsBand,
    ProceedsStepStatus,
)
from app.packs.base import RealisationRequestKind
from app.schemas.common import Decimal4
from app.schemas.realisation_request import RealisationRequestCreate, RealisationRequestStatus


class ProceedsAmount(BaseModel):
    currency: str
    invoiced: Decimal4
    # Money realised so far (the realisation records' amounts).
    received: Decimal4
    outstanding: Decimal4
    # Realised money whose chain isn't complete yet (open records).
    awaiting_proof: Decimal4


class ChainStep(BaseModel):
    step: str
    label: str
    status: ProceedsStepStatus


class OpenRequestRef(BaseModel):
    id: uuid.UUID
    ref: str
    kind: RealisationRequestKind
    status: RealisationRequestStatus
    extended_deadline: date | None


class RequestDraft(BaseModel):
    """A ready-to-POST body for `POST /realisation-requests` (the person reviews it first)."""

    kind: RealisationRequestKind
    currency: str
    body: RealisationRequestCreate


class CautionRuleRead(BaseModel):
    label: str
    # None: no official number of days, so the band never turns `caution`.
    after_days_overdue: int | None
    sources: list[str]
    accessed_on: date | None
    verified: bool
    verify: str | None


# --- #884 bank confirmation
from datetime import datetime  # noqa: E402
from typing import Annotated  # noqa: E402

from pydantic import Field  # noqa: E402

from app.core.export_proceeds_constants import BankProceedsStatus  # noqa: E402
from app.schemas.common import StrictModel  # noqa: E402


class ProceedsBankConfirmationWrite(StrictModel):
    """The bank's own view of the shipping bill, as a person read it (IN: EDPMS)."""

    bank_status: BankProceedsStatus
    # The day they checked; not after the workspace's today.
    confirmed_on: date
    note: Annotated[str, Field(max_length=500)] | None = None


class ProceedsBankConfirmationRead(BaseModel):
    declaration_id: uuid.UUID
    bank_status: BankProceedsStatus
    confirmed_on: date
    note: str | None
    version: int
    updated_at: datetime
    updated_by: uuid.UUID | None


# --- end #884


class ExportProceedsRow(BaseModel):
    declaration_id: uuid.UUID
    shipping_bill_number: str
    shipping_bill_date: date | None
    port_code: str | None
    shipment_id: uuid.UUID
    customer_id: uuid.UUID | None
    customer_name: str | None
    # The pack's bank field on the declaration (IN: the AD code).
    bank_code: str | None
    # More than one live export declaration on the shipment: each shows its invoices.
    shared_shipment: bool
    open: bool
    amounts: list[ProceedsAmount]
    due_date: date | None
    due_date_basis: DueDateBasis | None
    days_left: int | None
    band: ProceedsBand
    steps: list[ChainStep]
    missing_step: str | None
    next_action: NextAction
    next_stage: str | None
    open_requests: list[OpenRequestRef]
    request_drafts: list[RequestDraft]
    # --- #884 bank confirmation
    # The bank's view recorded by a person, and whether it disagrees with our records.
    bank_confirmation: ProceedsBankConfirmationRead | None = None
    differs_from_records: bool = False
    # --- end #884


class BandOutstanding(BaseModel):
    currency: str
    amount: Decimal4


class BandTotal(BaseModel):
    band: ProceedsBand
    count: int
    outstanding: list[BandOutstanding]


class ExportProceedsPage(BaseModel):
    items: list[ExportProceedsRow]
    next_cursor: str | None
    as_of: date
    # False when the workspace's pack tracks no realisation for exports.
    tracked: bool
    # True when more candidate shipping bills exist than one call reads.
    truncated: bool
    totals: list[BandTotal]
    caution_rule: CautionRuleRead | None
    step_labels: dict[str, str]


class ProceedsInvoice(BaseModel):
    id: uuid.UUID
    ref: str | None
    issue_date: date
    currency: str
    total_amount: Decimal4
    outstanding_amount: Decimal4
    status: str
    due_date: date | None
    due_date_basis: DueDateBasis | None


class ProceedsRealisation(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    payment_id: uuid.UUID | None
    currency: str
    amount: Decimal4
    realised_on: date
    current_stage: str
    status: str
    deadline: date | None
    certificate_id: uuid.UUID | None


class ProceedsRemittanceAllocation(BaseModel):
    remittance_id: uuid.UUID
    reference: str
    invoice_id: uuid.UUID | None
    currency: str
    amount: Decimal4
    remittance_date: date


class ExportProceedsDetail(ExportProceedsRow):
    invoices: list[ProceedsInvoice]
    realisations: list[ProceedsRealisation]
    remittance_allocations: list[ProceedsRemittanceAllocation]
    # Every request over these invoices that wasn't withdrawn.
    requests: list[OpenRequestRef]
