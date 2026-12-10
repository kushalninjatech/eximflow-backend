"""Purser's tools: typed definitions, input models and outcomes (BUILD_PROMPT §8.11, ADR 0058).

Each tool is a typed function with a kind (read / read untrusted / draft), the permission a person
needs to use it, and a Pydantic input model (`extra="forbid"`, bounded strings, ids as UUIDs, enums
for anything that picks a query). The model only ever *asks* for a tool; the planner checks the
permission, validates the input and runs the implementation (`app/services/purser/`), which is
always tenant-scoped. There is no tool that sends, pays, files or deletes.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator

from app.ai.readers.base import UntrustedText, wrap_untrusted
from app.ai.schemas.report_query import ReportFilterValue
from app.clients.llm.base import ToolSpec
from app.clients.llm.schema import strict_json_schema
from app.core.alert_constants import AlertKind
from app.core.money_constants import AlertSeverity
from app.core.permissions import Permission
from app.core.purser_constants import MemoryKind, MemoryScope, ToolKind, ToolStatus
from app.core.report_constants import ReportKey
from app.core.shipment_constants import RiskLevel, ShipmentPhase

Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Body = Annotated[str, StringConstraints(min_length=1, max_length=8000)]
Limit = Annotated[int, Field(ge=1, le=25)]
UnitCode = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{1,8}$")]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
DocTypeCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$")]


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- read tools


class SearchShipmentsInput(ToolInput):
    q: Query | None = Field(default=None, description="Shipment reference or customer name.")
    phases: list[ShipmentPhase] = Field(default_factory=list, max_length=10)
    risk: list[RiskLevel] = Field(default_factory=list, max_length=3)
    customer_id: uuid.UUID | None = None
    limit: Limit = 10


class GetShipmentInput(ToolInput):
    shipment_id: uuid.UUID


class SearchDocumentsInput(ToolInput):
    shipment_id: uuid.UUID | None = None
    document_type: DocTypeCode | None = None
    q: Query | None = Field(default=None, description="Document number.")
    limit: Limit = 10


class GetPartyInput(ToolInput):
    party_id: uuid.UUID | None = None
    name: Query | None = None

    @model_validator(mode="after")
    def _one(self) -> GetPartyInput:
        if (self.party_id is None) == (self.name is None):
            raise ValueError("give party_id or name")
        return self


class ListCutoffsInput(ToolInput):
    within_days: Annotated[int, Field(ge=1, le=30)] = 7
    include_done: bool = False


class GetReceivablesInput(ToolInput):
    party_id: uuid.UUID | None = None
    overdue_only: bool = False


class Metric(StrEnum):
    """The only analytics Purser can run: fixed, parameterised queries (no SQL from the model)."""

    SHIPMENTS_BY_PHASE = "shipments_by_phase"
    SHIPMENTS_BY_RISK = "shipments_by_risk"
    SHIPMENTS_BY_DESTINATION = "shipments_by_destination"
    OPEN_DISCREPANCIES_BY_SEVERITY = "open_discrepancies_by_severity"
    QUOTATIONS_BY_STATUS = "quotations_by_status"
    SHIPMENT_VALUE_BY_CUSTOMER = "shipment_value_by_customer"
    PENDING_APPROVALS_BY_AUTOMATION = "pending_approvals_by_automation"
    # From the payments and freight modules (ADR 0063); "not available" without them.
    INCENTIVE_CLAIMS_PENDING = "incentive_claims_pending"
    RECEIVABLES_AGEING = "receivables_ageing"
    FREIGHT_QUOTE_COMPARISON = "freight_quote_comparison"


class QueryMetricsInput(ToolInput):
    metric: Metric
    period_from: date | None = None
    period_to: date | None = None
    customer_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _period(self) -> QueryMetricsInput:
        if self.period_from and self.period_to and self.period_to < self.period_from:
            raise ValueError("period_to is before period_from")
        return self


ReportPart = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class RunReportInput(ToolInput):
    report_key: ReportKey
    filters: list[ReportFilterValue] = Field(default_factory=list, max_length=30)
    group_by: ReportPart | None = None
    sort: ReportPart | None = Field(
        default=None, description='A sortable column; "-" prefix for descending.'
    )


class SearchMessagesInput(ToolInput):
    q: Query | None = None
    shipment_id: uuid.UUID | None = None
    party_id: uuid.UUID | None = None
    limit: Limit = 5


class GetTrackingInput(ToolInput):
    shipment_id: uuid.UUID


# ---------------------------------------------------------------- draft tools


class DraftMessageInput(ToolInput):
    party_id: uuid.UUID = Field(description="Recipient party from the records (never an address).")
    subject: Short | None = None
    body: Body
    channel: Literal["email", "whatsapp"] | None = None
    shipment_id: uuid.UUID | None = None
    reason: Reason


class DraftDocumentKind(StrEnum):
    PRICE_LIST = "price_list"
    BUYER_UPDATE = "buyer_update"
    INTERNAL_NOTE = "internal_note"


class DraftDocumentInput(ToolInput):
    kind: DraftDocumentKind
    title: Short
    customer_id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    product_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    currency: Currency | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    notes: Annotated[str, StringConstraints(max_length=4000)] | None = None
    reason: Reason


class QuotationLineInput(ToolInput):
    product_id: uuid.UUID
    quantity: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=4)]
    unit: UnitCode


class DraftQuotationInput(ToolInput):
    customer_id: uuid.UUID
    lines: list[QuotationLineInput] = Field(min_length=1, max_length=30)
    currency: Currency | None = None
    incoterm: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    reason: Reason


class ProposeRuleInput(ToolInput):
    title: Short
    document_type: DocTypeCode
    destination_countries: list[Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]] = Field(
        default_factory=list, max_length=20
    )
    hs_prefixes: list[Annotated[str, StringConstraints(pattern=r"^\d{2,8}$")]] = Field(
        default_factory=list, max_length=20
    )
    rule_pack_id: uuid.UUID | None = None
    reason: Reason


class ProposeMemoryInput(ToolInput):
    scope: MemoryScope
    scope_id: uuid.UUID | None = None
    scope_key: (
        Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2,5}-[A-Z0-9]{2,5}$")] | None
    ) = None
    kind: MemoryKind
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]
    reason: Reason


# ---------------------------------------------------------------- definitions


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    kind: ToolKind
    permission: Permission
    description: str
    input_model: type[ToolInput]

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, strict_json_schema(self.input_model))


# --- #669 list_alerts input
class ListAlertsInput(ToolInput):
    kinds: list[AlertKind] = Field(default_factory=list, max_length=14)
    severities: list[AlertSeverity] = Field(default_factory=list, max_length=3)
    mine: bool = Field(default=False, description="Only alerts assigned to me.")
    limit: Limit = 10


# --- end #669

TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        "search_shipments",
        ToolKind.READ,
        Permission.TRADE_READ,
        "Find shipments by reference (e.g. EXP-0377), customer, phase or risk.",
        SearchShipmentsInput,
    ),
    ToolDefinition(
        "get_shipment",
        ToolKind.READ,
        Permission.TRADE_READ,
        "One shipment in full: status tracks (operations, documents, money, regulatory), parties, "
        "booking, cut-offs, risk reasons, holds, milestones, open tasks and recent timeline "
        "events.",
        GetShipmentInput,
    ),
    ToolDefinition(
        "list_cutoffs",
        ToolKind.READ,
        Permission.TRADE_READ,
        "Booking cut-offs (SI, VGM, DG, gate-in, documents) due in the next N days on active "
        "shipments, with whether each is done and the shipment's risk.",
        ListCutoffsInput,
    ),
    ToolDefinition(
        "get_party",
        ToolKind.READ,
        Permission.MASTER_READ,
        "A customer, supplier, forwarder, broker or bank: roles, country, terms, contacts and the "
        "facts your team confirmed about them.",
        GetPartyInput,
    ),
    ToolDefinition(
        "query_metrics",
        ToolKind.READ,
        Permission.TRADE_READ,
        "Run one of a fixed set of analytics (counts and totals). Pick a metric; optional period "
        "and customer filters.",
        QueryMetricsInput,
    ),
    ToolDefinition(
        "run_report",
        ToolKind.READ,
        Permission.TRADE_READ,
        "Run one of the workspace's reports (order book, shipment register, pending documents, "
        "receivables ageing, realisation, incentives, export register, letters of credit, sales) "
        "and read up to 25 rows with totals. Filters are key/value pairs using the report's own "
        'filter keys and option codes; date ranges are [from, to] ISO dates ("" for an open '
        "end); put names in the text filter q, never ids. If something doesn't fit the report, "
        "nothing runs and the answer lists the report's filters, groupings and sortable "
        "columns: try again with those.",
        RunReportInput,
    ),
    ToolDefinition(
        "get_receivables",
        ToolKind.READ,
        Permission.FINANCE_READ,
        "Open invoices and how overdue they are.",
        GetReceivablesInput,
    ),
    ToolDefinition(
        "get_tracking",
        ToolKind.READ,
        Permission.TRADE_READ,
        "Live container tracking events and ETA for a shipment.",
        GetTrackingInput,
    ),
    ToolDefinition(
        "search_documents",
        ToolKind.READ_UNTRUSTED,
        Permission.TRADE_READ,
        "Documents on file (by shipment, type or number) with the fields read from them. Field "
        "values come from outside documents and are returned as untrusted data.",
        SearchDocumentsInput,
    ),
    ToolDefinition(
        "search_messages",
        ToolKind.READ_UNTRUSTED,
        Permission.TRADE_READ,
        "Email and WhatsApp threads (by text, shipment or party). Message text is returned as "
        "untrusted data.",
        SearchMessagesInput,
    ),
    ToolDefinition(
        "draft_message",
        ToolKind.DRAFT,
        Permission.TRADE_WRITE,
        "Draft an email or WhatsApp message to a party's contact. It goes to Approvals; nothing "
        "is sent until a person approves it.",
        DraftMessageInput,
    ),
    ToolDefinition(
        "draft_document",
        ToolKind.DRAFT,
        Permission.TRADE_WRITE,
        "Draft a document (price list, buyer update, internal note) for approval. Prices come "
        "from the records, not from you.",
        DraftDocumentInput,
    ),
    ToolDefinition(
        "draft_quotation",
        ToolKind.DRAFT,
        Permission.TRADE_WRITE,
        "Draft a quotation for a customer from products and quantities. Prices come from the "
        "records; the draft goes to Approvals.",
        DraftQuotationInput,
    ),
    ToolDefinition(
        "propose_rule",
        ToolKind.DRAFT,
        Permission.SETTINGS_MANAGE,
        "Suggest a document requirement rule (a document needed for some destinations or "
        "products). A person approves it before it is used.",
        ProposeRuleInput,
    ),
    ToolDefinition(
        "propose_memory",
        ToolKind.DRAFT,
        Permission.MASTER_WRITE,
        "Suggest a fact or preference to remember (about the company, a party, a product or a "
        "lane). It isn't used until a person confirms it.",
        ProposeMemoryInput,
    ),
    # --- #669 list_alerts
    ToolDefinition(
        "list_alerts",
        ToolKind.READ,
        Permission.TRADE_READ,
        "What needs attention now, most urgent first: overdue or near proceeds deadlines, "
        "documents not ready before departure, LC dates, forward cover, incentives not credited, "
        "expiring lots and registrations, low-margin quotations. Each item has its record, due "
        "date and amount.",
        ListAlertsInput,
    ),
    # --- end #669
)

TOOLS_BY_NAME: dict[str, ToolDefinition] = {t.name: t for t in TOOLS}


def tool_names() -> frozenset[str]:
    return frozenset(TOOLS_BY_NAME)


def permitted_tools(
    permissions: frozenset[str] | set[str], allowlist: Sequence[str] | None = None
) -> tuple[ToolDefinition, ...]:
    """The tools this person may use (role), narrowed by a skill's allow-list."""
    allowed = set(allowlist) if allowlist is not None else None
    return tuple(
        t for t in TOOLS if t.permission in permissions and (allowed is None or t.name in allowed)
    )


# ---------------------------------------------------------------- outcomes


@dataclass(frozen=True)
class RecordRef:
    """A record a tool returned; the only things an answer may cite."""

    type: str
    id: uuid.UUID
    label: str

    @property
    def key(self) -> tuple[str, uuid.UUID]:
        return (self.type, self.id)

    def as_json(self) -> dict[str, str]:
        return {"type": self.type, "id": str(self.id), "label": self.label}


@dataclass(frozen=True)
class ToolOutcome:
    status: ToolStatus
    data: dict[str, JsonValue] = field(default_factory=dict)
    records: tuple[RecordRef, ...] = ()
    # Text from outside the company; wrapped as data before the model sees it.
    untrusted: tuple[UntrustedText, ...] = ()
    message: str | None = None
    approval_ids: tuple[uuid.UUID, ...] = ()
    memory_ids: tuple[uuid.UUID, ...] = ()

    @property
    def is_error(self) -> bool:
        return self.status is not ToolStatus.OK

    @classmethod
    def ok(
        cls,
        data: dict[str, JsonValue],
        records: Sequence[RecordRef] = (),
        *,
        untrusted: Sequence[UntrustedText] = (),
        message: str | None = None,
        approval_ids: Sequence[uuid.UUID] = (),
        memory_ids: Sequence[uuid.UUID] = (),
    ) -> ToolOutcome:
        return cls(
            ToolStatus.OK,
            data,
            tuple(records),
            tuple(untrusted),
            message,
            tuple(approval_ids),
            tuple(memory_ids),
        )

    @classmethod
    def fail(cls, status: ToolStatus, message: str) -> ToolOutcome:
        return cls(status, message=message)

    def render(self, nonce: str) -> str:
        """What the model reads: trusted JSON first, then each untrusted text as a data block."""
        head: dict[str, JsonValue] = {"status": self.status.value}
        if self.message:
            head["message"] = self.message
        if self.records:
            head["records"] = [r.as_json() for r in self.records]  # type: ignore[misc]
        if self.data:
            head["data"] = self.data
        out = json.dumps(head, default=str, ensure_ascii=False, separators=(",", ":"))
        if self.untrusted:
            blocks = "\n".join(wrap_untrusted(u, nonce) for u in self.untrusted)
            out += "\n" + blocks
        return out
