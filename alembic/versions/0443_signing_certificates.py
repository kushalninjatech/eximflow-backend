"""signing certificates and signed document versions

Revision ID: 0443
Revises: 0311
Create Date: 2026-12-06

Written by hand (#331, ADR 0362).

New tenant table (forced RLS):
- `signing_certificates`: a signatory's signing certificate. `encrypted_pkcs12` is field-encrypted
  ciphertext (ADR 0067) of a password-less PKCS#12 archive; the rest is public certificate
  metadata. `signatory_id` is an id inside `tenants.signatories` (JSON), so no FK. At most one
  active (not archived) certificate per signatory.

`documents.signed`: the version's file carries a digital signature (made on finalise). Existing
rows are unsigned (`false`).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0443"
down_revision: str | None = "0311"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "signing_certificates"


def upgrade() -> None:
    t = TABLE
    op.create_table(
        t,
        sa.Column("signatory_id", sa.Uuid(), nullable=False),
        sa.Column("encrypted_pkcs12", sa.LargeBinary(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("serial", sa.String(length=80), nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("not_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fingerprint_sha256 ~ '^[0-9a-f]{64}$'", name=op.f(f"ck_{t}_fingerprint_format")
        ),
        sa.CheckConstraint("not_after > not_before", name=op.f(f"ck_{t}_validity_order")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_signing_certificates_active",
        t,
        ["tenant_id", "signatory_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    for stmt in tenant_rls_sql(t):
        op.execute(stmt)

    op.add_column(
        "documents",
        sa.Column("signed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("documents", "signed")
    # Dropping the table drops its indexes, constraints and policy with it.
    op.drop_table(TABLE)
