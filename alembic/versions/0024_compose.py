"""compose: document templates, generated documents, follow-ups

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-01

ADRs 0052-0054. Four tenant tables under forced RLS, plus one global registry row: the LC
presentation cover letter (`LC_COVER`) becomes a document type so generated cover letters are
stored like every other document.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("document_templates", "generated_documents", "follow_ups", "follow_up_steps")

DDL: tuple[str, ...] = (
    # ---- document_templates
    """CREATE TABLE document_templates (
  document_type_code VARCHAR(32) NOT NULL,
  variant VARCHAR(40) NOT NULL,
  locale VARCHAR(8) NOT NULL,
  name VARCHAR(200) NOT NULL,
  description TEXT,
  source TEXT NOT NULL,
  letterhead_lines VARCHAR(300)[] NOT NULL,
  logo_document_id UUID,
  is_default BOOLEAN NOT NULL,
  is_active BOOLEAN NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  deleted_at TIMESTAMP WITH TIME ZONE,
  version INTEGER NOT NULL,
  CONSTRAINT pk_document_templates PRIMARY KEY (id),
  CONSTRAINT ck_document_templates_document_type_code_valid CHECK (document_type_code IN ('PI', 'CI', 'PL', 'SI', 'VGM', 'COO', 'DGD', 'INS', 'LC_COVER')),
  CONSTRAINT ck_document_templates_variant_format CHECK (variant ~ '^[a-z0-9][a-z0-9_-]{0,39}$'),
  CONSTRAINT ck_document_templates_locale_format CHECK (locale ~ '^[a-z]{2}(-[A-Z]{2})?$'),
  CONSTRAINT ck_document_templates_source_size CHECK (length(source) BETWEEN 1 AND 200000),
  CONSTRAINT fk_document_templates_logo_document_id_documents FOREIGN KEY(logo_document_id) REFERENCES documents (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_document_templates_tenant_id ON document_templates (tenant_id)""",
    """CREATE UNIQUE INDEX uq_document_templates_default_live ON document_templates (tenant_id, document_type_code, locale) WHERE is_default AND deleted_at IS NULL""",
    """CREATE UNIQUE INDEX uq_document_templates_key_live ON document_templates (tenant_id, document_type_code, variant, locale) WHERE deleted_at IS NULL""",
    # ---- generated_documents
    """CREATE TABLE generated_documents (
  document_id UUID NOT NULL,
  lineage_id UUID NOT NULL,
  document_type_code VARCHAR(32) NOT NULL,
  shipment_id UUID,
  sales_order_id UUID,
  doc_number VARCHAR(100) NOT NULL,
  doc_date DATE NOT NULL,
  status VARCHAR(16) NOT NULL,
  template_id UUID,
  template_ref VARCHAR(120) NOT NULL,
  variant VARCHAR(40) NOT NULL,
  locale VARCHAR(8) NOT NULL,
  context JSONB NOT NULL,
  context_sha256 VARCHAR(64) NOT NULL,
  html TEXT NOT NULL,
  fields JSONB NOT NULL,
  check_run_id UUID,
  blocking_count INTEGER NOT NULL,
  findings JSONB NOT NULL,
  approval_id UUID,
  ai_run_id UUID,
  ai_explanation TEXT,
  issued_at TIMESTAMP WITH TIME ZONE,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_generated_documents PRIMARY KEY (id),
  CONSTRAINT ck_generated_documents_document_type_code_valid CHECK (document_type_code IN ('PI', 'CI', 'PL', 'SI', 'VGM', 'COO', 'DGD', 'INS', 'LC_COVER')),
  CONSTRAINT ck_generated_documents_status_valid CHECK (status IN ('proposed', 'blocked', 'issued', 'rejected', 'superseded')),
  CONSTRAINT ck_generated_documents_has_subject CHECK (shipment_id IS NOT NULL OR sales_order_id IS NOT NULL),
  CONSTRAINT ck_generated_documents_context_sha256_format CHECK (context_sha256 ~ '^[0-9a-f]{64}$'),
  CONSTRAINT ck_generated_documents_blocking_count_not_negative CHECK (blocking_count >= 0),
  CONSTRAINT uq_generated_documents_document_id UNIQUE (document_id),
  CONSTRAINT fk_generated_documents_document_id_documents FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE,
  CONSTRAINT fk_generated_documents_shipment_id_shipments FOREIGN KEY(shipment_id) REFERENCES shipments (id) ON DELETE CASCADE,
  CONSTRAINT fk_generated_documents_sales_order_id_sales_orders FOREIGN KEY(sales_order_id) REFERENCES sales_orders (id) ON DELETE CASCADE,
  CONSTRAINT fk_generated_documents_template_id_document_templates FOREIGN KEY(template_id) REFERENCES document_templates (id) ON DELETE SET NULL,
  CONSTRAINT fk_generated_documents_check_run_id_check_runs FOREIGN KEY(check_run_id) REFERENCES check_runs (id) ON DELETE SET NULL,
  CONSTRAINT fk_generated_documents_approval_id_approvals FOREIGN KEY(approval_id) REFERENCES approvals (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_generated_documents_approval_id ON generated_documents (approval_id)""",
    """CREATE INDEX ix_generated_documents_lineage_id ON generated_documents (lineage_id)""",
    """CREATE INDEX ix_generated_documents_sales_order ON generated_documents (tenant_id, sales_order_id)""",
    """CREATE INDEX ix_generated_documents_shipment ON generated_documents (tenant_id, shipment_id, created_at)""",
    """CREATE INDEX ix_generated_documents_tenant_id ON generated_documents (tenant_id)""",
    # ---- follow_ups
    """CREATE TABLE follow_ups (
  kind VARCHAR(24) NOT NULL,
  dedupe_key VARCHAR(200) NOT NULL,
  title VARCHAR(300) NOT NULL,
  item VARCHAR(120) NOT NULL,
  shipment_id UUID,
  subject_type VARCHAR(40),
  subject_id UUID,
  party_id UUID,
  owner_user_id UUID,
  due_at TIMESTAMP WITH TIME ZONE,
  status VARCHAR(16) NOT NULL,
  steps_taken INTEGER NOT NULL,
  next_step VARCHAR(16),
  next_due_at TIMESTAMP WITH TIME ZONE,
  snoozed_until TIMESTAMP WITH TIME ZONE,
  last_step_at TIMESTAMP WITH TIME ZONE,
  last_approval_id UUID,
  stop_reason VARCHAR(500),
  resolved_at TIMESTAMP WITH TIME ZONE,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_follow_ups PRIMARY KEY (id),
  CONSTRAINT ck_follow_ups_kind_valid CHECK (kind IN ('cutoff', 'commitment', 'missing_document')),
  CONSTRAINT ck_follow_ups_status_valid CHECK (status IN ('open', 'snoozed', 'stopped', 'resolved')),
  CONSTRAINT ck_follow_ups_next_step_valid CHECK (next_step IS NULL OR next_step IN ('reminder', 'firmer', 'notify_owner', 'suggest_call')),
  CONSTRAINT ck_follow_ups_steps_taken_not_negative CHECK (steps_taken >= 0),
  CONSTRAINT ck_follow_ups_snooze_has_until CHECK (status <> 'snoozed' OR snoozed_until IS NOT NULL),
  CONSTRAINT fk_follow_ups_shipment_id_shipments FOREIGN KEY(shipment_id) REFERENCES shipments (id) ON DELETE CASCADE,
  CONSTRAINT fk_follow_ups_party_id_parties FOREIGN KEY(party_id) REFERENCES parties (id) ON DELETE SET NULL,
  CONSTRAINT fk_follow_ups_owner_user_id_users FOREIGN KEY(owner_user_id) REFERENCES users (id) ON DELETE SET NULL,
  CONSTRAINT fk_follow_ups_last_approval_id_approvals FOREIGN KEY(last_approval_id) REFERENCES approvals (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_follow_ups_shipment ON follow_ups (tenant_id, shipment_id)""",
    """CREATE INDEX ix_follow_ups_status_due ON follow_ups (tenant_id, status, next_due_at)""",
    """CREATE INDEX ix_follow_ups_tenant_id ON follow_ups (tenant_id)""",
    """CREATE UNIQUE INDEX uq_follow_ups_dedupe_key ON follow_ups (tenant_id, dedupe_key)""",
    # ---- follow_up_steps
    """CREATE TABLE follow_up_steps (
  follow_up_id UUID NOT NULL,
  step_no INTEGER NOT NULL,
  step VARCHAR(16) NOT NULL,
  outcome VARCHAR(16) NOT NULL,
  tone VARCHAR(16),
  channel VARCHAR(16),
  contact_id UUID,
  language VARCHAR(16),
  approval_id UUID,
  route VARCHAR(24),
  reasons TEXT,
  deferred_until TIMESTAMP WITH TIME ZONE,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_follow_up_steps PRIMARY KEY (id),
  CONSTRAINT ck_follow_up_steps_step_valid CHECK (step IN ('reminder', 'firmer', 'notify_owner', 'suggest_call')),
  CONSTRAINT ck_follow_up_steps_outcome_valid CHECK (outcome IN ('drafted', 'owner_notified', 'call_suggested', 'deferred', 'no_recipient', 'skipped')),
  CONSTRAINT ck_follow_up_steps_tone_valid CHECK (tone IS NULL OR tone IN ('warm', 'neutral', 'firm', 'urgent')),
  CONSTRAINT ck_follow_up_steps_channel_valid CHECK (channel IS NULL OR channel IN ('email', 'whatsapp', 'phone', 'portal')),
  CONSTRAINT ck_follow_up_steps_route_valid CHECK (route IS NULL OR route IN ('require_approval', 'auto_with_undo')),
  CONSTRAINT ck_follow_up_steps_step_no_positive CHECK (step_no >= 1),
  CONSTRAINT fk_follow_up_steps_follow_up_id_follow_ups FOREIGN KEY(follow_up_id) REFERENCES follow_ups (id) ON DELETE CASCADE,
  CONSTRAINT fk_follow_up_steps_contact_id_contacts FOREIGN KEY(contact_id) REFERENCES contacts (id) ON DELETE SET NULL,
  CONSTRAINT fk_follow_up_steps_approval_id_approvals FOREIGN KEY(approval_id) REFERENCES approvals (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_follow_up_steps_follow_up_id ON follow_up_steps (follow_up_id)""",
    """CREATE INDEX ix_follow_up_steps_tenant_id ON follow_up_steps (tenant_id)""",
    """CREATE UNIQUE INDEX uq_follow_up_steps_no ON follow_up_steps (follow_up_id, step_no)""",
)

LC_COVER_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('LC_COVER', 'LC presentation cover letter', 'financial', NULL, true,
   ARRAY['export']::varchar[], ARRAY['lc.number', 'invoice.amount', 'invoice.currency']::varchar[],
   '_global', 'Our covering schedule when presenting documents under a letter of credit', 345,
   true)
ON CONFLICT (code) DO NOTHING
"""


def upgrade() -> None:
    for stmt in DDL:
        op.execute(stmt)
    for table in TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
    op.execute(LC_COVER_TYPE)


def downgrade() -> None:
    # Kept while documents of the type exist (forced RLS hides them from this role, so the
    # foreign key decides); migration 0013's downgrade drops the registry anyway.
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'LC_COVER'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
