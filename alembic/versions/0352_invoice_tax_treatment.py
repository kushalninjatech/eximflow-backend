"""invoices: tax treatment and e-invoice reference

Revision ID: 0352
Revises: 0122
Create Date: 2026-12-03

Written by hand (ADR 0281).

- `invoices.tax_treatment_code`: the seller pack's treatment the invoice is issued under (chosen
  by default on create, editable on drafts); `tax_treatment`: the snapshot taken at finalise
  (filled by the finalise work, wave 1).
- `invoices.e_invoice_*`: the e-invoice reference a tenant obtained elsewhere (scheme, reference,
  QR payload, when it was recorded). EximFlow records it; it never issues, clears or reports one.
  A reference always names its scheme (CHECK).

Columns only, all nullable: existing invoices keep no treatment and no reference.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0352"
down_revision: str | None = "0122"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

E_INVOICE_CHECK = "ck_invoices_e_invoice_scheme_with_reference"


def upgrade() -> None:
    op.add_column("invoices", sa.Column("tax_treatment_code", sa.String(length=48), nullable=True))
    op.add_column(
        "invoices",
        sa.Column("tax_treatment", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("invoices", sa.Column("e_invoice_scheme", sa.String(length=32), nullable=True))
    op.add_column(
        "invoices", sa.Column("e_invoice_reference", sa.String(length=128), nullable=True)
    )
    op.add_column("invoices", sa.Column("e_invoice_qr", sa.Text(), nullable=True))
    op.add_column(
        "invoices",
        sa.Column("e_invoice_recorded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f(E_INVOICE_CHECK),
        "invoices",
        "(e_invoice_reference IS NULL) = (e_invoice_scheme IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f(E_INVOICE_CHECK), "invoices", type_="check")
    for column in (
        "e_invoice_recorded_at",
        "e_invoice_qr",
        "e_invoice_reference",
        "e_invoice_scheme",
        "tax_treatment",
        "tax_treatment_code",
    ):
        op.drop_column("invoices", column)
