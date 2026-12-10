"""Tally sync (ADR 0115-0118): bridge keys and machines, the workspace's mapping, names exported
from Tally, party ledgers, leases and the sync items (the bridge's pull outbox and the sync log).

Money in a built payload is a decimal string in the workspace's base currency; nothing here is a
float. Every table is tenant data under forced RLS.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tally_constants import (
    BridgeKeyStatus,
    CurrencyMode,
    JobStatus,
    MasterKind,
    RateSource,
    SyncKind,
    SyncSource,
    TallyMatchedBy,
    TallyReviewReason,
    TallyReviewStatus,
    TallySyncStatus,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class TallyBridge(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A machine running the bridge, as it last registered."""

    __tablename__ = "tally_bridges"
    __table_args__ = (Index("uq_tally_bridges_machine", "tenant_id", "machine_name", unique=True),)

    machine_name: Mapped[str] = mapped_column(String(100))
    bridge_version: Mapped[str] = mapped_column(String(32))
    tally_version: Mapped[str | None] = mapped_column(String(64), default=None)
    companies: Mapped[list[str]] = mapped_column(ARRAY(String(200)), default=list)
    registered_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    last_ip: Mapped[str | None] = mapped_column(String(64), default=None)


class TallyBridgeKey(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A bridge API key. Only the SHA-256 of the token is kept (ADR 0115)."""

    __tablename__ = "tally_bridge_keys"
    __table_args__ = (
        enum_check("status", BridgeKeyStatus),
        # Global: the key id is how a request finds its workspace.
        Index("uq_tally_bridge_keys_key_id", "key_id", unique=True),
        CheckConstraint("key_id ~ '^[a-z2-7]{16}$'", name="key_id_format"),
        CheckConstraint("secret_hash ~ '^[0-9a-f]{64}$'", name="secret_hash_format"),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)", name="revoked_when_revoked"
        ),
        Index("ix_tally_bridge_keys_status", "tenant_id", "status"),
    )

    key_id: Mapped[str] = mapped_column(String(16))
    secret_hash: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), default=BridgeKeyStatus.ACTIVE)
    # Set when the key is rotated: it keeps working until then (the overlap).
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tally_bridge_keys.id", ondelete="SET NULL"), default=None
    )
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)
    last_used_ip: Mapped[str | None] = mapped_column(String(64), default=None)
    bridge_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tally_bridges.id", ondelete="SET NULL"), default=None
    )


class TallySettings(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """The workspace's Tally mapping (one row). Nothing is queued while `enabled` is false."""

    __tablename__ = "tally_settings"
    __table_args__ = (
        Index("uq_tally_settings_tenant", "tenant_id", unique=True),
        enum_check("currency_mode", CurrencyMode),
        enum_check("rate_source", RateSource),
        CheckConstraint("rate_max_age_days BETWEEN 0 AND 366", name="rate_age_range"),
        CheckConstraint("NOT enabled OR company_name IS NOT NULL", name="company_when_enabled"),
    )

    enabled: Mapped[bool] = mapped_column(default=False)
    company_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # Records dated before this are not sent (books already closed in Tally).
    sync_from: Mapped[date | None] = mapped_column(Date, default=None)
    sales_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    credit_note_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    debit_note_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    bank_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    # company_bank_accounts.id (text) -> ledger name, for receipts into that account.
    bank_ledgers: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    bank_charges_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    forex_gain_loss_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    round_off_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    tax_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    sales_voucher_type: Mapped[str] = mapped_column(String(200), default="Sales")
    receipt_voucher_type: Mapped[str] = mapped_column(String(200), default="Receipt")
    credit_note_voucher_type: Mapped[str] = mapped_column(String(200), default="Credit Note")
    debit_note_voucher_type: Mapped[str] = mapped_column(String(200), default="Debit Note")
    party_ledger_template: Mapped[str] = mapped_column(String(200), default="{legal_name}")
    customer_group: Mapped[str] = mapped_column(String(200), default="Sundry Debtors")
    # parties.id (text) -> an existing Tally ledger name the party is posted to.
    party_ledgers: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    currency_mode: Mapped[str] = mapped_column(String(16), default=CurrencyMode.BASE)
    rate_source: Mapped[str] = mapped_column(String(16), default=RateSource.ANY)
    rate_max_age_days: Mapped[int] = mapped_column(default=31)
    masters_synced_at: Mapped[datetime | None] = mapped_column(default=None)
    # --- #654 purchase vouchers (ADR 0732)
    purchase_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    expense_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    input_tax_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    input_igst_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    input_cgst_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    input_sgst_ledger: Mapped[str | None] = mapped_column(String(200), default=None)
    supplier_group: Mapped[str] = mapped_column(String(200), default="Sundry Creditors")
    purchase_voucher_type: Mapped[str] = mapped_column(String(200), default="Purchase")
    payment_voucher_type: Mapped[str] = mapped_column(String(200), default="Payment")
    # --- end #654


class TallyMaster(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """A name that exists in the workspace's Tally company, from the last export."""

    __tablename__ = "tally_masters"
    __table_args__ = (
        enum_check("kind", MasterKind),
        Index("uq_tally_masters_name", "tenant_id", "kind", "name", unique=True),
    )

    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(200))
    parent: Mapped[str | None] = mapped_column(String(200), default=None)
    synced_at: Mapped[datetime]
    # --- #675 tally read-back
    guid: Mapped[str | None] = mapped_column(String(64), default=None)
    # --- end #675


class TallyPartyLedger(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """The Tally ledger a party posts to: one we created, or an existing one it was matched to."""

    __tablename__ = "tally_party_ledgers"
    __table_args__ = (Index("uq_tally_party_ledgers_party", "tenant_id", "party_id", unique=True),)

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    ledger_name: Mapped[str] = mapped_column(String(200))
    created_by_sync: Mapped[bool] = mapped_column(default=True)
    synced_version: Mapped[int] = mapped_column(default=0)
    # --- #675 tally read-back
    tally_guid: Mapped[str | None] = mapped_column(String(64), default=None)
    # --- end #675


class TallyJob(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One lease: the items a bridge took in one poll."""

    __tablename__ = "tally_jobs"
    __table_args__ = (
        enum_check("status", JobStatus),
        Index("ix_tally_jobs_open", "tenant_id", "status", "lease_expires_at"),
    )

    bridge_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tally_bridges.id", ondelete="RESTRICT"), index=True
    )
    key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tally_bridge_keys.id", ondelete="SET NULL"), default=None
    )
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.LEASED)
    company_name: Mapped[str] = mapped_column(String(200))
    leased_at: Mapped[datetime]
    lease_expires_at: Mapped[datetime]
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    item_count: Mapped[int] = mapped_column(default=0)
    # SHA-256 of the first result body: the same body again is a replay, another is a conflict.
    result_digest: Mapped[str | None] = mapped_column(String(64), default=None)
    result_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)


class TallySyncItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One thing to do in Tally for one EximFlow record: the queue the bridge pulls from and the
    sync log people read (ADR 0116)."""

    __tablename__ = "tally_sync_items"
    __table_args__ = (
        enum_check("kind", SyncKind),
        enum_check("source_type", SyncSource),
        enum_check("status", TallySyncStatus),
        Index("uq_tally_sync_items_key", "tenant_id", "idempotency_key", unique=True),
        Index("ix_tally_sync_items_due", "tenant_id", "status", "next_attempt_at"),
        Index("ix_tally_sync_items_source", "tenant_id", "source_type", "source_id"),
        Index("ix_tally_sync_items_log", "tenant_id", "created_at", "id"),
        Index("ix_tally_sync_items_job", "job_id"),
        CheckConstraint("attempts >= 0 AND generation >= 0", name="counters_non_negative"),
        CheckConstraint("status <> 'leased' OR job_id IS NOT NULL", name="leased_has_job"),
    )

    kind: Mapped[str] = mapped_column(String(32))
    source_type: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[uuid.UUID]
    # The human reference shown in the log: invoice or note number, party name.
    source_ref: Mapped[str | None] = mapped_column(String(200), default=None)
    party_id: Mapped[uuid.UUID | None] = mapped_column(default=None, index=True)
    revision: Mapped[int] = mapped_column(default=1)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(24), default=TallySyncStatus.PENDING)
    attempts: Mapped[int] = mapped_column(default=0)
    # Raised when a person presses Retry: the bridge re-sends an in-doubt item only for a newer one.
    generation: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime]
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tally_jobs.id", ondelete="SET NULL"), default=None
    )
    depends_on_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tally_sync_items.id", ondelete="SET NULL"), default=None
    )
    # The bridge item last built for it (what was sent), for the log and for later items.
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    error_code: Mapped[str | None] = mapped_column(String(48), default=None)
    error_message: Mapped[str | None] = mapped_column(String(500), default=None)
    # Tally's own words (line errors, counters), trimmed; shown under the readable message.
    error_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    tally_id: Mapped[str | None] = mapped_column(String(64), default=None)
    voucher_type: Mapped[str | None] = mapped_column(String(200), default=None)
    voucher_number: Mapped[str | None] = mapped_column(String(64), default=None)
    voucher_date: Mapped[date | None] = mapped_column(Date, default=None)
    last_attempt_at: Mapped[datetime | None] = mapped_column(default=None)
    succeeded_at: Mapped[datetime | None] = mapped_column(default=None)


# --- #675 tally read-back (ADR 0733)
class TallyStockItemLink(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """The Tally stock item a product is matched to (one per product)."""

    __tablename__ = "tally_stock_item_links"
    __table_args__ = (
        enum_check("matched_by", TallyMatchedBy),
        Index("uq_tally_stock_item_links_product", "tenant_id", "product_id", unique=True),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    stock_item_name: Mapped[str] = mapped_column(String(200))
    tally_guid: Mapped[str | None] = mapped_column(String(64), default=None)
    matched_by: Mapped[str] = mapped_column(String(16), default=TallyMatchedBy.AUTO)


class TallyMasterReview(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A name read back from Tally that a person decides on: several records match it, or a linked
    name vanished from Tally."""

    __tablename__ = "tally_master_reviews"
    __table_args__ = (
        CheckConstraint("kind IN ('ledger', 'stock_item')", name="kind_valid"),
        enum_check("reason", TallyReviewReason),
        enum_check("status", TallyReviewStatus),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name="resolved_when_closed"),
        Index(
            "uq_tally_master_reviews_open",
            "tenant_id",
            "kind",
            "reason",
            "tally_name",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_tally_master_reviews_list", "tenant_id", "status", "created_at", "id"),
    )

    kind: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(16))
    tally_name: Mapped[str] = mapped_column(String(200))
    tally_parent: Mapped[str | None] = mapped_column(String(200), default=None)
    tally_guid: Mapped[str | None] = mapped_column(String(64), default=None)
    # [{"id": ..., "name": ...}]: the records an ambiguous name could belong to.
    candidates: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    # The linked record of a `missing` row.
    party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), default=None
    )
    status: Mapped[str] = mapped_column(String(16), default=TallyReviewStatus.OPEN)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)


# --- end #675
