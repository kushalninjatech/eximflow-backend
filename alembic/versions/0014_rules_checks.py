"""rules and checks: rule packs (versioned), requirement rules, dependencies, suggestions, check
rules, check runs, discrepancies, letters of credit (MT700) with parsed 46A/47A and amendments

Revision ID: 0014
Revises: 0011
Create Date: 2026-12-01

ADRs 0032-0034. Every table is tenant data with forced RLS. Published rule-pack versions are
immutable: a trigger refuses UPDATE/DELETE of a published version and any write to the rules and
dependencies that belong to one. The DDL below is a frozen copy of the models at this revision
(CHECK lists included), so later enum changes need their own migration.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0014"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "rule_packs",
    "rule_pack_versions",
    "doc_requirement_rules",
    "document_dependencies",
    "rule_suggestions",
    "letters_of_credit",
    "lc_required_documents",
    "lc_conditions",
    "lc_amendments",
    "check_rules",
    "check_runs",
    "discrepancies",
)

DDL = (
    # ---- rule_packs
    """CREATE TABLE rule_packs (
  code VARCHAR(40) NOT NULL,
  name VARCHAR(200) NOT NULL,
  description TEXT,
  jurisdiction VARCHAR(10) NOT NULL,
  status VARCHAR(16) NOT NULL,
  origin VARCHAR(16) NOT NULL,
  published_version_no INTEGER,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  deleted_at TIMESTAMP WITH TIME ZONE,
  version INTEGER NOT NULL,
  CONSTRAINT pk_rule_packs PRIMARY KEY (id),
  CONSTRAINT ck_rule_packs_status_valid CHECK (status IN ('active', 'archived')),
  CONSTRAINT ck_rule_packs_origin_valid CHECK (origin IN ('starter', 'custom')),
  CONSTRAINT ck_rule_packs_code_format CHECK (code ~ '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,39}$')
)
""",
    """CREATE INDEX ix_rule_packs_tenant_id ON rule_packs (tenant_id)""",
    """CREATE UNIQUE INDEX uq_rule_packs_tenant_code_live ON rule_packs (tenant_id, code) WHERE deleted_at IS NULL""",
    # ---- rule_pack_versions
    """CREATE TABLE rule_pack_versions (
  rule_pack_id UUID NOT NULL,
  version_no INTEGER NOT NULL,
  status VARCHAR(16) NOT NULL,
  notes TEXT,
  published_at TIMESTAMP WITH TIME ZONE,
  published_by UUID,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_rule_pack_versions PRIMARY KEY (id),
  CONSTRAINT ck_rule_pack_versions_status_valid CHECK (status IN ('draft', 'published')),
  CONSTRAINT uq_rule_pack_versions_pack_no UNIQUE (rule_pack_id, version_no),
  CONSTRAINT ck_rule_pack_versions_published_has_time CHECK ((status = 'published') = (published_at IS NOT NULL)),
  CONSTRAINT fk_rule_pack_versions_rule_pack_id_rule_packs FOREIGN KEY(rule_pack_id) REFERENCES rule_packs (id) ON DELETE RESTRICT
)
""",
    """CREATE INDEX ix_rule_pack_versions_rule_pack_id ON rule_pack_versions (rule_pack_id)""",
    """CREATE INDEX ix_rule_pack_versions_tenant_id ON rule_pack_versions (tenant_id)""",
    """CREATE UNIQUE INDEX uq_rule_pack_versions_one_draft ON rule_pack_versions (rule_pack_id) WHERE status = 'draft'""",
    # ---- doc_requirement_rules
    """CREATE TABLE doc_requirement_rules (
  rule_pack_version_id UUID NOT NULL,
  position INTEGER NOT NULL,
  rule_key VARCHAR(100) NOT NULL,
  name VARCHAR(200) NOT NULL,
  document_type_code VARCHAR(32) NOT NULL,
  side VARCHAR(16) NOT NULL,
  conditions JSONB NOT NULL,
  provider VARCHAR(24) NOT NULL,
  needed_by_stage VARCHAR(16) NOT NULL,
  level VARCHAR(16) NOT NULL,
  lead_time_days INTEGER,
  priority INTEGER NOT NULL,
  note TEXT,
  source_citation TEXT,
  is_active BOOLEAN NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_doc_requirement_rules PRIMARY KEY (id),
  CONSTRAINT ck_doc_requirement_rules_side_valid CHECK (side IN ('origin', 'destination', 'any')),
  CONSTRAINT ck_doc_requirement_rules_provider_valid CHECK (provider IN ('seller', 'buyer', 'supplier', 'forwarder', 'carrier', 'broker', 'authority', 'inspection_agency', 'insurer', 'bank', 'us')),
  CONSTRAINT ck_doc_requirement_rules_needed_by_stage_valid CHECK (needed_by_stage IN ('planning', 'booking', 'docs', 'customs', 'at_sea', 'arrived', 'payment')),
  CONSTRAINT ck_doc_requirement_rules_level_valid CHECK (level IN ('mandatory', 'conditional')),
  CONSTRAINT uq_doc_requirement_rules_version_key UNIQUE (rule_pack_version_id, rule_key),
  CONSTRAINT ck_doc_requirement_rules_conditions_object CHECK (jsonb_typeof(conditions) = 'object'),
  CONSTRAINT ck_doc_requirement_rules_lead_time_range CHECK (lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 365),
  CONSTRAINT fk_doc_requirement_rules_rule_pack_version_id_rule_pack_1ef8 FOREIGN KEY(rule_pack_version_id) REFERENCES rule_pack_versions (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_doc_requirement_rules_rule_pack_version_id ON doc_requirement_rules (rule_pack_version_id)""",
    """CREATE INDEX ix_doc_requirement_rules_tenant_id ON doc_requirement_rules (tenant_id)""",
    # ---- document_dependencies
    """CREATE TABLE document_dependencies (
  rule_pack_version_id UUID NOT NULL,
  document_type_code VARCHAR(32) NOT NULL,
  depends_on_type_code VARCHAR(32) NOT NULL,
  kind VARCHAR(24) NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_document_dependencies PRIMARY KEY (id),
  CONSTRAINT ck_document_dependencies_kind_valid CHECK (kind IN ('needs_data', 'needs_issued', 'needs_copy_attached')),
  CONSTRAINT uq_document_dependencies_edge UNIQUE (rule_pack_version_id, document_type_code, depends_on_type_code),
  CONSTRAINT ck_document_dependencies_not_self CHECK (document_type_code <> depends_on_type_code),
  CONSTRAINT fk_document_dependencies_rule_pack_version_id_rule_pack_c2d1 FOREIGN KEY(rule_pack_version_id) REFERENCES rule_pack_versions (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_document_dependencies_rule_pack_version_id ON document_dependencies (rule_pack_version_id)""",
    """CREATE INDEX ix_document_dependencies_tenant_id ON document_dependencies (tenant_id)""",
    # ---- rule_suggestions
    """CREATE TABLE rule_suggestions (
  rule_pack_id UUID,
  title VARCHAR(300) NOT NULL,
  proposed_rule JSONB NOT NULL,
  evidence JSONB NOT NULL,
  source VARCHAR(16) NOT NULL,
  confidence NUMERIC(5, 4),
  status VARCHAR(16) NOT NULL,
  decided_by UUID,
  decided_at TIMESTAMP WITH TIME ZONE,
  decision_note TEXT,
  accepted_version_id UUID,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_rule_suggestions PRIMARY KEY (id),
  CONSTRAINT ck_rule_suggestions_status_valid CHECK (status IN ('proposed', 'accepted', 'rejected')),
  CONSTRAINT ck_rule_suggestions_source_valid CHECK (source IN ('ai', 'feedback', 'manual')),
  CONSTRAINT ck_rule_suggestions_evidence_array CHECK (jsonb_typeof(evidence) = 'array'),
  CONSTRAINT ck_rule_suggestions_confidence_range CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
  CONSTRAINT ck_rule_suggestions_decided_when_not_proposed CHECK ((status = 'proposed') = (decided_at IS NULL)),
  CONSTRAINT fk_rule_suggestions_rule_pack_id_rule_packs FOREIGN KEY(rule_pack_id) REFERENCES rule_packs (id) ON DELETE SET NULL,
  CONSTRAINT fk_rule_suggestions_accepted_version_id_rule_pack_versions FOREIGN KEY(accepted_version_id) REFERENCES rule_pack_versions (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_rule_suggestions_status ON rule_suggestions (status, created_at)""",
    """CREATE INDEX ix_rule_suggestions_tenant_id ON rule_suggestions (tenant_id)""",
    # ---- letters_of_credit
    """CREATE TABLE letters_of_credit (
  shipment_id UUID,
  sales_order_id UUID,
  status VARCHAR(24) NOT NULL,
  lc_number VARCHAR(35) NOT NULL,
  sequence VARCHAR(10),
  form VARCHAR(100),
  issue_date DATE,
  applicable_rules VARCHAR(100),
  expiry_date DATE NOT NULL,
  expiry_place VARCHAR(100),
  issuing_bank TEXT,
  applicant TEXT,
  beneficiary TEXT,
  currency VARCHAR(3) NOT NULL,
  amount NUMERIC(18, 4) NOT NULL,
  tolerance_plus_pct NUMERIC(5, 2) NOT NULL,
  tolerance_minus_pct NUMERIC(5, 2) NOT NULL,
  additional_amounts TEXT,
  available_with_by TEXT,
  draft_terms TEXT,
  drawee TEXT,
  mixed_payment TEXT,
  deferred_payment TEXT,
  partial_shipments VARCHAR(16),
  partial_shipments_text TEXT,
  transhipment VARCHAR(16),
  transhipment_text TEXT,
  place_of_receipt TEXT,
  port_of_loading TEXT,
  port_of_discharge TEXT,
  final_destination TEXT,
  latest_shipment_date DATE,
  shipment_period TEXT,
  goods_description TEXT,
  documents_required_text TEXT,
  additional_conditions_text TEXT,
  charges TEXT,
  presentation_days INTEGER NOT NULL,
  presentation_text TEXT,
  confirmation VARCHAR(100),
  reimbursing_bank TEXT,
  advise_through TEXT,
  instructions TEXT,
  sender_to_receiver TEXT,
  raw_text TEXT NOT NULL,
  tags JSONB NOT NULL,
  parse_warnings TEXT[] NOT NULL,
  amendment_count INTEGER NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_letters_of_credit PRIMARY KEY (id),
  CONSTRAINT ck_letters_of_credit_status_valid CHECK (status IN ('draft_received', 'received', 'under_review', 'amendment_requested', 'accepted', 'utilized', 'expired', 'closed')),
  CONSTRAINT ck_letters_of_credit_partial_shipments_valid CHECK (partial_shipments IS NULL OR partial_shipments IN ('allowed', 'not_allowed', 'conditional')),
  CONSTRAINT ck_letters_of_credit_transhipment_valid CHECK (transhipment IS NULL OR transhipment IN ('allowed', 'not_allowed', 'conditional')),
  CONSTRAINT uq_letters_of_credit_tenant_number UNIQUE (tenant_id, lc_number),
  CONSTRAINT ck_letters_of_credit_currency_iso CHECK (currency ~ '^[A-Z]{3}$'),
  CONSTRAINT ck_letters_of_credit_amount_not_negative CHECK (amount >= 0),
  CONSTRAINT ck_letters_of_credit_tolerance_range CHECK (tolerance_plus_pct BETWEEN 0 AND 100 AND tolerance_minus_pct BETWEEN 0 AND 100),
  CONSTRAINT ck_letters_of_credit_presentation_days_range CHECK (presentation_days BETWEEN 0 AND 365)
)
""",
    """CREATE INDEX ix_letters_of_credit_shipment_id ON letters_of_credit (shipment_id)""",
    """CREATE INDEX ix_letters_of_credit_tenant_id ON letters_of_credit (tenant_id)""",
    # ---- lc_required_documents
    """CREATE TABLE lc_required_documents (
  lc_id UUID NOT NULL,
  position INTEGER NOT NULL,
  document_type_code VARCHAR(32) NOT NULL,
  originals INTEGER,
  copies INTEGER,
  full_set BOOLEAN NOT NULL,
  issuer TEXT,
  required_fields JSONB NOT NULL,
  is_risky BOOLEAN NOT NULL,
  raw_clause TEXT NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_lc_required_documents PRIMARY KEY (id),
  CONSTRAINT uq_lc_required_documents_position UNIQUE (lc_id, position),
  CONSTRAINT ck_lc_required_documents_fields_object CHECK (jsonb_typeof(required_fields) = 'object'),
  CONSTRAINT fk_lc_required_documents_lc_id_letters_of_credit FOREIGN KEY(lc_id) REFERENCES letters_of_credit (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_lc_required_documents_lc_id ON lc_required_documents (lc_id)""",
    """CREATE INDEX ix_lc_required_documents_tenant_id ON lc_required_documents (tenant_id)""",
    # ---- lc_conditions
    """CREATE TABLE lc_conditions (
  lc_id UUID NOT NULL,
  position INTEGER NOT NULL,
  applies_to VARCHAR(32)[] NOT NULL,
  kind VARCHAR(32) NOT NULL,
  params JSONB NOT NULL,
  is_risky BOOLEAN NOT NULL,
  raw_clause TEXT NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_lc_conditions PRIMARY KEY (id),
  CONSTRAINT ck_lc_conditions_kind_valid CHECK (kind IN ('must_show_field', 'docs_before_issue_date', 'third_party_documents', 'discrepancy_fee', 'language', 'vessel_age', 'quantity_tolerance', 'not_acceptable', 'applicant_controlled', 'other')),
  CONSTRAINT uq_lc_conditions_position UNIQUE (lc_id, position),
  CONSTRAINT ck_lc_conditions_params_object CHECK (jsonb_typeof(params) = 'object'),
  CONSTRAINT fk_lc_conditions_lc_id_letters_of_credit FOREIGN KEY(lc_id) REFERENCES letters_of_credit (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_lc_conditions_lc_id ON lc_conditions (lc_id)""",
    """CREATE INDEX ix_lc_conditions_tenant_id ON lc_conditions (tenant_id)""",
    # ---- lc_amendments
    """CREATE TABLE lc_amendments (
  lc_id UUID NOT NULL,
  amendment_no INTEGER NOT NULL,
  date_of_amendment DATE,
  raw_text TEXT NOT NULL,
  changes JSONB NOT NULL,
  unsupported_tags VARCHAR(8)[] NOT NULL,
  status VARCHAR(16) NOT NULL,
  decided_by UUID,
  decided_at TIMESTAMP WITH TIME ZONE,
  decision_note TEXT,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_lc_amendments PRIMARY KEY (id),
  CONSTRAINT ck_lc_amendments_status_valid CHECK (status IN ('pending', 'accepted', 'rejected')),
  CONSTRAINT uq_lc_amendments_number UNIQUE (lc_id, amendment_no),
  CONSTRAINT ck_lc_amendments_changes_object CHECK (jsonb_typeof(changes) = 'object'),
  CONSTRAINT ck_lc_amendments_decided_has_person CHECK ((status = 'pending') = (decided_by IS NULL)),
  CONSTRAINT fk_lc_amendments_lc_id_letters_of_credit FOREIGN KEY(lc_id) REFERENCES letters_of_credit (id) ON DELETE CASCADE
)
""",
    """CREATE INDEX ix_lc_amendments_lc_id ON lc_amendments (lc_id)""",
    """CREATE INDEX ix_lc_amendments_tenant_id ON lc_amendments (tenant_id)""",
    # ---- check_rules
    """CREATE TABLE check_rules (
  rule_key VARCHAR(100) NOT NULL,
  name VARCHAR(200) NOT NULL,
  field_key VARCHAR(80) NOT NULL,
  sources VARCHAR(40)[] NOT NULL,
  operator VARCHAR(24) NOT NULL,
  params JSONB NOT NULL,
  only_when_lc BOOLEAN NOT NULL,
  severity VARCHAR(16) NOT NULL,
  reference VARCHAR(200),
  is_active BOOLEAN NOT NULL,
  origin VARCHAR(16) NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  version INTEGER NOT NULL,
  CONSTRAINT pk_check_rules PRIMARY KEY (id),
  CONSTRAINT ck_check_rules_operator_valid CHECK (operator IN ('exact', 'normalized_text', 'fuzzy_text', 'numeric_tolerance', 'as_set', 'date_order', 'presence', 'lc_term', 'consistency')),
  CONSTRAINT ck_check_rules_severity_valid CHECK (severity IN ('blocking', 'warning', 'info')),
  CONSTRAINT ck_check_rules_origin_valid CHECK (origin IN ('starter', 'custom')),
  CONSTRAINT uq_check_rules_tenant_key UNIQUE (tenant_id, rule_key),
  CONSTRAINT ck_check_rules_has_sources CHECK (cardinality(sources) >= 1),
  CONSTRAINT ck_check_rules_params_object CHECK (jsonb_typeof(params) = 'object')
)
""",
    """CREATE INDEX ix_check_rules_tenant_id ON check_rules (tenant_id)""",
    # ---- check_runs
    """CREATE TABLE check_runs (
  shipment_id UUID NOT NULL,
  lc_id UUID,
  trigger VARCHAR(24) NOT NULL,
  as_of DATE NOT NULL,
  started_at TIMESTAMP WITH TIME ZONE NOT NULL,
  finished_at TIMESTAMP WITH TIME ZONE NOT NULL,
  rules_source VARCHAR(16) NOT NULL,
  rules_evaluated INTEGER NOT NULL,
  blocking_count INTEGER NOT NULL,
  warning_count INTEGER NOT NULL,
  info_count INTEGER NOT NULL,
  inputs JSONB NOT NULL,
  input_sha256 VARCHAR(64) NOT NULL,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  created_by UUID,
  updated_by UUID,
  CONSTRAINT pk_check_runs PRIMARY KEY (id),
  CONSTRAINT ck_check_runs_trigger_valid CHECK (trigger IN ('manual', 'document_received', 'pre_presentation', 'scheduled')),
  CONSTRAINT ck_check_runs_rules_source_valid CHECK (rules_source IN ('tenant', 'starter')),
  CONSTRAINT fk_check_runs_lc_id_letters_of_credit FOREIGN KEY(lc_id) REFERENCES letters_of_credit (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_check_runs_shipment ON check_runs (shipment_id, created_at)""",
    """CREATE INDEX ix_check_runs_tenant_id ON check_runs (tenant_id)""",
    # ---- discrepancies
    """CREATE TABLE discrepancies (
  shipment_id UUID NOT NULL,
  check_run_id UUID NOT NULL,
  last_check_run_id UUID NOT NULL,
  check_rule_id UUID,
  rule_key VARCHAR(100) NOT NULL,
  rule_name VARCHAR(200) NOT NULL,
  field_key VARCHAR(80) NOT NULL,
  operator VARCHAR(24) NOT NULL,
  severity VARCHAR(16) NOT NULL,
  reference VARCHAR(200),
  subject_source VARCHAR(80),
  sources JSONB NOT NULL,
  explanation TEXT NOT NULL,
  suggested_fix TEXT,
  fingerprint VARCHAR(32) NOT NULL,
  status VARCHAR(16) NOT NULL,
  resolved_by UUID,
  resolved_at TIMESTAMP WITH TIME ZONE,
  resolution_note TEXT,
  id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
  CONSTRAINT pk_discrepancies PRIMARY KEY (id),
  CONSTRAINT ck_discrepancies_severity_valid CHECK (severity IN ('blocking', 'warning', 'info')),
  CONSTRAINT ck_discrepancies_status_valid CHECK (status IN ('open', 'accepted', 'dismissed', 'fixed')),
  CONSTRAINT uq_discrepancies_shipment_fingerprint UNIQUE (tenant_id, shipment_id, fingerprint),
  CONSTRAINT ck_discrepancies_sources_array CHECK (jsonb_typeof(sources) = 'array'),
  CONSTRAINT ck_discrepancies_decided_has_person CHECK ((status IN ('accepted', 'dismissed')) = (resolved_by IS NOT NULL)),
  CONSTRAINT fk_discrepancies_check_run_id_check_runs FOREIGN KEY(check_run_id) REFERENCES check_runs (id) ON DELETE CASCADE,
  CONSTRAINT fk_discrepancies_last_check_run_id_check_runs FOREIGN KEY(last_check_run_id) REFERENCES check_runs (id) ON DELETE CASCADE,
  CONSTRAINT fk_discrepancies_check_rule_id_check_rules FOREIGN KEY(check_rule_id) REFERENCES check_rules (id) ON DELETE SET NULL
)
""",
    """CREATE INDEX ix_discrepancies_check_run_id ON discrepancies (check_run_id)""",
    """CREATE INDEX ix_discrepancies_shipment_status ON discrepancies (shipment_id, status)""",
    """CREATE INDEX ix_discrepancies_tenant_id ON discrepancies (tenant_id)""",
)

IMMUTABLE_VERSIONS = (
    """
    CREATE FUNCTION rule_pack_version_frozen() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public, pg_temp AS $fn$
    BEGIN
      IF OLD.status = 'published' THEN
        RAISE EXCEPTION 'rule pack version % is published and cannot change', OLD.id
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $fn$
    """,
    """
    CREATE TRIGGER rule_pack_versions_frozen
    BEFORE UPDATE OR DELETE ON rule_pack_versions
    FOR EACH ROW EXECUTE FUNCTION rule_pack_version_frozen()
    """,
    # Rules and dependencies of a published version: no insert, update or delete.
    """
    CREATE FUNCTION rule_pack_content_frozen() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public, pg_temp AS $fn$
    DECLARE
      version_ids uuid[];
    BEGIN
      IF TG_OP = 'INSERT' THEN
        version_ids := ARRAY[NEW.rule_pack_version_id];
      ELSIF TG_OP = 'DELETE' THEN
        version_ids := ARRAY[OLD.rule_pack_version_id];
      ELSE
        version_ids := ARRAY[OLD.rule_pack_version_id, NEW.rule_pack_version_id];
      END IF;
      IF EXISTS (
        SELECT 1 FROM rule_pack_versions v
        WHERE v.id = ANY(version_ids) AND v.status = 'published'
      ) THEN
        RAISE EXCEPTION 'rules of a published rule pack version cannot change'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $fn$
    """,
    """
    CREATE TRIGGER doc_requirement_rules_frozen
    BEFORE INSERT OR UPDATE OR DELETE ON doc_requirement_rules
    FOR EACH ROW EXECUTE FUNCTION rule_pack_content_frozen()
    """,
    """
    CREATE TRIGGER document_dependencies_frozen
    BEFORE INSERT OR UPDATE OR DELETE ON document_dependencies
    FOR EACH ROW EXECUTE FUNCTION rule_pack_content_frozen()
    """,
)


def upgrade() -> None:
    for stmt in DDL:
        op.execute(stmt)
    for stmt in IMMUTABLE_VERSIONS:
        op.execute(stmt)
    for table in TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP FUNCTION IF EXISTS rule_pack_content_frozen()")
    op.execute("DROP FUNCTION IF EXISTS rule_pack_version_frozen()")
