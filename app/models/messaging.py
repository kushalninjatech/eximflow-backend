"""Messages a person sends from a record, and the message templates they start from
(MSG-01, MSG-02; ADRs 0096, 0097).

`outbound_messages` says what was sent from which record, to whom (party + contact ids from master
data) and through which approval and outbox item; its delivery state is the outbox item's, read
when shown, so it is never stored twice. Bodies are short texts a person wrote; the same text is
already in the approval's payload.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.message_constants import MessageChannel, MessagePurpose
from app.core.subjects import SubjectType
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class MessageTemplate(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """Subject and body with merge fields (`{{ shipment.vessel }}`), rendered in a sandbox."""

    __tablename__ = "message_templates"
    __table_args__ = (
        enum_check("purpose", MessagePurpose),
        enum_check("channel", MessageChannel),
        enum_check("subject_type", SubjectType, nullable=True),
        CheckConstraint("locale ~ '^[a-z]{2}(-[A-Z]{2})?$'", name="locale_format"),
        CheckConstraint("length(body_template) BETWEEN 1 AND 20000", name="body_size"),
        CheckConstraint(
            "channel = 'email' OR subject_template IS NULL", name="subject_only_for_email"
        ),
        CheckConstraint(
            "(whatsapp_template_name IS NULL) = (whatsapp_language IS NULL)",
            name="whatsapp_template_complete",
        ),
        Index(
            "uq_message_templates_name_live",
            "tenant_id",
            "name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_message_templates_purpose", "tenant_id", "purpose", "channel"),
    )

    name: Mapped[str] = mapped_column(String(120))
    purpose: Mapped[str] = mapped_column(String(32))
    channel: Mapped[str] = mapped_column(String(16))
    locale: Mapped[str] = mapped_column(String(8), default="en")
    # The kind of record it is written for (its merge fields); None = any record.
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    subject_template: Mapped[str | None] = mapped_column(String(500), default=None)
    body_template: Mapped[str] = mapped_column(Text)
    # WhatsApp only: the template WhatsApp approved, for messages outside the 24-hour window.
    whatsapp_template_name: Mapped[str | None] = mapped_column(String(512), default=None)
    whatsapp_language: Mapped[str | None] = mapped_column(String(16), default=None)
    # Its body variables ({{1}}, {{2}}...) as merge fields, in order.
    whatsapp_parameters: Mapped[list[str]] = mapped_column(
        ARRAY(String(80)), default=list, server_default=text("'{}'")
    )


class OutboundMessage(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One message a person sent from a record (composer or inbox reply)."""

    __tablename__ = "outbound_messages"
    __table_args__ = (
        enum_check("subject_type", SubjectType),
        enum_check("channel", MessageChannel),
        CheckConstraint("cardinality(contact_ids) >= 1", name="has_recipients"),
        Index(
            "ix_outbound_messages_subject", "tenant_id", "subject_type", "subject_id", "created_at"
        ),
        Index("ix_outbound_messages_party", "tenant_id", "party_id", "created_at"),
        Index(
            "ix_outbound_messages_thread",
            "thread_id",
            postgresql_where=text("thread_id IS NOT NULL"),
        ),
    )

    # The record it was sent from (any subject in the registry, ADR 0075).
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    channel: Mapped[str] = mapped_column(String(16))
    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    contact_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()))
    subject: Mapped[str | None] = mapped_column(String(300), default=None)
    body: Mapped[str] = mapped_column(Text)
    preview: Mapped[str] = mapped_column(String(300), default="")
    # Document ids sent with it (the versions current when it was sent).
    attachments: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), default=list, server_default=text("'{}'")
    )
    # --- #681 reissue: attached documents that were out of date when this was sent (kept as
    # history: a later reissue doesn't change it).
    out_of_date_document_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), default=list, server_default=text("'{}'")
    )
    # --- end #681 reissue
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_templates.id", ondelete="SET NULL"), default=None
    )
    whatsapp_template_name: Mapped[str | None] = mapped_column(String(512), default=None)
    # A reply: the conversation it answers.
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_threads.id", ondelete="SET NULL"), default=None
    )
    approval_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("approvals.id", ondelete="RESTRICT"), index=True
    )
    outbox_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("outbox.id", ondelete="RESTRICT"), unique=True
    )
    send_at: Mapped[datetime | None] = mapped_column(default=None)
