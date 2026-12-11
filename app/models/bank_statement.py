"""Bank statements kept as records (#258, ADR 0374): one row per uploaded file and one per line.

Credits link to the receipt they created; debits are matched to recorded outgoing payments (ADR
0122) by a person. Money is NUMERIC(18,4) in the line's currency. Both tables are tenant data
under forced RLS (migration 0462). The account number is stored masked (ADR 0067).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.bank_statement_constants import (
    LineDirection,
    LineMatchedType,
    LineMatchStatus,
    StatementStatus,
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


class BankStatement(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    __tablename__ = "bank_statements"
    __table_args__ = (
        Index("uq_bank_statements_tenant_ref", "tenant_id", "ref", unique=True),
        # One statement per file (same bytes) in a workspace.
        Index("uq_bank_statements_tenant_sha", "tenant_id", "file_sha256", unique=True),
        enum_check("status", StatementStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint(
            "line_count >= 0 AND credit_count >= 0 AND debit_count >= 0"
            " AND credit_count + debit_count = line_count",
            name="counts_consistent",
        ),
        CheckConstraint(
            "period_to IS NULL OR period_from IS NULL OR period_to >= period_from",
            name="period_order",
        ),
        Index("ix_bank_statements_account", "tenant_id", "bank_account_id", "status"),
        Index("ix_bank_statements_recent", "tenant_id", text("created_at DESC"), "id"),
    )

    ref: Mapped[str] = mapped_column(String(64))
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("company_bank_accounts.id", ondelete="SET NULL"), default=None
    )
    # The account as the file names it, masked to its last digits (ADR 0067).
    account_identifier: Mapped[str | None] = mapped_column(String(64), default=None)
    format: Mapped[str] = mapped_column(String(16))
    period_from: Mapped[date | None] = mapped_column(Date, default=None)
    period_to: Mapped[date | None] = mapped_column(Date, default=None)
    opening_balance: Mapped[Decimal | None] = mapped_column(default=None)
    closing_balance: Mapped[Decimal | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(String(3))
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    file_sha256: Mapped[str] = mapped_column(String(64))
    line_count: Mapped[int] = mapped_column(default=0)
    credit_count: Mapped[int] = mapped_column(default=0)
    debit_count: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(24), default=StatementStatus.OPEN.value)


class BankStatementLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "bank_statement_lines"
    __table_args__ = (
        enum_check("direction", LineDirection),
        enum_check("match_status", LineMatchStatus),
        enum_check("matched_type", LineMatchedType, nullable=True),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(match_status = 'matched') = (matched_type IS NOT NULL AND matched_id IS NOT NULL)",
            name="matched_target",
        ),
        CheckConstraint(
            "match_status <> 'ignored' OR ignore_reason IS NOT NULL", name="ignore_reason"
        ),
        Index("ix_bank_statement_lines_statement", "tenant_id", "statement_id", "line_no"),
        # One outgoing payment matches at most one line.
        Index(
            "uq_bank_statement_lines_outgoing",
            "tenant_id",
            "matched_id",
            unique=True,
            postgresql_where=text("match_status = 'matched' AND matched_type = 'outgoing_payment'"),
        ),
        Index("ix_bank_statement_lines_matched", "tenant_id", "matched_type", "matched_id"),
        # The same line (account, direction, date, amount, reference) is kept once per workspace.
        Index("uq_bank_statement_lines_dedupe", "tenant_id", "dedupe_key", unique=True),
    )

    statement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_statements.id", ondelete="RESTRICT")
    )
    line_no: Mapped[int] = mapped_column()
    direction: Mapped[str] = mapped_column(String(8))
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    value_date: Mapped[date] = mapped_column(Date)
    booking_date: Mapped[date | None] = mapped_column(Date, default=None)
    counterparty: Mapped[str | None] = mapped_column(String(200), default=None)
    end_to_end_ref: Mapped[str | None] = mapped_column(String(120), default=None)
    bank_ref: Mapped[str | None] = mapped_column(String(120), default=None)
    remittance: Mapped[str | None] = mapped_column(Text, default=None)
    match_status: Mapped[str] = mapped_column(String(16), default=LineMatchStatus.UNMATCHED.value)
    matched_type: Mapped[str | None] = mapped_column(String(24), default=None)
    matched_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    ignore_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    matched_at: Mapped[datetime | None] = mapped_column(default=None)
    matched_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # How the line is told apart from the same line in an overlapping statement.
    dedupe_key: Mapped[str] = mapped_column(String(64))
