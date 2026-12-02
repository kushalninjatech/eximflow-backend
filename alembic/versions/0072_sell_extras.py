"""sell extras: buyer purchase orders compared with the quotation, samples, LC terms sheets

Revision ID: 0072
Revises: 0063
Create Date: 2026-12-02

ADRs 0136-0138 (P1-W1, sell-extras).

- `buyer_purchase_orders` + `buyer_po_lines` + `buyer_po_differences` (tenant): a buyer's PO
  captured on a sales order (typed, or read by AI with evidence), compared with the accepted
  quotation; each difference carries a person's decision.
- `samples` + `sample_lines` (tenant): sample requests, dispatch (courier, tracking number),
  feedback, cost and the quotation they led to. `sample` becomes a record subject (files,
  comments, interactions, messages).
- `lc_terms_sheets` (tenant): the LC clauses we can comply with, per sales order; the generated
  document is the new type `LC_TERMS` (global registry row, compose type CHECKs).

CHECK value lists other modules extend too are extended from what the database allows *now*, and
the downgrade removes only the values added here (rows that need them go first).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0072"
down_revision: str | None = "0063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "samples",
    "sample_lines",
    "buyer_purchase_orders",
    "buyer_po_lines",
    "buyer_po_differences",
    "lc_terms_sheets",
)

DDL: tuple[str, ...] = (
    """CREATE TABLE samples (
  ref VARCHAR(64) NOT NULL,
  status VARCHAR(16) NOT NULL,
  customer_id UUID NOT NULL,
  requirement_id UUID,
  requested_on DATE NOT NULL,
  required_by DATE,
  purpose VARCHAR(500),
  ship_to TEXT,
  notes TEXT,
  prepared_on DATE,
  courier_name VARCHAR(120),
  tracking_number VARCHAR(100),
  dispatched_on DATE,
  feedback_due_on DATE,
  feedback_outcome VARCHAR(16),
  feedback_notes TEXT,
  feedback_on DATE,
  quotation_id UUID,
  cost_currency VARCHAR(3),
  goods_cost NUMERIC(18, 4),
  courier_cost NUMERIC(18, 4),
  status_reason VARCHAR(500),
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  archived_at TIMESTAMP WITH TIME ZONE,
  CONSTRAINT pk_samples PRIMARY KEY (id),
  CONSTRAINT uq_samples_tenant_ref UNIQUE (tenant_id, ref),
  CONSTRAINT ck_samples_status_valid CHECK (status IN ('requested', 'prepared', 'dispatched', 'approved', 'rejected', 'converted', 'cancelled')),
  CONSTRAINT ck_samples_feedback_outcome_valid CHECK (feedback_outcome IS NULL OR feedback_outcome IN ('approved', 'rejected')),
  CONSTRAINT ck_samples_dispatch_recorded CHECK (status NOT IN ('dispatched', 'approved', 'rejected', 'converted') OR (dispatched_on IS NOT NULL AND courier_name IS NOT NULL)),
  CONSTRAINT ck_samples_feedback_has_date CHECK ((feedback_outcome IS NULL) = (feedback_on IS NULL)),
  CONSTRAINT ck_samples_feedback_recorded CHECK (status NOT IN ('approved', 'rejected', 'converted') OR feedback_outcome IS NOT NULL),
  CONSTRAINT ck_samples_converted_quote CHECK (status <> 'converted' OR quotation_id IS NOT NULL),
  CONSTRAINT ck_samples_cost_currency_format CHECK (cost_currency IS NULL OR cost_currency ~ '^[A-Z]{3}$'),
  CONSTRAINT ck_samples_costs_have_currency CHECK ((goods_cost IS NULL AND courier_cost IS NULL) OR cost_currency IS NOT NULL),
  CONSTRAINT ck_samples_goods_cost_non_negative CHECK (goods_cost IS NULL OR goods_cost >= 0),
  CONSTRAINT ck_samples_courier_cost_non_negative CHECK (courier_cost IS NULL OR courier_cost >= 0),
  CONSTRAINT ck_samples_required_after_request CHECK (required_by IS NULL OR required_by >= requested_on),
  CONSTRAINT fk_samples_customer_id_parties FOREIGN KEY(customer_id) REFERENCES parties (id) ON DELETE RESTRICT,
  CONSTRAINT fk_samples_requirement_id_requirements FOREIGN KEY(requirement_id) REFERENCES requirements (id) ON DELETE RESTRICT,
  CONSTRAINT fk_samples_quotation_id_quotations FOREIGN KEY(quotation_id) REFERENCES quotations (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_samples_board ON samples (tenant_id, status, created_at)""",
    """CREATE INDEX ix_samples_customer_id ON samples (customer_id)""",
    """CREATE INDEX ix_samples_quotation_id ON samples (quotation_id)""",
    """CREATE INDEX ix_samples_ref_trgm ON samples USING gin (ref gin_trgm_ops)""",
    """CREATE INDEX ix_samples_requirement_id ON samples (requirement_id)""",
    """CREATE INDEX ix_samples_tenant_id ON samples (tenant_id)""",
    """CREATE TABLE sample_lines (
  sample_id UUID NOT NULL,
  line_no INTEGER NOT NULL,
  product_id UUID,
  description VARCHAR(1000) NOT NULL,
  quantity NUMERIC(18, 4) NOT NULL,
  unit VARCHAR(8) NOT NULL,
  notes VARCHAR(500),
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_sample_lines PRIMARY KEY (id),
  CONSTRAINT uq_sample_lines_line_no UNIQUE (sample_id, line_no),
  CONSTRAINT ck_sample_lines_line_no_positive CHECK (line_no >= 1),
  CONSTRAINT ck_sample_lines_quantity_positive CHECK (quantity > 0),
  CONSTRAINT fk_sample_lines_sample_id_samples FOREIGN KEY(sample_id) REFERENCES samples (id) ON DELETE CASCADE,
  CONSTRAINT fk_sample_lines_product_id_products FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_sample_lines_product_id ON sample_lines (product_id)""",
    """CREATE INDEX ix_sample_lines_sample_id ON sample_lines (sample_id)""",
    """CREATE INDEX ix_sample_lines_tenant_id ON sample_lines (tenant_id)""",
    """CREATE TABLE buyer_purchase_orders (
  sales_order_id UUID NOT NULL,
  revision_no INTEGER NOT NULL,
  status VARCHAR(16) NOT NULL,
  capture_method VARCHAR(8) NOT NULL,
  baseline_kind VARCHAR(16) NOT NULL,
  quotation_id UUID,
  document_id UUID,
  po_number VARCHAR(100),
  po_date DATE,
  currency VARCHAR(3),
  incoterm VARCHAR(3),
  incoterm_place VARCHAR(200),
  payment_terms VARCHAR(500),
  payment_method VARCHAR(16),
  latest_ship_date DATE,
  partial_shipment_allowed BOOLEAN,
  transhipment_allowed BOOLEAN,
  documents_required VARCHAR(200)[] DEFAULT '{}' NOT NULL,
  marking TEXT,
  notes TEXT,
  total_amount NUMERIC(18, 4),
  evidence JSONB DEFAULT '{}' NOT NULL,
  ai_run_id UUID,
  model VARCHAR(80),
  prompt_version VARCHAR(40),
  confidence NUMERIC(5, 4),
  read_issues VARCHAR(80)[] DEFAULT '{}' NOT NULL,
  reviewed_at TIMESTAMP WITH TIME ZONE,
  reviewed_by UUID,
  compared_at TIMESTAMP WITH TIME ZONE,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_buyer_purchase_orders PRIMARY KEY (id),
  CONSTRAINT uq_buyer_purchase_orders_revision UNIQUE (sales_order_id, revision_no),
  CONSTRAINT ck_buyer_purchase_orders_status_valid CHECK (status IN ('current', 'superseded')),
  CONSTRAINT ck_buyer_purchase_orders_capture_method_valid CHECK (capture_method IN ('manual', 'ai')),
  CONSTRAINT ck_buyer_purchase_orders_baseline_kind_valid CHECK (baseline_kind IN ('quotation', 'sales_order')),
  CONSTRAINT ck_buyer_purchase_orders_incoterm_valid CHECK (incoterm IS NULL OR incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')),
  CONSTRAINT ck_buyer_purchase_orders_payment_method_valid CHECK (payment_method IS NULL OR payment_method IN ('advance', 'lc_sight', 'lc_usance', 'cad', 'dp', 'da', 'open_account', 'mixed')),
  CONSTRAINT ck_buyer_purchase_orders_revision_positive CHECK (revision_no >= 1),
  CONSTRAINT ck_buyer_purchase_orders_currency_format CHECK (currency IS NULL OR currency ~ '^[A-Z]{3}$'),
  CONSTRAINT ck_buyer_purchase_orders_total_non_negative CHECK (total_amount IS NULL OR total_amount >= 0),
  CONSTRAINT ck_buyer_purchase_orders_ai_provenance CHECK (capture_method = 'manual' OR (model IS NOT NULL AND prompt_version IS NOT NULL AND confidence IS NOT NULL)),
  CONSTRAINT ck_buyer_purchase_orders_typed_is_reviewed CHECK (capture_method = 'ai' OR reviewed_at IS NOT NULL),
  CONSTRAINT ck_buyer_purchase_orders_confidence_range CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
  CONSTRAINT fk_buyer_purchase_orders_sales_order_id_sales_orders FOREIGN KEY(sales_order_id) REFERENCES sales_orders (id) ON DELETE CASCADE,
  CONSTRAINT fk_buyer_purchase_orders_quotation_id_quotations FOREIGN KEY(quotation_id) REFERENCES quotations (id) ON DELETE SET NULL,
  CONSTRAINT fk_buyer_purchase_orders_document_id_documents FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE SET NULL
)""",
    """CREATE INDEX ix_buyer_purchase_orders_document_id ON buyer_purchase_orders (document_id)""",
    """CREATE INDEX ix_buyer_purchase_orders_sales_order_id ON buyer_purchase_orders (sales_order_id)""",
    """CREATE INDEX ix_buyer_purchase_orders_tenant_id ON buyer_purchase_orders (tenant_id)""",
    """CREATE UNIQUE INDEX uq_buyer_purchase_orders_current ON buyer_purchase_orders (sales_order_id) WHERE status = 'current'""",
    """CREATE TABLE buyer_po_lines (
  buyer_po_id UUID NOT NULL,
  line_no INTEGER NOT NULL,
  description VARCHAR(1000) NOT NULL,
  item_code VARCHAR(100),
  product_id UUID,
  quotation_line_no INTEGER,
  quantity NUMERIC(18, 4) NOT NULL,
  unit VARCHAR(8) NOT NULL,
  unit_price NUMERIC(18, 4),
  amount NUMERIC(18, 4),
  delivery_date DATE,
  evidence JSONB DEFAULT '{}' NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_buyer_po_lines PRIMARY KEY (id),
  CONSTRAINT uq_buyer_po_lines_line_no UNIQUE (buyer_po_id, line_no),
  CONSTRAINT ck_buyer_po_lines_line_no_positive CHECK (line_no >= 1),
  CONSTRAINT ck_buyer_po_lines_quantity_positive CHECK (quantity > 0),
  CONSTRAINT ck_buyer_po_lines_unit_price_non_negative CHECK (unit_price IS NULL OR unit_price >= 0),
  CONSTRAINT ck_buyer_po_lines_amount_non_negative CHECK (amount IS NULL OR amount >= 0),
  CONSTRAINT ck_buyer_po_lines_quotation_line_positive CHECK (quotation_line_no IS NULL OR quotation_line_no >= 1),
  CONSTRAINT fk_buyer_po_lines_buyer_po_id_buyer_purchase_orders FOREIGN KEY(buyer_po_id) REFERENCES buyer_purchase_orders (id) ON DELETE CASCADE,
  CONSTRAINT fk_buyer_po_lines_product_id_products FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_buyer_po_lines_buyer_po_id ON buyer_po_lines (buyer_po_id)""",
    """CREATE INDEX ix_buyer_po_lines_product_id ON buyer_po_lines (product_id)""",
    """CREATE INDEX ix_buyer_po_lines_tenant_id ON buyer_po_lines (tenant_id)""",
    """CREATE TABLE buyer_po_differences (
  buyer_po_id UUID NOT NULL,
  sales_order_id UUID NOT NULL,
  position INTEGER NOT NULL,
  fingerprint VARCHAR(64) NOT NULL,
  code VARCHAR(32) NOT NULL,
  field VARCHAR(80) NOT NULL,
  line_no INTEGER,
  quoted TEXT,
  ordered TEXT,
  severity VARCHAR(8) NOT NULL,
  message VARCHAR(500) NOT NULL,
  status VARCHAR(8) NOT NULL,
  decision VARCHAR(8) NOT NULL,
  decision_note VARCHAR(500),
  decided_by UUID,
  decided_at TIMESTAMP WITH TIME ZONE,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_buyer_po_differences PRIMARY KEY (id),
  CONSTRAINT uq_buyer_po_differences_fingerprint UNIQUE (buyer_po_id, fingerprint),
  CONSTRAINT ck_buyer_po_differences_code_valid CHECK (code IN ('currency', 'incoterm', 'incoterm_place', 'payment_method', 'payment_terms', 'line_not_quoted', 'line_not_ordered', 'line_product', 'line_matched_by_position', 'line_unit', 'line_quantity', 'line_price_lower', 'line_price_higher', 'line_amount', 'total', 'latest_ship_date', 'partial_shipment', 'transhipment', 'document_not_planned', 'document_unknown', 'marking', 'quotation_expired')),
  CONSTRAINT ck_buyer_po_differences_severity_valid CHECK (severity IN ('blocking', 'warning', 'info')),
  CONSTRAINT ck_buyer_po_differences_status_valid CHECK (status IN ('open', 'resolved')),
  CONSTRAINT ck_buyer_po_differences_decision_valid CHECK (decision IN ('pending', 'accepted', 'rejected')),
  CONSTRAINT ck_buyer_po_differences_decision_has_time CHECK ((decision = 'pending') = (decided_at IS NULL)),
  CONSTRAINT ck_buyer_po_differences_fingerprint_format CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
  CONSTRAINT fk_buyer_po_differences_buyer_po_id_buyer_purchase_orders FOREIGN KEY(buyer_po_id) REFERENCES buyer_purchase_orders (id) ON DELETE CASCADE,
  CONSTRAINT fk_buyer_po_differences_sales_order_id_sales_orders FOREIGN KEY(sales_order_id) REFERENCES sales_orders (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_buyer_po_differences_buyer_po_id ON buyer_po_differences (buyer_po_id)""",
    """CREATE INDEX ix_buyer_po_differences_order ON buyer_po_differences (tenant_id, sales_order_id)""",
    """CREATE INDEX ix_buyer_po_differences_tenant_id ON buyer_po_differences (tenant_id)""",
    """CREATE TABLE lc_terms_sheets (
  sales_order_id UUID NOT NULL,
  ref VARCHAR(64) NOT NULL,
  revision_no INTEGER NOT NULL,
  status VARCHAR(16) NOT NULL,
  terms JSONB NOT NULL,
  sources JSONB DEFAULT '{}' NOT NULL,
  notes TEXT,
  document_id UUID,
  sent_at TIMESTAMP WITH TIME ZONE,
  sent_by UUID,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_lc_terms_sheets PRIMARY KEY (id),
  CONSTRAINT uq_lc_terms_sheets_revision UNIQUE (sales_order_id, revision_no),
  CONSTRAINT ck_lc_terms_sheets_status_valid CHECK (status IN ('draft', 'sent', 'superseded')),
  CONSTRAINT ck_lc_terms_sheets_revision_positive CHECK (revision_no >= 1),
  CONSTRAINT ck_lc_terms_sheets_sent_has_time CHECK (status <> 'sent' OR sent_at IS NOT NULL),
  CONSTRAINT fk_lc_terms_sheets_sales_order_id_sales_orders FOREIGN KEY(sales_order_id) REFERENCES sales_orders (id) ON DELETE CASCADE,
  CONSTRAINT fk_lc_terms_sheets_document_id_documents FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE SET NULL
)""",
    """CREATE INDEX ix_lc_terms_sheets_sales_order_id ON lc_terms_sheets (sales_order_id)""",
    """CREATE INDEX ix_lc_terms_sheets_tenant_id ON lc_terms_sheets (tenant_id)""",
    """CREATE UNIQUE INDEX uq_lc_terms_sheets_live ON lc_terms_sheets (sales_order_id) WHERE status IN ('draft', 'sent')""",
)

SUBJECT = "sample"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages")
# Tables whose subject is optional (migration 0053's message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
DOC_TYPE = "LC_TERMS"
DOC_TYPE_TABLES = ("generated_documents", "document_templates")

LC_TERMS_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('LC_TERMS', 'LC terms sheet', 'financial', NULL, true, ARRAY['export']::varchar[],
   ARRAY['document.date', 'buyer.name', 'seller.name', 'invoice.currency',
         'invoice.amount']::varchar[],
   '_global', 'The letter of credit terms we ask the buyer to open, before the LC is issued',
   344, true)
ON CONFLICT (code) DO NOTHING
"""


def _values(table: str, name: str) -> tuple[str, ...]:
    """The values a live `IN (...)` CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": name, "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _check(
    table: str, name: str, column: str, values: Sequence[str], *, nullable: bool = False
) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def _subjects(table: str, *, add: bool, nullable: bool = False) -> None:
    name = f"ck_{table}_subject_type_valid"
    current = _values(table, name)
    values = (
        (*current, *([SUBJECT] if SUBJECT not in current else []))
        if add
        else tuple(v for v in current if v != SUBJECT)
    )
    _check(table, name, "subject_type", values, nullable=nullable)


def _doc_types(table: str, *, add: bool) -> None:
    name = f"ck_{table}_document_type_code_valid"
    current = _values(table, name)
    values = (
        (*current, *([DOC_TYPE] if DOC_TYPE not in current else []))
        if add
        else tuple(v for v in current if v != DOC_TYPE)
    )
    _check(table, name, "document_type_code", values)


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    for statement in DDL:
        op.execute(statement)
    for table in TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)
    for table in SUBJECT_TABLES:
        _subjects(table, add=True)
    for table in NULLABLE_SUBJECT_TABLES:
        _subjects(table, add=True, nullable=True)
    op.execute(LC_TERMS_TYPE)
    for table in DOC_TYPE_TABLES:
        _doc_types(table, add=True)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    # What was recorded about samples goes with them; then exactly this value leaves the CHECKs.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{SUBJECT}'")
    for table in SUBJECT_TABLES:
        _subjects(table, add=False)
    for table in NULLABLE_SUBJECT_TABLES:
        _subjects(table, add=False, nullable=True)
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{SUBJECT}'")
    # Generated terms sheets and their templates go; stored files become `OTHER` documents.
    for table in DOC_TYPE_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code = '{DOC_TYPE}'")
        _doc_types(table, add=False)
    _unforced(
        "documents",
        f"UPDATE documents SET document_type_code = 'OTHER' WHERE document_type_code = '{DOC_TYPE}'",
    )
    op.execute(f"DELETE FROM document_types WHERE code = '{DOC_TYPE}'")
