"""External systems and other AIs (ADR 0210 §9, ADR 0268): the fixed value sets for AG4.

Pure data (stdlib only). Every value set here is mirrored by a CHECK constraint in migration 0612
(ADR 0006). The tickets that fill AG4 in (#152 MCP server, #154 partner MCP connections, #156 A2A,
#157 carrier booking requests) build on these names; changing one needs the orchestrator.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class McpScope(StrEnum):
    """What a customer's own AI client may do over our MCP server (`mcp_client_grants.scopes`)."""

    READ = "mcp:read"
    # Drafts land in Approvals under automation `purser`, flagged `external_client_draft`.
    DRAFT = "mcp:draft"
    # Reading messages and documents that came from outside the company (untrusted content).
    READ_EXTERNAL_CONTENT = "mcp:read_external_content"


class PartnerConnectionKind(StrEnum):
    MCP = "mcp"


class PartnerConnectionStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    PAUSED = "paused"
    ERROR = "error"
    DISCONNECTED = "disconnected"


class PartnerToolState(StrEnum):
    """A partner server's tool as we last approved it (`partner_connections.tools[].state`)."""

    APPROVED = "approved"
    # Its schema hash differs from the approved one: not called until a person approves again.
    CHANGED = "changed"
    NOT_ALLOWED = "not_allowed"
    # A tool that writes on the partner's side: never called automatically.
    WRITE_NEVER = "write_never"


class AgentEndpointStatus(StrEnum):
    """A party's AI system address (`party_agent_endpoints.status`). Only `verified` is used, and
    only after a person approves `verify_agent_endpoint`."""

    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    SUSPENDED = "suspended"


class A2ASkill(StrEnum):
    REQUEST_QUOTATION = "request_quotation"
    SHIPMENT_STATUS = "shipment_status"
    DOCUMENT_REQUEST = "document_request"


class A2ADirection(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class A2ATaskState(StrEnum):
    """Our snake_case names for an A2A task's state; #156 maps them to the A2A 1.0 wire values."""

    SUBMITTED = "submitted"
    WORKING = "working"
    INPUT_REQUIRED = "input_required"
    AUTH_REQUIRED = "auth_required"
    COMPLETED = "completed"
    CANCELED = "canceled"
    FAILED = "failed"
    REJECTED = "rejected"


class ConnectorType(StrEnum):
    """Which kind of connection a logged call went through (`external_call_logs.connector_type`)."""

    MCP_GRANT = "mcp_grant"
    PARTNER = "partner"
    A2A = "a2a"


class ExternalCallStatus(StrEnum):
    OK = "ok"
    DENIED = "denied"
    ERROR = "error"
    RATE_LIMITED = "rate_limited"
    # Refused before it left: the URL guard, a changed tool or a disclosure rule.
    BLOCKED = "blocked"


# A SHA-256 hex digest (card and payload hashes, tool schema hashes).
SHA256_HEX_PATTERN: Final = r"^[0-9a-f]{64}$"
# Column sizes shared by the models, migration 0612 and the owning tickets' schemas.
CLIENT_ID_MAX: Final = 255
CLIENT_NAME_MAX: Final = 200
CONNECTION_NAME_MAX: Final = 120
AUTH_REF_MAX: Final = 200
REMOTE_TASK_ID_MAX: Final = 200
TOOL_NAME_MAX: Final = 120
ERROR_CODE_MAX: Final = 64
