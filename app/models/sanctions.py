"""Sanctions and denied-party screening (ADRs 0234, 0235).

Global reference data (no tenant): the official lists, one version per edition that changed, with
their entries and every name in normalised form for matching. Written only by the list ingestion
job; superseded entries are purged, versions are kept (results name them).

Tenant data (RLS): a screening is one run of one party against the current versions of every
loaded list; its matches keep a copy of what matched, so they stay readable after the list moves
on, and carry the person's decision.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.screening_constants import (
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ListVersionStatus,
    MatchStatus,
    MatchType,
    ScreeningListCode,
    ScreeningStatus,
    ScreeningTrigger,
)
from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)

# ---------------------------------------------------------------- global list data


class ScreeningListVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "screening_list_versions"
    __table_args__ = (
        enum_check("list_code", ScreeningListCode),
        enum_check("status", ListVersionStatus),
        # One current version per list.
        Index(
            "uq_screening_list_versions_current",
            "list_code",
            unique=True,
            postgresql_where=text("status = 'current'"),
        ),
        Index("ix_screening_list_versions_list", "list_code", "fetched_at"),
    )

    list_code: Mapped[str] = mapped_column(String(16))
    # The publisher's name for the edition (a generation date, a file id, Last-Modified).
    version_label: Mapped[str] = mapped_column(String(200))
    published_at: Mapped[datetime | None] = mapped_column(default=None)
    # Hash of the parsed entries: the same content is the same version (idempotent ingestion).
    content_sha256: Mapped[str] = mapped_column(String(64))
    source_url: Mapped[str] = mapped_column(String(500))
    fetched_at: Mapped[datetime]
    # The last time the publisher's file was read and found unchanged (or first loaded).
    last_checked_at: Mapped[datetime]
    entry_count: Mapped[int]
    name_count: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    superseded_at: Mapped[datetime | None] = mapped_column(default=None)


class ScreeningListEntry(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "screening_list_entries"
    __table_args__ = (
        enum_check("list_code", ScreeningListCode),
        enum_check("entity_type", ListEntityType),
        UniqueConstraint("version_id", "source_ref"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("screening_list_versions.id", ondelete="CASCADE"), index=True
    )
    list_code: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(16))
    primary_name: Mapped[str] = mapped_column(String(500))
    sub_list: Mapped[str | None] = mapped_column(String(200), default=None)
    programmes: Mapped[list[str]] = mapped_column(ARRAY(String(300)), default=list)
    countries: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    birth_dates: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    listed_on: Mapped[date | None] = mapped_column(default=None)
    remarks: Mapped[str | None] = mapped_column(Text, default=None)
    # Changes when the names, type, countries or birth dates change: a decision on a match is
    # carried to the next screening only while it is the same (ADR 0235 §4).
    fingerprint: Mapped[str] = mapped_column(String(64))


class ScreeningListName(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "screening_list_names"
    __table_args__ = (
        enum_check("kind", ListNameKind),
        enum_check("strength", AliasStrength),
        Index("ix_screening_list_names_keys", "keys", postgresql_using="gin"),
        Index(
            "ix_screening_list_names_normalized_trgm",
            "normalized",
            postgresql_using="gin",
            postgresql_ops={"normalized": "gin_trgm_ops"},
        ),
        Index("ix_screening_list_names_joined", "joined"),
    )

    entry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("screening_list_entries.id", ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("screening_list_versions.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(16))
    strength: Mapped[str] = mapped_column(String(8))
    # The normalised name (tokens joined by spaces), the same without spaces, and the index keys.
    normalized: Mapped[str] = mapped_column(String(500))
    joined: Mapped[str] = mapped_column(String(500))
    keys: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)


# ---------------------------------------------------------------- tenant results


class Screening(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "screenings"
    __table_args__ = (
        enum_check("trigger", ScreeningTrigger),
        enum_check("status", ScreeningStatus),
        # The party's latest screening is the one that holds its records.
        Index(
            "uq_screenings_latest",
            "tenant_id",
            "party_id",
            unique=True,
            postgresql_where=text("is_latest"),
        ),
        Index("ix_screenings_party_versions", "tenant_id", "party_id", "versions_key"),
        Index("ix_screenings_log", "tenant_id", "screened_at", "id"),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"))
    trigger: Mapped[str] = mapped_column(String(32))
    # The record whose action caused it (sales order, document), when there is one.
    context_type: Mapped[str | None] = mapped_column(String(32), default=None)
    context_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The party's names and country as screened (legal name first).
    screened_names: Mapped[list[str]] = mapped_column(ARRAY(String(500)))
    screened_country: Mapped[str | None] = mapped_column(String(2), default=None)
    name_key: Mapped[str] = mapped_column(String(64))
    # Every list and version screened against: [{list_code, version_id, version_label, ...}].
    lists: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    versions_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    match_count: Mapped[int] = mapped_column(default=0)
    # Undecided and confirmed matches: both hold the party's records.
    pending_count: Mapped[int] = mapped_column(default=0)
    confirmed_count: Mapped[int] = mapped_column(default=0)
    is_latest: Mapped[bool] = mapped_column(default=True)
    screened_at: Mapped[datetime]
    # The member who asked (by hand, or whose action caused it); None for the system.
    screened_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class ScreeningMatch(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "screening_matches"
    __table_args__ = (
        enum_check("list_code", ScreeningListCode),
        enum_check("entity_type", ListEntityType),
        enum_check("matched_name_kind", ListNameKind),
        enum_check("match_type", MatchType),
        enum_check("status", MatchStatus),
        # An authorised trade names its licence or legal basis.
        CheckConstraint(
            "status <> 'authorised' OR authorisation_reference IS NOT NULL",
            name="authorised_has_reference",
        ),
        Index("ix_screening_matches_party_status", "tenant_id", "party_id", "status"),
    )

    screening_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("screenings.id", ondelete="CASCADE"), index=True
    )
    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="CASCADE"))
    list_code: Mapped[str] = mapped_column(String(16))
    list_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screening_list_versions.id"))
    version_label: Mapped[str] = mapped_column(String(200))
    # A copy of the listed entry as it was when it matched.
    entry_ref: Mapped[str] = mapped_column(String(100))
    entry_fingerprint: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(16))
    listed_name: Mapped[str] = mapped_column(String(500))
    matched_name: Mapped[str] = mapped_column(String(500))
    matched_name_kind: Mapped[str] = mapped_column(String(16))
    screened_name: Mapped[str] = mapped_column(String(500))
    sub_list: Mapped[str | None] = mapped_column(String(200), default=None)
    programmes: Mapped[list[str]] = mapped_column(ARRAY(String(300)), default=list)
    countries: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    listed_on: Mapped[date | None] = mapped_column(default=None)
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    match_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # The licence, general licence or legal basis an owner authorised the trade under.
    authorisation_reference: Mapped[str | None] = mapped_column(String(200), default=None)
    # A decision carried from an earlier screening of the same party, entry and names.
    carried_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("screening_matches.id", ondelete="SET NULL"), default=None
    )
