"""AI twins base: the `compliance_assist` switch, `ai_suggestions`, the twins' document types

Revision ID: 0324
Revises: 0611
Create Date: 2026-12-10

Written by hand (#179, ADR 0080 amendment "Compliance assistance and AI suggestions", ADR 0210 §6).

- AI switch `compliance_assist`: `ai_feature_settings.feature` widens from what the database allows
  *now* (other branches widen it too), as in 0612 and 0736.
- `ai_suggestions` (tenant, forced RLS): one AI suggestion on one record (`subject_type`,
  `subject_id`, optional `field`), with its evidence (a non-empty JSON array, CHECKed), confidence
  in [0, 1], the AI run and the job that made it. Statuses `open | accepted | dismissed |
  superseded`: there is no "clear" or "final" status, a person decides. A decided row carries who
  and when (CHECKed). `ai_run_id` has no foreign key (`ai_runs` is partitioned); `subject_type`
  is validated in code (no CHECK: subject kinds grow by migration elsewhere).
- Document types the twins read, in the global registry (`pack_code` `_global`): SPEC,
  PRODUCT_CERT, KYC_ID, KYC_REGISTRATION, KYC_ADDRESS, SUPPLIER_BILL, VENDOR_BILL,
  DEAL_CONFIRMATION, GUARANTEE, INSURER_LIMIT, BANK_DISCREPANCY (COA and SDS exist: 0071, 0065).
  Pack-scoped ones carry their pack in `pack_code` (ADR 0003): BOE_IN, CUSTOMS_DRAFT_IN,
  PROCEEDS_CERT_IN, BOE_AE, CUSTOMS_DRAFT_AE, CUSTOMS_DRAFT_EU (the V1 launch packs; other packs
  add theirs with their twins). All are received, never generated, so no generated-document CHECK
  changes. Expected fields are canonical keys only.

Reversible: the downgrade drops `ai_suggestions`, deletes the settings rows that use
`compliance_assist` and removes exactly that value from the CHECK (values other modules added
stay), retypes stored documents of the new types to `OTHER` (as 0790 does) and removes exactly
these registry rows.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0324"
down_revision: str | None = "0611"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FEATURE = "compliance_assist"
FEATURE_TABLE, FEATURE_COLUMN = "ai_feature_settings", "feature"
TABLE = "ai_suggestions"
# The literals of `app.models.ai_suggestion.AISuggestionStatus` (a migration imports nothing).
STATUSES = ("open", "accepted", "dismissed", "superseded")

_BOTH = "ARRAY['export', 'import']::varchar[]"
_EXPORT = "ARRAY['export']::varchar[]"
_IMPORT = "ARRAY['import']::varchar[]"

# (code, name, category, issuer role, directions, expected fields, pack, description, sort order)
DOC_TYPES: tuple[tuple[str, str, str, str | None, str, tuple[str, ...], str, str, int], ...] = (
    (
        "SPEC",
        "Product specification",
        "inspection",
        "supplier",
        _BOTH,
        ("document.number", "document.date", "goods.description"),
        "_global",
        "The agreed specification a product is tested against (limits a CoA is compared with)",
        365,
    ),
    (
        "PRODUCT_CERT",
        "Product certificate",
        "regulatory",
        "certifying_body",
        _BOTH,
        ("certificate.number", "certificate.issue_date", "certificate.issuer", "goods.description"),
        "_global",
        "A certificate a product holds (conformity, GMP, halal, organic...), with its expiry",
        366,
    ),
    (
        "KYC_ID",
        "Identity document (KYC)",
        "internal",
        None,
        _BOTH,
        ("document.number", "document.date", "certificate.issuer"),
        "_global",
        "A person's identity document collected for know-your-customer checks",
        367,
    ),
    (
        "KYC_REGISTRATION",
        "Company registration document (KYC)",
        "internal",
        None,
        _BOTH,
        ("certificate.number", "certificate.issue_date", "certificate.issuer"),
        "_global",
        "A company's incorporation or trade registration, collected for know-your-customer checks",
        368,
    ),
    (
        "KYC_ADDRESS",
        "Proof of address (KYC)",
        "internal",
        None,
        _BOTH,
        ("document.date", "certificate.issuer"),
        "_global",
        "A utility bill, bank letter or similar proving an address, for know-your-customer checks",
        369,
    ),
    (
        "SUPPLIER_BILL",
        "Supplier's bill for goods",
        "commercial",
        "supplier",
        _BOTH,
        ("invoice.number", "invoice.date", "invoice.amount", "invoice.currency", "seller.name"),
        "_global",
        "A supplier's invoice for goods we bought, matched with the purchase order and receipt",
        370,
    ),
    (
        "VENDOR_BILL",
        "Service bill (forwarder, broker)",
        "financial",
        "freight_forwarder",
        _BOTH,
        ("invoice.number", "invoice.date", "invoice.amount", "invoice.currency", "seller.name"),
        "_global",
        "A forwarder's, broker's or other service vendor's invoice, allocated to shipment costs",
        371,
    ),
    (
        "DEAL_CONFIRMATION",
        "FX deal confirmation",
        "financial",
        "bank",
        _BOTH,
        ("document.number", "document.date", "payment.amount", "payment.currency"),
        "_global",
        "The bank's confirmation of a forward contract or other foreign exchange deal",
        372,
    ),
    (
        "GUARANTEE",
        "Bank guarantee",
        "financial",
        "bank",
        _BOTH,
        ("document.number", "document.date", "payment.amount", "payment.currency"),
        "_global",
        "A bank guarantee or standby credit issued for a trade (performance, advance payment...)",
        373,
    ),
    (
        "INSURER_LIMIT",
        "Credit insurer's limit decision",
        "insurance",
        "insurer",
        _EXPORT,
        ("document.number", "document.date", "buyer.name", "insurance.currency"),
        "_global",
        "The credit insurer's decision on the limit it covers for one buyer",
        374,
    ),
    (
        "BANK_DISCREPANCY",
        "Bank discrepancy notice",
        "financial",
        "bank",
        _EXPORT,
        ("document.number", "document.date", "lc.number"),
        "_global",
        "The bank's notice of the discrepancies it found in documents presented under a credit",
        375,
    ),
    (
        "BOE_IN",
        "Bill of entry (India)",
        "customs",
        "customs_broker",
        _IMPORT,
        (
            "customs.declaration_number",
            "customs.declaration_date",
            "customs.office",
            "invoice.number",
        ),
        "IN",
        "The import declaration filed on ICEGATE, as assessed",
        376,
    ),
    (
        "CUSTOMS_DRAFT_IN",
        "Draft shipping bill / checklist (India)",
        "customs",
        "customs_broker",
        _EXPORT,
        ("invoice.number", "goods.description", "goods.hs_code"),
        "IN",
        "The broker's checklist of a shipping bill before it is filed, for review field by field",
        377,
    ),
    (
        "PROCEEDS_CERT_IN",
        "Export proceeds certificate (India: e-BRC / FIRA)",
        "financial",
        "bank",
        _EXPORT,
        ("document.number", "document.date", "payment.amount", "payment.currency"),
        "IN",
        "The bank's certificate that export proceeds were realised (e-BRC, FIRA)",
        378,
    ),
    (
        "BOE_AE",
        "Bill of entry (UAE)",
        "customs",
        "customs_broker",
        _IMPORT,
        ("customs.declaration_number", "customs.declaration_date", "invoice.number"),
        "AE",
        "The import declaration (bill of entry) as cleared by UAE customs",
        379,
    ),
    (
        "CUSTOMS_DRAFT_AE",
        "Draft customs declaration (UAE)",
        "customs",
        "customs_broker",
        _BOTH,
        ("invoice.number", "goods.description", "goods.hs_code"),
        "AE",
        "The broker's draft declaration before it is filed, for review field by field",
        380,
    ),
    (
        "CUSTOMS_DRAFT_EU",
        "Draft customs declaration (EU)",
        "customs",
        "customs_broker",
        _BOTH,
        ("invoice.number", "goods.description", "goods.hs_code"),
        "EU",
        "The broker's draft declaration before it is lodged, for review field by field",
        381,
    ),
)
CODES = tuple(row[0] for row in DOC_TYPES)


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _insert_types() -> str:
    rows = []
    for code, name, category, issuer, directions, fields, pack, description, order in DOC_TYPES:
        expected = "ARRAY[" + ", ".join(_q(f) for f in fields) + "]::varchar[]"
        rows.append(
            f"({_q(code)}, {_q(name)}, {_q(category)}, {_q(issuer) if issuer else 'NULL'}, false,"
            f" {directions}, {expected}, {_q(pack)}, {_q(description)}, {order}, true)"
        )
    return (
        "INSERT INTO document_types (code, name, category, default_issuer_role, we_generate,"
        " directions, expected_fields, pack_code, description, sort_order, is_active) VALUES "
        + ", ".join(rows)
        + " ON CONFLICT (code) DO NOTHING"
    )


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", definition)))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _unforced(table: str, statement: str) -> None:
    """A statement over every workspace's rows: FORCE RLS hides them even from the owner, so it
    is lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    current = _live_values(FEATURE_TABLE, FEATURE_COLUMN)
    if FEATURE not in current:
        _set(FEATURE_TABLE, FEATURE_COLUMN, (*current, FEATURE))

    t = TABLE
    op.create_table(
        t,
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
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("field", sa.String(length=120), nullable=True),
        sa.Column("suggested_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("job", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'open'"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.String(length=500), nullable=True),
        sa.CheckConstraint(f"status IN ({_in(STATUSES)})", name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint(
            "jsonb_typeof(evidence) = 'array' AND jsonb_array_length(evidence) > 0",
            name=op.f(f"ck_{t}_evidence_required"),
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name=op.f(f"ck_{t}_confidence_range")
        ),
        sa.CheckConstraint(
            "(status IN ('accepted', 'dismissed')) = (decided_at IS NOT NULL)",
            name=op.f(f"ck_{t}_decided"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "ix_ai_suggestions_subject", t, ["tenant_id", "subject_type", "subject_id", "status"]
    )
    op.create_index("ix_ai_suggestions_tenant_created", t, ["tenant_id", "created_at"])
    for statement in tenant_rls_sql(t):
        op.execute(statement)

    op.execute(_insert_types())


def downgrade() -> None:
    codes = _in(CODES)
    # Deliberate, as in 0790: stored documents become `OTHER` (deleting them would lose customer
    # files and trip the RESTRICT foreign keys of links, sets and filings).
    _unforced(
        "documents",
        f"UPDATE documents SET document_type_code = 'OTHER' WHERE document_type_code IN ({codes})",
    )
    op.execute(f"DELETE FROM document_types WHERE code IN ({codes})")

    op.drop_table(TABLE)
    _unforced(FEATURE_TABLE, f"DELETE FROM {FEATURE_TABLE} WHERE {FEATURE_COLUMN} = '{FEATURE}'")
    current = _live_values(FEATURE_TABLE, FEATURE_COLUMN)
    if FEATURE in current:
        _set(FEATURE_TABLE, FEATURE_COLUMN, tuple(v for v in current if v != FEATURE))
