"""Tally sync: the bridge protocol (docs/plans/C7-tally.md) and the TLY-01 screen's models.

Money in the protocol is a decimal string in the workspace's base currency, positive, with a
`side`; the bridge applies Tally's sign convention. Bridge requests are strict (`extra="forbid"`
where the bridge writes), so a malformed result is a 422, never a guess.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    field_validator,
)

from app.core.tally_constants import (
    BillType,
    BridgeKeyState,
    CurrencyMode,
    EntrySide,
    ItemOutcome,
    LedgerAction,
    MasterKind,
    RateSource,
    SyncKind,
    SyncOp,
    TallyReviewReason,
    TallyReviewStatus,
    TallySyncStatus,
)

# Positive, finite, exact: written as plain digits (never exponent notation).
Money = Annotated[
    Decimal,
    Field(gt=0, max_digits=19, decimal_places=4),
    PlainSerializer(lambda v: format(v, "f"), return_type=str),
]
TallyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]

# ================================================================ protocol: what the bridge leases


class BillAllocation(BaseModel):
    name: str
    type: BillType
    amount: Money


class VoucherEntry(BaseModel):
    ledger: str
    side: EntrySide
    amount: Money
    is_party: bool = False
    bills: list[BillAllocation] = Field(default_factory=list)


class VoucherBody(BaseModel):
    type: str
    number: str
    date: date
    narration: str
    entries: list[VoucherEntry]


class LedgerBody(BaseModel):
    name: str
    action: LedgerAction
    parent: str
    mailing_name: str | None = None
    address: list[str] = Field(default_factory=list)
    country: str | None = None
    state: str | None = None
    pincode: str | None = None
    email: str | None = None
    bill_wise: bool = True


class CancelBody(BaseModel):
    type: str
    number: str
    date: date
    narration: str


class ExportBody(BaseModel):
    kinds: list[MasterKind]


class LedgerItem(BaseModel):
    id: uuid.UUID
    op: Literal[SyncOp.LEDGER_UPSERT] = SyncOp.LEDGER_UPSERT
    generation: int = 0
    ledger: LedgerBody


class VoucherItem(BaseModel):
    id: uuid.UUID
    op: Literal[SyncOp.VOUCHER_CREATE] = SyncOp.VOUCHER_CREATE
    generation: int = 0
    voucher: VoucherBody


class CancelItem(BaseModel):
    id: uuid.UUID
    op: Literal[SyncOp.VOUCHER_CANCEL] = SyncOp.VOUCHER_CANCEL
    generation: int = 0
    cancel: CancelBody


class ExportItem(BaseModel):
    id: uuid.UUID
    op: Literal[SyncOp.MASTERS_EXPORT] = SyncOp.MASTERS_EXPORT
    generation: int = 0
    export: ExportBody


BridgeItem = Annotated[
    LedgerItem | VoucherItem | CancelItem | ExportItem, Field(discriminator="op")
]


class LeasedJob(BaseModel):
    id: uuid.UUID
    # The Tally company to post into; null before one is set (names export only): Tally's own
    # current company then.
    company: str | None
    lease_expires_at: datetime
    items: list[BridgeItem]


class LeaseResponse(BaseModel):
    jobs: list[LeasedJob]
    # When to poll again: sooner while work is queued.
    poll_after_s: int


# ================================================================ protocol: what the bridge sends


class BridgeRegister(BaseModel):
    model_config = ConfigDict(extra="forbid")

    machine_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    bridge_version: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
    ]
    tally_version: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None
    ) = None
    companies: list[TallyName] = Field(default_factory=list, max_length=50)


class BridgeRegistered(BaseModel):
    bridge_id: uuid.UUID
    machine_name: str
    # The company EximFlow posts into, so the bridge can warn when it isn't open in Tally.
    company: str | None
    sync_enabled: bool
    poll_after_s: int


class MasterName(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: TallyName
    parent: ShortText | None = None
    # --- #675 tally read-back: Tally's own id of the master (bridges from #676 on).
    guid: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None = None
    # --- end #675


class MastersExport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ledger: list[MasterName] = Field(default_factory=list, max_length=20_000)
    group: list[MasterName] = Field(default_factory=list, max_length=20_000)
    voucher_type: list[MasterName] = Field(default_factory=list, max_length=20_000)
    stock_item: list[MasterName] = Field(default_factory=list, max_length=20_000)


class ItemCounters(BaseModel):
    model_config = ConfigDict(extra="ignore")

    created: int = Field(default=0, ge=0)
    altered: int = Field(default=0, ge=0)
    deleted: int = Field(default=0, ge=0)
    combined: int = Field(default=0, ge=0)
    ignored: int = Field(default=0, ge=0)
    errors: int = Field(default=0, ge=0)
    cancelled: int = Field(default=0, ge=0)
    exceptions: int = Field(default=0, ge=0)


class ItemResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    outcome: ItemOutcome
    tally_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None = None
    counters: ItemCounters | None = None
    line_errors: list[Annotated[str, StringConstraints(max_length=2000)]] = Field(
        default_factory=list, max_length=50
    )
    message: Annotated[str, StringConstraints(max_length=2000)] | None = None
    masters: MastersExport | None = None


class JobResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ItemResult] = Field(max_length=200)

    @field_validator("items")
    @classmethod
    def _unique(cls, items: list[ItemResult]) -> list[ItemResult]:
        if len({i.id for i in items}) != len(items):
            raise ValueError("each item may be reported once")
        return items


class ItemStatus(BaseModel):
    id: uuid.UUID
    status: TallySyncStatus


class JobResultRead(BaseModel):
    job_id: uuid.UUID
    items: list[ItemStatus]
    # Items of the job the bridge did not report: they go back to the queue.
    released: list[uuid.UUID]
    parked: bool = False


# ================================================================ TLY-01: status


class BridgeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    machine_name: str
    bridge_version: str
    tally_version: str | None
    companies: list[str]
    registered_at: datetime
    last_seen_at: datetime
    # Whether the mapped company was open in Tally when the bridge last registered.
    company_open: bool | None = None


class SyncCounts(BaseModel):
    pending: int = 0
    leased: int = 0
    succeeded: int = 0
    failed: int = 0
    needs_attention: int = 0
    cancelled: int = 0
    superseded: int = 0


class TallyStatusRead(BaseModel):
    enabled: bool
    company: str | None
    # `not_set_up` (no key or bridge yet), `waiting_for_bridge` (key, no bridge seen),
    # `offline` (not seen recently), `online`.
    connection: Literal["not_set_up", "waiting_for_bridge", "offline", "online"]
    bridges: list[BridgeRead]
    last_seen_at: datetime | None
    active_keys: int
    counts: SyncCounts
    last_success_at: datetime | None
    masters_synced_at: datetime | None
    # Mapping fields still empty that some queued item needs.
    missing_mappings: list[str]


# ================================================================ TLY-01: mappings


class MappingFields(BaseModel):
    """Everything a person sets on the mapping screen."""

    enabled: bool = False
    company_name: TallyName | None = None
    sync_from: date | None = None
    sales_ledger: TallyName | None = None
    credit_note_ledger: TallyName | None = None
    debit_note_ledger: TallyName | None = None
    bank_ledger: TallyName | None = None
    # Our company bank account id -> its Tally ledger (receipts into that account).
    bank_ledgers: dict[uuid.UUID, TallyName] = Field(default_factory=dict, max_length=100)
    bank_charges_ledger: TallyName | None = None
    forex_gain_loss_ledger: TallyName | None = None
    round_off_ledger: TallyName | None = None
    tax_ledger: TallyName | None = None
    sales_voucher_type: TallyName = "Sales"
    receipt_voucher_type: TallyName = "Receipt"
    credit_note_voucher_type: TallyName = "Credit Note"
    debit_note_voucher_type: TallyName = "Debit Note"
    party_ledger_template: TallyName = "{legal_name}"
    customer_group: TallyName = "Sundry Debtors"
    # A party id -> the existing Tally ledger it posts to (no ledger is created for it).
    party_ledgers: dict[uuid.UUID, TallyName] = Field(default_factory=dict, max_length=5_000)
    currency_mode: CurrencyMode = CurrencyMode.BASE
    rate_source: RateSource = RateSource.ANY
    rate_max_age_days: int = Field(default=31, ge=0, le=366)
    # --- #654 purchase vouchers (ADR 0732)
    purchase_ledger: TallyName | None = None
    expense_ledger: TallyName | None = None
    input_tax_ledger: TallyName | None = None
    input_igst_ledger: TallyName | None = None
    input_cgst_ledger: TallyName | None = None
    input_sgst_ledger: TallyName | None = None
    supplier_group: TallyName = "Sundry Creditors"
    purchase_voucher_type: TallyName = "Purchase"
    payment_voucher_type: TallyName = "Payment"
    # --- end #654


class MappingsUpdate(MappingFields):
    model_config = ConfigDict(extra="forbid")


class TallyMasterNames(BaseModel):
    ledgers: list[MasterName]
    groups: list[MasterName]
    voucher_types: list[MasterName]
    stock_items_count: int


class MappingsRead(MappingFields):
    version: int
    # The pack's name for a note's tax part ("GST" in India), for the tax ledger's label.
    tax_label: str
    base_currency: str
    masters_synced_at: datetime | None
    tally: TallyMasterNames
    updated_at: datetime | None


# ================================================================ TLY-01: sync log


class SyncItemRead(BaseModel):
    id: uuid.UUID
    kind: SyncKind
    kind_label: str
    source_type: str
    source_id: uuid.UUID
    source_ref: str | None
    party_id: uuid.UUID | None
    status: TallySyncStatus
    status_label: str
    attempts: int
    generation: int
    next_attempt_at: datetime | None
    depends_on_id: uuid.UUID | None
    error_code: str | None
    error_message: str | None
    # Tally's own words, trimmed (line errors), under the readable message.
    tally_errors: list[str]
    tally_id: str | None
    voucher_type: str | None
    voucher_number: str | None
    voucher_date: date | None
    # The voucher or ledger as it was sent (base-currency amounts); null for people without
    # finance access and before it was first built.
    sent: dict[str, object] | None
    last_attempt_at: datetime | None
    succeeded_at: datetime | None
    created_at: datetime
    updated_at: datetime
    can_retry: bool


class SyncLogPage(BaseModel):
    items: list[SyncItemRead]
    next_cursor: str | None = None


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # For an item whose outcome is unknown: a person checked Tally and found it there.
    confirm_in_tally: bool = False


class MastersRefreshRead(BaseModel):
    item: SyncItemRead
    created: bool


# ================================================================ TLY-01: bridge keys


class BridgeKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class BridgeKeyRotate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # How long the old key keeps working, so the bridge can be switched over without a gap.
    overlap_hours: int = Field(default=24, ge=0, le=168)
    label: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None


class BridgeKeyRead(BaseModel):
    id: uuid.UUID
    label: str
    # `eftb_<key id>`: enough to recognise the key, never the secret.
    hint: str
    state: BridgeKeyState
    created_at: datetime
    created_by: uuid.UUID | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    last_used_ip: str | None
    bridge_id: uuid.UUID | None
    replaced_by_id: uuid.UUID | None


class BridgeKeyCreated(BridgeKeyRead):
    # Shown once. EximFlow keeps only its hash.
    token: str


class BridgeKeyPage(BaseModel):
    items: list[BridgeKeyRead]
    next_cursor: str | None = None


# --- #675 tally read-back (ADR 0733)
class TallyReviewCandidate(BaseModel):
    id: uuid.UUID
    name: str


class TallyReviewRead(BaseModel):
    id: uuid.UUID
    kind: Literal["ledger", "stock_item"]
    reason: TallyReviewReason
    tally_name: str
    tally_parent: str | None
    candidates: list[TallyReviewCandidate]
    party_id: uuid.UUID | None
    product_id: uuid.UUID | None
    status: TallyReviewStatus
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    created_at: datetime


class TallyReviewResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["link", "ignore"]
    # `link` on an ambiguous ledger: the party the ledger belongs to (any live party without a link).
    party_id: uuid.UUID | None = None
    # `link` on an ambiguous stock item: the product.
    product_id: uuid.UUID | None = None
    # `link` on a missing row: a name in the latest export that the link should follow.
    tally_name: TallyName | None = None


# --- end #675
