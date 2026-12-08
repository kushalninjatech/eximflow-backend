"""A workspace's translation glossary (ADR 0463; #131 writes it): how a term is said in a target
language. `term` is stored normalised by the service, so one live entry per term and language."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class TranslationGlossaryEntry(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    __tablename__ = "translation_glossary"
    __table_args__ = (
        CheckConstraint("char_length(btrim(term)) > 0", name="term_not_blank"),
        Index(
            "uq_translation_glossary_live_term",
            "tenant_id",
            "language",
            "term",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    term: Mapped[str] = mapped_column(String(200))
    # BCP 47 tag of the target language.
    language: Mapped[str] = mapped_column(String(35))
    translation: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(String(500), default=None)
