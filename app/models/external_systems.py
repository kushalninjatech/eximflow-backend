"""External systems and other AIs (ADR 0210 §9, ADR 0268): the AG4 tables.

All five are tenant tables under forced RLS (migration 0612). No column holds a secret: a partner
connection stores `auth_ref`, a secret-manager key or connected-account id, never a token. Every
stored outbound URL is https here and passes `app.core.url_guard.check_outbound_url` in the owning
tickets' validators and clients (#152, #154, #156, #157).

- `mcp_client_grants`: a member's own AI client allowed into our MCP server (#152).
- `partner_connections`: a partner's MCP server we call, with the tools a person approved (#154).
- `party_agent_endpoints`: a party's AI system address, used only once verified (#156).
- `a2a_tasks`: one A2A task exchanged with such an endpoint (#156).
- `external_call_logs`: one row per call in or out, append-only (no repository updates or deletes
  it, and it has no foreign key to the connector: the log outlives it).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.external_systems_constants import (
    AUTH_REF_MAX,
    CLIENT_ID_MAX,
    CLIENT_NAME_MAX,
    CONNECTION_NAME_MAX,
    ERROR_CODE_MAX,
    REMOTE_TASK_ID_MAX,
    SHA256_HEX_PATTERN,
    TOOL_NAME_MAX,
    A2ADirection,
    A2ASkill,
    A2ATaskState,
    AgentEndpointStatus,
    ConnectorType,
    ExternalCallStatus,
    McpScope,
    PartnerConnectionKind,
    PartnerConnectionStatus,
)
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_array_check,
    enum_check,
)


class McpClientGrant(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """A member's own AI client allowed into our MCP server, with what it may do. Revoking sets
    `revoked_at`; one live grant per member and client."""

    __tablename__ = "mcp_client_grants"
    __table_args__ = (
        enum_array_check("scopes", McpScope),
        CheckConstraint("cardinality(scopes) >= 1", name="scopes_not_empty"),
        Index(
            "uq_mcp_client_grants_live_client",
            "tenant_id",
            "membership_id",
            "client_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_mcp_client_grants_member", "tenant_id", "membership_id"),
    )

    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    client_id: Mapped[str] = mapped_column(String(CLIENT_ID_MAX))
    client_name: Mapped[str] = mapped_column(String(CLIENT_NAME_MAX))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)


class PartnerConnection(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """A partner's MCP server (a forwarder or supplier in master data) that we call. `tools`
    holds `{name, schema_hash, state}` items (`PartnerToolState`), validated by #154."""

    __tablename__ = "partner_connections"
    __table_args__ = (
        enum_check("kind", PartnerConnectionKind),
        enum_check("status", PartnerConnectionStatus),
        CheckConstraint("base_url LIKE 'https://%'", name="base_url_https"),
        CheckConstraint("jsonb_typeof(tools) = 'array'", name="tools_array"),
        Index(
            "uq_partner_connections_live_url",
            "tenant_id",
            "base_url",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(CONNECTION_NAME_MAX))
    base_url: Mapped[str] = mapped_column(Text)
    # A secret-manager key or connected-account id: never a token (ADR 0268).
    auth_ref: Mapped[str | None] = mapped_column(String(AUTH_REF_MAX), default=None)
    tools: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default=PartnerConnectionStatus.PENDING.value,
        server_default=PartnerConnectionStatus.PENDING.value,
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(default=None)


class PartyAgentEndpoint(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """A party's AI system address. Used only once `verified`, which only a person's approval of
    `verify_agent_endpoint` sets. `disclosure_profile` is what we may share with it (#156 owns
    its shape; empty means nothing beyond the minimum)."""

    __tablename__ = "party_agent_endpoints"
    __table_args__ = (
        enum_check("status", AgentEndpointStatus),
        enum_array_check("skills", A2ASkill),
        CheckConstraint("url LIKE 'https://%'", name="url_https"),
        CheckConstraint("(agent_card IS NULL) = (card_hash IS NULL)", name="card_pair"),
        CheckConstraint(f"card_hash ~ '{SHA256_HEX_PATTERN}'", name="card_hash_hex"),
        CheckConstraint(
            "jsonb_typeof(disclosure_profile) = 'object'", name="disclosure_profile_object"
        ),
        CheckConstraint(
            "status <> 'verified' OR verified_at IS NOT NULL", name="verified_has_time"
        ),
        Index(
            "uq_party_agent_endpoints_live_url",
            "tenant_id",
            "url",
            unique=True,
            postgresql_where=text("status <> 'rejected'"),
        ),
        Index("ix_party_agent_endpoints_party", "tenant_id", "party_id"),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    url: Mapped[str] = mapped_column(Text)
    agent_card: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    card_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    skills: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), default=list, server_default=text("'{}'")
    )
    disclosure_profile: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default=AgentEndpointStatus.PENDING.value,
        server_default=AgentEndpointStatus.PENDING.value,
    )
    verified_at: Mapped[datetime | None] = mapped_column(default=None)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class A2ATask(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """One A2A task exchanged with a party's AI system, in either direction."""

    __tablename__ = "a2a_tasks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "endpoint_id", "direction", "remote_task_id"),
        enum_check("direction", A2ADirection),
        enum_check("state", A2ATaskState),
        CheckConstraint(f"payload_hash ~ '{SHA256_HEX_PATTERN}'", name="payload_hash_hex"),
    )

    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("party_agent_endpoints.id", ondelete="RESTRICT")
    )
    remote_task_id: Mapped[str] = mapped_column(String(REMOTE_TASK_ID_MAX))
    direction: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(16))
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_threads.id", ondelete="SET NULL"), default=None
    )
    payload_hash: Mapped[str] = mapped_column(String(64))


class ExternalCallLog(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One call in or out through a connection. Append-only: no `updated_at` or version."""

    __tablename__ = "external_call_logs"
    __table_args__ = (
        enum_check("connector_type", ConnectorType),
        enum_check("status", ExternalCallStatus),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="latency_non_negative"),
        Index("ix_external_call_logs_at", "tenant_id", text("at DESC")),
        Index(
            "ix_external_call_logs_connector",
            "tenant_id",
            "connector_type",
            "connector_id",
            text("at DESC"),
        ),
    )

    at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    connector_type: Mapped[str] = mapped_column(String(16))
    # No foreign key: the log outlives the grant, connection or endpoint.
    connector_id: Mapped[uuid.UUID]
    tool: Mapped[str] = mapped_column(String(TOOL_NAME_MAX))
    status: Mapped[str] = mapped_column(String(16))
    latency_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    error_code: Mapped[str | None] = mapped_column(String(ERROR_CODE_MAX), default=None)
