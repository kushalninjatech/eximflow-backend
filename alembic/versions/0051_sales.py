"""sales (C1): archived drafts, cost sheets, margin approvals, buyer responses, order amendments,
line cancellations, PO acknowledgement, quotation and supplier-PO documents

Revision ID: 0051
Revises: 0053
Create Date: 2026-12-01

ADRs 0086-0089.

- `requirements`, `quotations`, `sales_orders`, `purchase_orders` gain `archived_at` (a draft is
  archived, never deleted; anything further along is cancelled through its transitions).
- `quotations`: `revision_reason` and the margin approval (status, approved margin, note, who,
  when); `sales_orders.amendment_no`; `sales_order_lines.cancelled_qty`;
  `purchase_orders.acknowledged_on`.
- New tenant tables (forced RLS): `quotation_cost_sheets`, `quotation_responses`,
  `quotation_response_lines`, `sales_order_versions`, `sales_order_line_cancellations`.
- Compose: document types `QUOTATION` and `SUPPLIER_PO` (global registry), their subjects
  (`documents.quotation_id`, `generated_documents.quotation_id/purchase_order_id`) and the type
  CHECKs of `generated_documents` and `document_templates`. Those CHECK value lists are extended
  from what the database allows *now* (other modules add types in parallel migrations, e.g.
  `DRAFT` in 0053); the downgrade removes only the two values added here.

The downgrade removes generated documents and templates of the two new types (their files stay:
the `documents` rows are retyped `OTHER`). Rows of every tenant must go, and the owner is subject
to FORCE'd RLS too, so the force is lifted for the duration of the downgrade transaction only, as
in migrations 0023/0025/0026.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0051"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Document types this migration adds to the type CHECKs other modules extend too.
NEW_TYPES = ("QUOTATION", "SUPPLIER_PO")
TYPE_CHECKS = ("generated_documents", "document_templates")
# A quotation line priced from a price list (products-pricing's lookup).
PRICE_SOURCE = "price_list"
HEADERS = ("requirements", "quotations", "sales_orders", "purchase_orders")
TABLES = (
    "quotation_cost_sheets",
    "quotation_responses",
    "quotation_response_lines",
    "sales_order_versions",
    "sales_order_line_cancellations",
)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


COLUMNS = (
    *(f"ALTER TABLE {t} ADD COLUMN archived_at TIMESTAMP WITH TIME ZONE" for t in HEADERS),
    "ALTER TABLE quotations ADD COLUMN revision_reason VARCHAR(500)",
    "ALTER TABLE quotations ADD COLUMN margin_approval_status VARCHAR(16)",
    "ALTER TABLE quotations ADD COLUMN margin_approval_pct NUMERIC(18, 4)",
    "ALTER TABLE quotations ADD COLUMN margin_approval_note VARCHAR(500)",
    "ALTER TABLE quotations ADD COLUMN margin_approval_by UUID",
    "ALTER TABLE quotations ADD COLUMN margin_approval_at TIMESTAMP WITH TIME ZONE",
    """ALTER TABLE quotations ADD CONSTRAINT ck_quotations_margin_approval_status_valid
       CHECK (margin_approval_status IS NULL
              OR margin_approval_status IN ('requested', 'approved', 'rejected'))""",
    """ALTER TABLE quotations ADD CONSTRAINT ck_quotations_margin_approval_has_time
       CHECK ((margin_approval_status IS NULL) = (margin_approval_at IS NULL))""",
    """ALTER TABLE quotations ADD CONSTRAINT ck_quotations_margin_approval_has_pct
       CHECK (margin_approval_status IS DISTINCT FROM 'approved'
              OR margin_approval_pct IS NOT NULL)""",
    "ALTER TABLE sales_orders ADD COLUMN amendment_no INTEGER DEFAULT 0 NOT NULL",
    "ALTER TABLE sales_order_lines ADD COLUMN cancelled_qty NUMERIC(18, 4) DEFAULT 0 NOT NULL",
    """ALTER TABLE sales_order_lines ADD CONSTRAINT ck_sales_order_lines_cancelled_qty_range
       CHECK (cancelled_qty >= 0 AND cancelled_qty <= quantity)""",
    "ALTER TABLE purchase_orders ADD COLUMN acknowledged_on DATE",
    # Compose subjects (ADR 0089).
    "ALTER TABLE documents ADD COLUMN quotation_id UUID",
    """ALTER TABLE documents ADD CONSTRAINT fk_documents_quotation_id_quotations
       FOREIGN KEY (quotation_id) REFERENCES quotations (id) ON DELETE RESTRICT""",
    "CREATE INDEX ix_documents_quotation ON documents (tenant_id, quotation_id)",
    "ALTER TABLE generated_documents ADD COLUMN quotation_id UUID",
    "ALTER TABLE generated_documents ADD COLUMN purchase_order_id UUID",
    """ALTER TABLE generated_documents
       ADD CONSTRAINT fk_generated_documents_quotation_id_quotations
       FOREIGN KEY (quotation_id) REFERENCES quotations (id) ON DELETE CASCADE""",
    """ALTER TABLE generated_documents
       ADD CONSTRAINT fk_generated_documents_purchase_order_id_purchase_orders
       FOREIGN KEY (purchase_order_id) REFERENCES purchase_orders (id) ON DELETE CASCADE""",
    """CREATE INDEX ix_generated_documents_quotation
       ON generated_documents (tenant_id, quotation_id)""",
    """CREATE INDEX ix_generated_documents_purchase_order
       ON generated_documents (tenant_id, purchase_order_id)""",
    "ALTER TABLE generated_documents DROP CONSTRAINT ck_generated_documents_has_subject",
    """ALTER TABLE generated_documents ADD CONSTRAINT ck_generated_documents_has_subject
       CHECK (shipment_id IS NOT NULL OR sales_order_id IS NOT NULL
              OR quotation_id IS NOT NULL OR purchase_order_id IS NOT NULL)""",
)

DDL = (
    """
CREATE TABLE quotation_cost_sheets (
  quotation_id UUID NOT NULL,
  currency VARCHAR(3) NOT NULL,
  margin_pct NUMERIC(18, 4),
  target_incoterm VARCHAR(3),
  lines JSONB NOT NULL,
  elements JSONB NOT NULL,
  fx_rates JSONB NOT NULL,
  incentives JSONB NOT NULL,
  result JSONB NOT NULL,
  computed_at TIMESTAMP WITH TIME ZONE NOT NULL,
  applied_at TIMESTAMP WITH TIME ZONE,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_quotation_cost_sheets PRIMARY KEY (id),
  CONSTRAINT uq_quotation_cost_sheets_quotation_id UNIQUE (quotation_id),
  CONSTRAINT ck_quotation_cost_sheets_currency_format CHECK (currency ~ '^[A-Z]{3}$'),
  CONSTRAINT ck_quotation_cost_sheets_margin_pct_range
    CHECK (margin_pct IS NULL OR (margin_pct > -100 AND margin_pct < 100)),
  CONSTRAINT ck_quotation_cost_sheets_target_incoterm_valid CHECK (target_incoterm IS NULL OR
    target_incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU',
    'DDP')),
  CONSTRAINT fk_quotation_cost_sheets_quotation_id_quotations FOREIGN KEY (quotation_id)
    REFERENCES quotations (id) ON DELETE CASCADE
)
""",
    "CREATE INDEX ix_quotation_cost_sheets_tenant_id ON quotation_cost_sheets (tenant_id)",
    """
CREATE TABLE quotation_responses (
  quotation_id UUID NOT NULL,
  outcome VARCHAR(16) NOT NULL,
  channel VARCHAR(16),
  received_at TIMESTAMP WITH TIME ZONE NOT NULL,
  note TEXT,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_quotation_responses PRIMARY KEY (id),
  CONSTRAINT ck_quotation_responses_outcome_valid
    CHECK (outcome IN ('accepted', 'rejected', 'countered', 'mixed')),
  CONSTRAINT ck_quotation_responses_channel_valid CHECK (channel IS NULL OR
    channel IN ('email', 'whatsapp', 'phone', 'meeting', 'portal', 'other')),
  CONSTRAINT fk_quotation_responses_quotation_id_quotations FOREIGN KEY (quotation_id)
    REFERENCES quotations (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_quotation_responses_quotation
       ON quotation_responses (tenant_id, quotation_id, received_at)""",
    "CREATE INDEX ix_quotation_responses_tenant_id ON quotation_responses (tenant_id)",
    """
CREATE TABLE quotation_response_lines (
  response_id UUID NOT NULL,
  quotation_line_id UUID,
  line_no INTEGER NOT NULL,
  decision VARCHAR(16) NOT NULL,
  counter_unit_price NUMERIC(18, 4),
  counter_quantity NUMERIC(18, 4),
  note VARCHAR(500),
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_quotation_response_lines PRIMARY KEY (id),
  CONSTRAINT uq_quotation_response_lines_line_no UNIQUE (response_id, line_no),
  CONSTRAINT ck_quotation_response_lines_decision_valid
    CHECK (decision IN ('accepted', 'rejected', 'counter')),
  CONSTRAINT ck_quotation_response_lines_line_no_positive CHECK (line_no >= 1),
  CONSTRAINT ck_quotation_response_lines_counter_price_range
    CHECK (counter_unit_price IS NULL OR counter_unit_price >= 0),
  CONSTRAINT ck_quotation_response_lines_counter_quantity_positive
    CHECK (counter_quantity IS NULL OR counter_quantity > 0),
  CONSTRAINT ck_quotation_response_lines_counter_values_only_on_counter
    CHECK (decision = 'counter' OR (counter_unit_price IS NULL AND counter_quantity IS NULL)),
  CONSTRAINT fk_quotation_response_lines_response_id_quotation_responses
    FOREIGN KEY (response_id) REFERENCES quotation_responses (id) ON DELETE CASCADE,
  CONSTRAINT fk_quotation_response_lines_quotation_line_id_quotation_lines
    FOREIGN KEY (quotation_line_id) REFERENCES quotation_lines (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_quotation_response_lines_response_id
       ON quotation_response_lines (response_id)""",
    "CREATE INDEX ix_quotation_response_lines_tenant_id ON quotation_response_lines (tenant_id)",
    """
CREATE TABLE sales_order_versions (
  sales_order_id UUID NOT NULL,
  version_no INTEGER NOT NULL,
  reason VARCHAR(500),
  changes JSONB NOT NULL,
  snapshot JSONB NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_sales_order_versions PRIMARY KEY (id),
  CONSTRAINT uq_sales_order_versions_version_no UNIQUE (sales_order_id, version_no),
  CONSTRAINT ck_sales_order_versions_version_no_non_negative CHECK (version_no >= 0),
  CONSTRAINT ck_sales_order_versions_reason_after_first
    CHECK ((version_no = 0) = (reason IS NULL)),
  CONSTRAINT fk_sales_order_versions_sales_order_id_sales_orders FOREIGN KEY (sales_order_id)
    REFERENCES sales_orders (id) ON DELETE CASCADE
)
""",
    "CREATE INDEX ix_sales_order_versions_tenant_id ON sales_order_versions (tenant_id)",
    """
CREATE TABLE sales_order_line_cancellations (
  sales_order_id UUID NOT NULL,
  sales_order_line_id UUID NOT NULL,
  kind VARCHAR(16) NOT NULL,
  quantity NUMERIC(18, 4) NOT NULL,
  unit VARCHAR(8) NOT NULL,
  reason VARCHAR(500) NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_sales_order_line_cancellations PRIMARY KEY (id),
  CONSTRAINT ck_sales_order_line_cancellations_kind_valid
    CHECK (kind IN ('cancel', 'short_close')),
  CONSTRAINT ck_sales_order_line_cancellations_quantity_positive CHECK (quantity > 0),
  CONSTRAINT fk_sales_order_line_cancellations_sales_order_id_sales_orders
    FOREIGN KEY (sales_order_id) REFERENCES sales_orders (id) ON DELETE CASCADE,
  CONSTRAINT fk_sales_order_line_cancellations_sales_order_line_id_s_0555
    FOREIGN KEY (sales_order_line_id) REFERENCES sales_order_lines (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_sales_order_line_cancellations_sales_order_id
       ON sales_order_line_cancellations (sales_order_id)""",
    """CREATE INDEX ix_sales_order_line_cancellations_sales_order_line_id
       ON sales_order_line_cancellations (sales_order_line_id)""",
    """CREATE INDEX ix_sales_order_line_cancellations_tenant_id
       ON sales_order_line_cancellations (tenant_id)""",
)

DOCUMENT_TYPES = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('QUOTATION', 'Quotation', 'commercial', NULL, true, ARRAY['export', 'import']::varchar[],
   ARRAY['document.date', 'buyer.name', 'seller.name', 'incoterm', 'incoterm.place',
         'payment.terms', 'invoice.currency', 'invoice.amount']::varchar[],
   '_global', 'Our priced offer to a buyer', 5, true),
  ('SUPPLIER_PO', 'Purchase order to supplier', 'commercial', NULL, true,
   ARRAY['export', 'import']::varchar[],
   ARRAY['po.number', 'document.date', 'buyer.name', 'seller.name', 'incoterm',
         'payment.terms', 'invoice.currency', 'invoice.amount']::varchar[],
   '_global', 'Our order to a supplier', 6, true)
ON CONFLICT (code) DO NOTHING
"""


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": f"ck_{table}_{column}_valid", "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set_values(table: str, column: str, values: Sequence[str]) -> None:
    name = f"ck_{table}_{column}_valid"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({_in(values)}))")


def _live_types(table: str) -> tuple[str, ...]:
    return _live_values(table, "document_type_code")


def _set_types(table: str, types: Sequence[str]) -> None:
    _set_values(table, "document_type_code", types)


def upgrade() -> None:
    for stmt in COLUMNS:
        op.execute(stmt)
    for stmt in DDL:
        op.execute(stmt)
    for table in TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
    for table in TYPE_CHECKS:
        live = _live_types(table)
        _set_types(table, (*live, *(t for t in NEW_TYPES if t not in live)))
    sources = _live_values("quotation_lines", "price_source")
    if PRICE_SOURCE not in sources:
        _set_values("quotation_lines", "price_source", (*sources, PRICE_SOURCE))
    op.execute(DOCUMENT_TYPES)


def downgrade() -> None:
    touched = ("generated_documents", "document_templates", "documents", "quotation_lines")
    for table in touched:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"DELETE FROM generated_documents WHERE document_type_code IN ({_in(NEW_TYPES)}) "
        "OR (shipment_id IS NULL AND sales_order_id IS NULL)"
    )
    op.execute(f"DELETE FROM document_templates WHERE document_type_code IN ({_in(NEW_TYPES)})")
    op.execute(
        f"UPDATE documents SET document_type_code = 'OTHER' "
        f"WHERE document_type_code IN ({_in(NEW_TYPES)})"
    )
    op.execute(
        f"UPDATE quotation_lines SET price_source = 'manual' WHERE price_source = '{PRICE_SOURCE}'"
    )
    for table in touched:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    for table in TYPE_CHECKS:
        _set_types(table, tuple(t for t in _live_types(table) if t not in NEW_TYPES))
    _set_values(
        "quotation_lines",
        "price_source",
        tuple(v for v in _live_values("quotation_lines", "price_source") if v != PRICE_SOURCE),
    )
    op.execute(f"DELETE FROM document_types WHERE code IN ({_in(NEW_TYPES)})")
    op.execute("ALTER TABLE generated_documents DROP CONSTRAINT ck_generated_documents_has_subject")
    op.execute(
        "ALTER TABLE generated_documents ADD CONSTRAINT ck_generated_documents_has_subject "
        "CHECK (shipment_id IS NOT NULL OR sales_order_id IS NOT NULL)"
    )
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP INDEX IF EXISTS ix_generated_documents_purchase_order")
    op.execute("DROP INDEX IF EXISTS ix_generated_documents_quotation")
    op.execute("ALTER TABLE generated_documents DROP COLUMN purchase_order_id")
    op.execute("ALTER TABLE generated_documents DROP COLUMN quotation_id")
    op.execute("DROP INDEX IF EXISTS ix_documents_quotation")
    op.execute("ALTER TABLE documents DROP COLUMN quotation_id")
    op.execute("ALTER TABLE purchase_orders DROP COLUMN acknowledged_on")
    op.execute(
        "ALTER TABLE sales_order_lines DROP CONSTRAINT ck_sales_order_lines_cancelled_qty_range"
    )
    op.execute("ALTER TABLE sales_order_lines DROP COLUMN cancelled_qty")
    op.execute("ALTER TABLE sales_orders DROP COLUMN amendment_no")
    for column in (
        "margin_approval_at",
        "margin_approval_by",
        "margin_approval_note",
        "margin_approval_pct",
        "margin_approval_status",
        "revision_reason",
    ):
        op.execute(f"ALTER TABLE quotations DROP COLUMN {column}")
    for table in HEADERS:
        op.execute(f"ALTER TABLE {table} DROP COLUMN archived_at")
