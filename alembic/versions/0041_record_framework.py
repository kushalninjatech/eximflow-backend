"""record framework: files, tasks, comments, notifications, exports, interactions on any record;
records are archived, not deleted

Revision ID: 0041
Revises: 0031
Create Date: 2026-12-01

ADRs 0074-0076.
- `deleted_at` becomes `archived_at` on every table that had it (parties, contacts, products,
  shipments, document_templates, rule_packs); partial "live" indexes follow the column (Postgres
  keeps index predicates by column, not by name). `party_addresses` and `saved_views` gain
  `archived_at`: their DELETE now archives.
- `tasks` live on any record: `record_type`/`record_id` (backfilled from `shipment_id`), plus
  priority, a reminder time, a version and `archived_at`; checklist items in their own table.
- New tenant tables (forced RLS): task_checklist_items, comments, comment_revisions, file_links,
  interactions, notifications, notification_preferences, exports.
- Trigram indexes on the numbers of quotations, sales orders, purchase orders and invoices for
  search and lookup by reference.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0041"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RENAMED = ("parties", "contacts", "products", "shipments", "document_templates", "rule_packs")
GAINS_ARCHIVE = ("party_addresses", "saved_views")
NEW_TABLES = (
    "task_checklist_items",
    "comments",
    "comment_revisions",
    "file_links",
    "interactions",
    "notifications",
    "notification_preferences",
    "exports",
)
REF_TRGM = ("quotations", "sales_orders", "purchase_orders", "invoices")

CREATE = [
    """CREATE TABLE task_checklist_items (
	task_id UUID NOT NULL,
	position INTEGER NOT NULL,
	label VARCHAR(300) NOT NULL,
	done BOOLEAN NOT NULL,
	done_at TIMESTAMP WITH TIME ZONE,
	done_by UUID,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_task_checklist_items PRIMARY KEY (id),
	CONSTRAINT fk_task_checklist_items_task_id_tasks FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_task_checklist_items_task ON task_checklist_items (task_id, position)""",
    """CREATE INDEX ix_task_checklist_items_tenant_id ON task_checklist_items (tenant_id)""",
    """CREATE TABLE comments (
	subject_type VARCHAR(40) NOT NULL,
	subject_id UUID NOT NULL,
	author_id UUID NOT NULL,
	body TEXT NOT NULL,
	mentioned_user_ids UUID[] NOT NULL,
	edited_at TIMESTAMP WITH TIME ZONE,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	archived_at TIMESTAMP WITH TIME ZONE,
	version INTEGER NOT NULL,
	CONSTRAINT pk_comments PRIMARY KEY (id),
	CONSTRAINT ck_comments_subject_type_valid CHECK (subject_type IN ('party', 'product', 'requirement', 'quotation', 'sales_order', 'purchase_order', 'shipment', 'document', 'letter_of_credit', 'invoice', 'payment', 'message_thread', 'task')),
	CONSTRAINT fk_comments_author_id_users FOREIGN KEY(author_id) REFERENCES users (id)
)""",
    """CREATE INDEX ix_comments_subject ON comments (tenant_id, subject_type, subject_id, created_at)""",
    """CREATE INDEX ix_comments_tenant_id ON comments (tenant_id)""",
    """CREATE TABLE comment_revisions (
	comment_id UUID NOT NULL,
	body TEXT NOT NULL,
	mentioned_user_ids UUID[] NOT NULL,
	edited_by UUID,
	replaced_by_version INTEGER NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_comment_revisions PRIMARY KEY (id),
	CONSTRAINT fk_comment_revisions_comment_id_comments FOREIGN KEY(comment_id) REFERENCES comments (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_comment_revisions_comment ON comment_revisions (comment_id, created_at)""",
    """CREATE INDEX ix_comment_revisions_tenant_id ON comment_revisions (tenant_id)""",
    """CREATE TABLE file_links (
	document_id UUID NOT NULL,
	subject_type VARCHAR(40) NOT NULL,
	subject_id UUID NOT NULL,
	label VARCHAR(120),
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by UUID,
	updated_by UUID,
	archived_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_file_links PRIMARY KEY (id),
	CONSTRAINT ck_file_links_subject_type_valid CHECK (subject_type IN ('party', 'product', 'requirement', 'quotation', 'sales_order', 'purchase_order', 'shipment', 'document', 'letter_of_credit', 'invoice', 'payment', 'message_thread', 'task')),
	CONSTRAINT fk_file_links_document_id_documents FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_file_links_document_id ON file_links (document_id)""",
    """CREATE INDEX ix_file_links_subject ON file_links (tenant_id, subject_type, subject_id)""",
    """CREATE INDEX ix_file_links_tenant_id ON file_links (tenant_id)""",
    """CREATE UNIQUE INDEX uq_file_links_live ON file_links (tenant_id, document_id, subject_type, subject_id) WHERE archived_at IS NULL""",
    """CREATE TABLE interactions (
	subject_type VARCHAR(40) NOT NULL,
	subject_id UUID NOT NULL,
	kind VARCHAR(16) NOT NULL,
	direction VARCHAR(16) NOT NULL,
	occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,
	duration_minutes INTEGER,
	contact_id UUID,
	summary TEXT NOT NULL,
	outcome VARCHAR(500),
	next_step VARCHAR(500),
	next_step_at TIMESTAMP WITH TIME ZONE,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by UUID,
	updated_by UUID,
	CONSTRAINT pk_interactions PRIMARY KEY (id),
	CONSTRAINT ck_interactions_subject_type_valid CHECK (subject_type IN ('party', 'product', 'requirement', 'quotation', 'sales_order', 'purchase_order', 'shipment', 'document', 'letter_of_credit', 'invoice', 'payment', 'message_thread', 'task')),
	CONSTRAINT ck_interactions_kind_valid CHECK (kind IN ('call', 'meeting', 'visit', 'email', 'whatsapp', 'follow_up', 'note')),
	CONSTRAINT ck_interactions_direction_valid CHECK (direction IN ('inbound', 'outbound', 'internal')),
	CONSTRAINT ck_interactions_duration_range CHECK (duration_minutes IS NULL OR (duration_minutes >= 0 AND duration_minutes <= 1440)),
	CONSTRAINT fk_interactions_contact_id_contacts FOREIGN KEY(contact_id) REFERENCES contacts (id) ON DELETE SET NULL
)""",
    """CREATE INDEX ix_interactions_subject ON interactions (tenant_id, subject_type, subject_id, occurred_at)""",
    """CREATE INDEX ix_interactions_tenant_id ON interactions (tenant_id)""",
    """CREATE TABLE notifications (
	recipient_id UUID NOT NULL,
	kind VARCHAR(32) NOT NULL,
	subject_type VARCHAR(40),
	subject_id UUID,
	title VARCHAR(300) NOT NULL,
	body VARCHAR(1000),
	actor_id UUID,
	source_event_id UUID,
	dedupe_key VARCHAR(200) NOT NULL,
	in_app BOOLEAN NOT NULL,
	emailed BOOLEAN NOT NULL,
	read_at TIMESTAMP WITH TIME ZONE,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_notifications PRIMARY KEY (id),
	CONSTRAINT ck_notifications_kind_valid CHECK (kind IN ('task_assigned', 'task_reminder', 'mention', 'approval_waiting', 'cutoff_near', 'payment_overdue', 'shipment_alert', 'export_ready')),
	CONSTRAINT uq_notifications_dedupe_key UNIQUE (tenant_id, dedupe_key),
	CONSTRAINT fk_notifications_recipient_id_users FOREIGN KEY(recipient_id) REFERENCES users (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_notifications_recipient ON notifications (tenant_id, recipient_id, created_at)""",
    """CREATE INDEX ix_notifications_tenant_id ON notifications (tenant_id)""",
    """CREATE INDEX ix_notifications_unread ON notifications (tenant_id, recipient_id) WHERE read_at IS NULL AND in_app""",
    """CREATE TABLE notification_preferences (
	user_id UUID NOT NULL,
	channels JSONB NOT NULL,
	daily_digest BOOLEAN NOT NULL,
	digest_hour INTEGER NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	version INTEGER NOT NULL,
	CONSTRAINT pk_notification_preferences PRIMARY KEY (id),
	CONSTRAINT uq_notification_preferences_user UNIQUE (tenant_id, user_id),
	CONSTRAINT ck_notification_preferences_digest_hour_range CHECK (digest_hour >= 0 AND digest_hour <= 23),
	CONSTRAINT fk_notification_preferences_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_notification_preferences_tenant_id ON notification_preferences (tenant_id)""",
    """CREATE TABLE exports (
	resource VARCHAR(32) NOT NULL,
	format VARCHAR(8) NOT NULL,
	filters JSONB NOT NULL,
	columns VARCHAR(64)[] NOT NULL,
	status VARCHAR(16) NOT NULL,
	row_count INTEGER,
	size_bytes BIGINT,
	storage_key VARCHAR(300),
	file_name VARCHAR(200),
	error VARCHAR(300),
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	expires_at TIMESTAMP WITH TIME ZONE,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by UUID,
	updated_by UUID,
	CONSTRAINT pk_exports PRIMARY KEY (id),
	CONSTRAINT ck_exports_resource_valid CHECK (resource IN ('parties', 'products', 'shipments', 'quotations', 'sales_orders', 'invoices')),
	CONSTRAINT ck_exports_format_valid CHECK (format IN ('csv', 'xlsx')),
	CONSTRAINT ck_exports_status_valid CHECK (status IN ('queued', 'running', 'ready', 'failed', 'expired')),
	CONSTRAINT ck_exports_row_count_not_negative CHECK (row_count IS NULL OR row_count >= 0)
)""",
    """CREATE INDEX ix_exports_requester ON exports (tenant_id, created_by, created_at)""",
    """CREATE INDEX ix_exports_tenant_id ON exports (tenant_id)""",
]

TASKS_UP = [
    "ALTER TABLE tasks ADD COLUMN record_type VARCHAR(40)",
    "ALTER TABLE tasks ADD COLUMN record_id UUID",
    "ALTER TABLE tasks ADD COLUMN priority VARCHAR(8) DEFAULT 'normal' NOT NULL",
    "ALTER TABLE tasks ADD COLUMN remind_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE tasks ADD COLUMN archived_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE tasks ADD COLUMN version INTEGER DEFAULT 1 NOT NULL",
    "ALTER TABLE tasks ALTER COLUMN version DROP DEFAULT",
    # The owner backfills every tenant's rows: RLS is forced, so lift it for these statements.
    "ALTER TABLE tasks NO FORCE ROW LEVEL SECURITY",
    # Every existing task was written by the shipment coordinator; a stray one keeps its subject.
    "UPDATE tasks SET record_type = 'shipment', record_id = shipment_id"
    " WHERE shipment_id IS NOT NULL",
    "UPDATE tasks SET record_type = subject_type, record_id = subject_id"
    " WHERE record_id IS NULL AND subject_id IS NOT NULL",
    "ALTER TABLE tasks FORCE ROW LEVEL SECURITY",
    "ALTER TABLE tasks ALTER COLUMN record_type SET NOT NULL",
    "ALTER TABLE tasks ALTER COLUMN record_id SET NOT NULL",
    "ALTER TABLE tasks ADD CONSTRAINT ck_tasks_priority_valid"
    " CHECK (priority IN ('low', 'normal', 'high', 'urgent'))",
    "ALTER TABLE tasks ADD CONSTRAINT ck_tasks_shipment_is_record CHECK"
    " (shipment_id IS NULL OR (record_type = 'shipment' AND record_id = shipment_id))",
    "CREATE INDEX ix_tasks_record ON tasks (tenant_id, record_type, record_id)",
    "CREATE INDEX ix_tasks_assignee ON tasks (tenant_id, assignee_user_id, status, due_at)",
]

TASKS_DOWN = [
    "DROP INDEX ix_tasks_assignee",
    "DROP INDEX ix_tasks_record",
    "ALTER TABLE tasks DROP CONSTRAINT ck_tasks_shipment_is_record",
    "ALTER TABLE tasks DROP CONSTRAINT ck_tasks_priority_valid",
    "ALTER TABLE tasks DROP COLUMN version",
    "ALTER TABLE tasks DROP COLUMN archived_at",
    "ALTER TABLE tasks DROP COLUMN remind_at",
    "ALTER TABLE tasks DROP COLUMN priority",
    "ALTER TABLE tasks DROP COLUMN record_id",
    "ALTER TABLE tasks DROP COLUMN record_type",
]


def upgrade() -> None:
    for table in RENAMED:
        op.execute(f"ALTER TABLE {table} RENAME COLUMN deleted_at TO archived_at")
    for table in GAINS_ARCHIVE:
        op.execute(f"ALTER TABLE {table} ADD COLUMN archived_at TIMESTAMP WITH TIME ZONE")
    for statement in TASKS_UP:
        op.execute(statement)
    for statement in CREATE:
        op.execute(statement)
    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)
    for table in REF_TRGM:
        op.execute(f"CREATE INDEX ix_{table}_ref_trgm ON {table} USING gin (ref gin_trgm_ops)")


def downgrade() -> None:
    for table in REF_TRGM:
        op.execute(f"DROP INDEX ix_{table}_ref_trgm")
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table}")
    for statement in TASKS_DOWN:
        op.execute(statement)
    for table in GAINS_ARCHIVE:
        op.execute(f"ALTER TABLE {table} DROP COLUMN archived_at")
    for table in RENAMED:
        op.execute(f"ALTER TABLE {table} RENAME COLUMN archived_at TO deleted_at")
