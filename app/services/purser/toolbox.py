"""Purser's tool implementations (BUILD_PROMPT §8.11, ADR 0058-0059).

Every call:
- re-checks the person's permission for the tool (the planner only offers permitted tools; this is
  defence in depth), and finance-only metrics need `finance:read`;
- runs in its own short tenant transaction (`purser_tool_repositories`), so RLS scopes every
  query and a failed draft leaves nothing behind;
- returns typed data plus the records it touched (the only things an answer may cite). Text from
  outside the company (message subjects/previews/summaries, document field values) goes in
  `untrusted` and is wrapped as data before the model sees it; it never appears in a label.

Draft tools create approvals through `ApprovalService.propose` with the `chat_draft` risk flag, so
a draft always waits for a person whatever the autonomy policy says. Recipients are a party id from
the records and a contact from master data; prices come from quotations on record, never from the
model.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol

from pydantic import JsonValue, ValidationError

from app.ai.purser.tools import (
    DraftDocumentInput,
    DraftDocumentKind,
    DraftMessageInput,
    DraftQuotationInput,
    GetPartyInput,
    GetReceivablesInput,
    GetShipmentInput,
    GetTrackingInput,
    ListAlertsInput,
    ListCutoffsInput,
    Metric,
    ProposeMemoryInput,
    ProposeRuleInput,
    QueryMetricsInput,
    RecordRef,
    RunReportInput,
    SearchDocumentsInput,
    SearchMessagesInput,
    SearchShipmentsInput,
    ToolDefinition,
    ToolInput,
    ToolOutcome,
)
from app.ai.readers.base import UntrustedText
from app.ai.reports.planner import Dropped, convert, offered_catalogue
from app.ai.schemas.report_query import ReportQuery
from app.core import clock, copy
from app.core.access_policy import (
    FieldClass,
    SensitiveResource,
    cost_documents_visible,
    field_visible,
)
from app.core.approval_constants import ActionType, AutomationKey, RiskFlag
from app.core.constants import Channel
from app.core.exceptions import AppError, NotFoundError
from app.core.masking import mask_tail
from app.core.permissions import Permission
from app.core.purser_constants import MemorySource, ToolStatus
from app.core.reports import Report
from app.core.rules_constants import RequirementStage, RuleProvider, RuleSuggestionSource
from app.core.shipment_constants import MilestoneCode
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.db.field_encryption import is_sensitive_field
from app.db.session import SessionMaker
from app.repositories.entity import LegalEntityRepository
from app.repositories.purser import PurserToolRepositories, purser_tool_repositories
from app.rules.requirements import RuleConditions, RuleSpec
from app.schemas.approval import MoneyIn, ProposalCreate, Reasoning
from app.schemas.auth import CurrentUser
from app.schemas.memory import MemoryProposal, ProvenanceEntry
from app.schemas.report import ReportData
from app.schemas.rule_pack import RuleSuggestionCreate, SuggestionEvidence
from app.schemas.shipment import ShipmentFilters
from app.services.alerts.feed import AlertFeedService, AlertFilters
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.memory_index import MemoryIndex
from app.services.memory_service import MemoryService
from app.services.numbering_service import NumberingService
from app.services.purser.sources import SourceResult
from app.services.report_service import ReportService
from app.services.rule_pack_service import RulePackService
from app.services.shipment_service import ShipmentService
from app.services.shipments.coordinator import ShipmentCoordinator

MAX_TIMELINE = 15
REF_LIKE = 40
QUANT = Decimal("0.0001")
RUN_REPORT_ROWS = 25
# Required by `ReportQuery`; never shown to anyone (no second model call is made).
TOOL_EXPLANATION = "run_report"


class ModuleDataSource(Protocol):
    """Payments, tracking and freight data (ADR 0063; `app.services.purser.sources`)."""

    async def receivables(
        self, ctx: TenantContext, *, party_id: uuid.UUID | None, overdue_only: bool
    ) -> SourceResult: ...

    async def incentives_pending(
        self, ctx: TenantContext, *, period_from: date | None, period_to: date | None
    ) -> SourceResult: ...

    async def tracking(self, ctx: TenantContext, shipment_id: uuid.UUID) -> SourceResult: ...

    async def freight_comparison(
        self, ctx: TenantContext, *, shipment_id: uuid.UUID | None = None
    ) -> SourceResult: ...


type RepoScope = Callable[[TenantContext], AbstractAsyncContextManager[PurserToolRepositories]]


@dataclass(frozen=True)
class ToolContext:
    ctx: TenantContext
    actor: CurrentUser
    conversation_id: uuid.UUID
    question: str
    # Earlier answers in this conversation that read untrusted content (ADR 0059).
    untrusted_history: tuple[str, ...] = ()


@dataclass
class PurserToolbox:
    tc: ToolContext
    scope: RepoScope
    approval_settings: ApprovalSettings = field(default_factory=ApprovalSettings)
    memory_index: MemoryIndex | None = None
    # None: a workspace without these modules; the tools answer "not available".
    sources: ModuleDataSource | None = None
    # Memory and learning switch (ADR 0080): off, no learned fact is read into an answer.
    use_memory: bool = True

    @classmethod
    def on_sessions(
        cls,
        tc: ToolContext,
        sessions: SessionMaker,
        *,
        approval_settings: ApprovalSettings | None = None,
        memory_index: MemoryIndex | None = None,
        sources: ModuleDataSource | None = None,
        use_memory: bool = True,
    ) -> PurserToolbox:
        def scope(ctx: TenantContext) -> AbstractAsyncContextManager[PurserToolRepositories]:
            return purser_tool_repositories(ctx, sessions)

        return cls(
            tc,
            scope,
            approval_settings=approval_settings or ApprovalSettings(),
            memory_index=memory_index,
            sources=sources,
            use_memory=use_memory,
        )

    @property
    def ctx(self) -> TenantContext:
        """This call's tenant context, always limited to the acting member's entities (ADR 0130 §3)."""
        actor = self.tc.actor
        return self.tc.ctx.model_copy(
            update={"entity_scope": actor.entity_ids, "entity_id": actor.entity_id}
        )

    @property
    def _perms(self) -> frozenset[Permission]:
        return frozenset(self.tc.actor.permissions)

    async def execute(self, tool: ToolDefinition, args: ToolInput) -> ToolOutcome:
        if tool.permission not in self._perms:
            return ToolOutcome.fail(ToolStatus.DENIED, copy.PURSER["tool_denied"])
        handler: Callable[[ToolInput], Awaitable[ToolOutcome]] = getattr(self, f"_{tool.name}")
        try:
            return await handler(args)
        except NotFoundError:
            return ToolOutcome.fail(ToolStatus.ERROR, copy.PURSER["not_found"])
        except AppError as exc:
            return ToolOutcome.fail(ToolStatus.ERROR, exc.message)
        except ValidationError as exc:
            msg = "; ".join(e["msg"] for e in exc.errors(include_url=False, include_input=False))
            return ToolOutcome.fail(ToolStatus.ERROR, msg[:1000])

    def _repos(self) -> AbstractAsyncContextManager[PurserToolRepositories]:
        return self.scope(self.ctx)

    # ================================================================ services on a session

    async def _shipments(self, r: PurserToolRepositories) -> ShipmentService:
        tenant = await r.tenants.get(self.ctx.tenant_id)
        numbering = NumberingService(
            self.ctx,
            r.numbering,
            r.audit,
            fiscal_year_start_month=tenant.fiscal_year_start_month if tenant else 1,
        )
        return ShipmentService(
            self.ctx,
            r.shipments,
            ShipmentCoordinator(self.ctx, r.shipments, numbering),
            r.tenants,
        )

    def _approvals(self, r: PurserToolRepositories) -> ApprovalService:
        return ApprovalService(self.ctx, r.approvals, settings=self.approval_settings)

    def _memory(self, r: PurserToolRepositories) -> MemoryService:
        return MemoryService(
            self.ctx,
            r.memory,
            r.parties,
            r.products,
            r.audit,
            r.events,
            index=self.memory_index,
        )

    # ================================================================ read

    async def _run_report(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, RunReportInput)
        ctx = self.ctx
        async with self.scope(ctx) as r:
            service = ReportService(
                ctx,
                frozenset(self.tc.actor.permissions),
                r.reports,
                r.tenants,
                policy=self.tc.actor.policy,
            )
            context = await service.question_context()
            query = ReportQuery(
                report_key=a.report_key.value,
                filters=list(a.filters),
                group_by=a.group_by,
                sort=a.sort,
                explanation=TOOL_EXPLANATION,
                alternatives=[],
            )
            checked = convert(query, context.reports)
            if checked.report_key is None:
                reports: list[JsonValue] = [*sorted(k.value for k in context.reports)]
                return ToolOutcome(
                    ToolStatus.NOT_AVAILABLE,
                    data={"reports": reports},
                    message=copy.PURSER["report_not_offered"],
                )
            if checked.dropped:
                return refused_outcome(context.reports[checked.report_key], checked.dropped)
            data = await service.data(
                checked.report_key.value,
                filters=json.dumps(checked.filters) if checked.filters else None,
                group_by=checked.group_by,
                sort=checked.sort,
                cursor=None,
                limit=RUN_REPORT_ROWS,
            )
        return report_outcome(data)

    async def _search_shipments(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, SearchShipmentsInput)
        async with self._repos() as r:
            service = await self._shipments(r)
            rows = []
            if a.q is not None and len(a.q) <= REF_LIKE:
                exact = await r.lookups.shipment_by_ref(a.q)
                if exact is not None:
                    rows = (await service.list(ShipmentFilters(q=exact.ref), limit=1)).items
            if not rows:
                filters = ShipmentFilters(
                    phase=list(a.phases), risk=list(a.risk), customer_id=a.customer_id, q=a.q
                )
                rows = (await service.list(filters, limit=a.limit)).items
        items: list[JsonValue] = [
            {
                "id": str(s.id),
                "ref": s.ref,
                "customer": s.customer_name,
                "phase": s.phase.value,
                "tracks": {
                    "ops": s.tracks.ops.state.value,
                    "documents": s.tracks.documents.state.value,
                    "money": s.tracks.money.state.value,
                    "regulatory": s.tracks.regulatory.state.value,
                },
                "risk": s.risk_level.value,
                "risk_reasons": [x.message for x in s.risk_reasons],
                "pol": s.pol,
                "pod": s.pod,
                "etd": _iso(s.etd),
                "eta": _iso(s.eta),
                "vessel": s.vessel_name,
                "voyage": s.voyage_no,
            }
            for s in rows[: a.limit]
        ]
        records = [RecordRef("shipment", s.id, s.ref) for s in rows[: a.limit]]
        return ToolOutcome.ok({"shipments": items, "count": len(items)}, records)

    async def _get_shipment(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, GetShipmentInput)
        async with self._repos() as r:
            service = await self._shipments(r)
            s = await service.get(a.shipment_id)
            timeline = await service.timeline(a.shipment_id)
        booking = s.current_booking
        data: dict[str, JsonValue] = {
            "id": str(s.id),
            "ref": s.ref,
            "customer": s.customer_name,
            "customer_id": str(s.customer_id),
            "trade_direction": s.trade_direction.value,
            "status": s.status.value,
            "phase": s.phase_label,
            "tracks": {
                name: {"state": t.label, "since": _iso(t.since), "complete": t.complete}
                for name, t in (
                    ("operations", s.tracks.ops),
                    ("documents", s.tracks.documents),
                    ("money", s.tracks.money),
                    ("regulatory", s.tracks.regulatory),
                )
            },
            "hold_reason": s.hold_reason,
            "cancel_reason": s.cancel_reason,
            "risk": s.risk_level.value,
            "risk_reasons": [{"code": x.code, "message": x.message} for x in s.risk_reasons],
            "open_blocking_discrepancies": s.open_blocking_discrepancies,
            "pol": s.pol,
            "pod": s.pod,
            "destination_country": s.destination_country,
            "incoterm": s.incoterm.value,
            "etd": _iso(s.etd),
            "eta": _iso(s.eta),
            "notes": s.notes,
            "booking": (
                {
                    "status": booking.status.value,
                    "booking_number": booking.booking_number,
                    "vessel": booking.vessel_name,
                    "voyage": booking.voyage_no,
                    "etd": _iso(booking.etd),
                    "eta": _iso(booking.eta),
                }
                if booking
                else None
            ),
            "cutoffs": [{"kind": c.label, "at": _iso(c.at), "done": c.done} for c in s.cutoffs],
            "milestones": [
                {
                    "code": m.code.value,
                    "planned_at": _iso(m.planned_at),
                    "actual_at": _iso(m.actual_at),
                }
                for m in s.milestones
            ],
            "open_tasks": [
                {"title": t.title, "status": t.status.value, "due_at": _iso(t.due_at)}
                for t in s.open_tasks
            ],
            "timeline": [
                {"at": _iso(i.at), "event": i.label, "type": i.type}
                for i in timeline.items[:MAX_TIMELINE]
            ],
        }
        records = [RecordRef("shipment", s.id, s.ref)]
        if s.customer_name:
            records.append(RecordRef("party", s.customer_id, s.customer_name))
        return ToolOutcome.ok(data, records)

    async def _list_cutoffs(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, ListCutoffsInput)
        now = clock.now()
        end = now + timedelta(days=a.within_days)
        rows: list[tuple[datetime, dict[str, JsonValue], RecordRef]] = []
        async with self._repos() as r:
            candidates = await r.lookups.cutoff_candidates(start=now, end=end)
            names = await r.lookups.party_names([s.customer_id for s, _ in candidates])
            for shipment, booking in candidates:
                milestones = await r.shipments.milestones.for_shipment(shipment.id)
                done = frozenset(
                    MilestoneCode(m.code) for m in milestones if m.actual_at is not None
                )
                for c in ShipmentCoordinator.cutoffs_of(booking, done):
                    if not (now <= c.at <= end) or (c.done and not a.include_done):
                        continue
                    hours = int((c.at - now).total_seconds() // 3600)
                    rows.append(
                        (
                            c.at,
                            {
                                "shipment_id": str(shipment.id),
                                "shipment": shipment.ref,
                                "customer": names.get(shipment.customer_id),
                                "cutoff": copy.CUTOFF_LABELS[c.kind.value],
                                "at": _iso(c.at),
                                "hours_left": hours,
                                "done": c.done,
                                "risk": shipment.risk_level,
                                "vessel": booking.vessel_name,
                                "booking_status": booking.status,
                            },
                            RecordRef("shipment", shipment.id, shipment.ref),
                        )
                    )
        rows.sort(key=lambda x: x[0])
        records = list({ref.key: ref for _, _, ref in rows}.values())
        return ToolOutcome.ok(
            {"window_days": a.within_days, "cutoffs": [row for _, row, _ in rows]}, records
        )

    async def _get_party(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, GetPartyInput)
        async with self._repos() as r:
            party = (
                await r.parties.get_live(a.party_id)
                if a.party_id is not None
                else await r.lookups.party_by_name(a.name or "")
            )
            if party is None:
                raise NotFoundError(copy.PURSER["not_found"])
            contacts = await r.lookups.contacts(party.id)
            learned = (
                await self._memory(r).retrieve(
                    self.tc.question, [("party", party.id, None)], limit=10
                )
                if self.use_memory
                else []
            )
            memories = [m for m in learned]
        name = party.display_name or party.legal_name
        data: dict[str, JsonValue] = {
            "id": str(party.id),
            "name": name,
            "legal_name": party.legal_name,
            "roles": list(party.roles),
            "country": party.country,
            "default_currency": party.default_currency,
            "payment_terms_days": party.payment_terms_days,
            "preferred_channel": party.preferred_channel,
            "notes": party.notes,
            "contacts": [
                {
                    "id": str(c.id),
                    "name": c.name,
                    "title": c.title,
                    "primary": c.is_primary,
                    "has_email": bool(c.email),
                    "has_whatsapp": bool(c.whatsapp),
                }
                for c in contacts
            ],
            "confirmed_facts": [{"id": str(m.id), "text": m.text} for m in memories],
        }
        if Permission.FINANCE_READ in self._perms and party.credit_limit_amount is not None:
            data["credit_limit"] = {
                "amount": format(party.credit_limit_amount, "f"),
                "currency": party.credit_limit_currency,
            }
        records = [RecordRef("party", party.id, name)]
        records += [RecordRef("memory", m.id, _short(m.text)) for m in memories]
        return ToolOutcome.ok(data, records, memory_ids=[m.id for m in memories])

    async def _query_metrics(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, QueryMetricsInput)
        start = _start_of(a.period_from)
        end = _start_of(a.period_to + timedelta(days=1)) if a.period_to else None
        metric = a.metric
        finance = {
            Metric.SHIPMENT_VALUE_BY_CUSTOMER,
            Metric.RECEIVABLES_AGEING,
            Metric.INCENTIVE_CLAIMS_PENDING,
        }
        if metric in finance and Permission.FINANCE_READ not in self._perms:
            return ToolOutcome.fail(ToolStatus.DENIED, copy.PURSER["tool_denied"])
        if (
            metric is Metric.PENDING_APPROVALS_BY_AUTOMATION
            and self.tc.actor.entity_ids is not None
        ):
            # Approvals belong to no entity (#101 precedent): an empty list would read as "nothing
            # is pending" for a member limited to some entities.
            return ToolOutcome.fail(
                ToolStatus.NOT_AVAILABLE, copy.PURSER_NOT_AVAILABLE["approvals_all_entities"]
            )
        if metric in {
            Metric.FREIGHT_QUOTE_COMPARISON,
            Metric.INCENTIVE_CLAIMS_PENDING,
            Metric.RECEIVABLES_AGEING,
        }:
            return await self._module_metric(a)
        rows: list[JsonValue]
        async with self._repos() as r:
            q = r.lookups
            match metric:
                case (
                    Metric.SHIPMENTS_BY_PHASE
                    | Metric.SHIPMENTS_BY_RISK
                    | Metric.SHIPMENTS_BY_DESTINATION
                ):
                    dimension = metric.value.removeprefix("shipments_by_")
                    counts = await q.shipments_by(
                        dimension, start=start, end=end, customer_id=a.customer_id
                    )
                    rows = [{"key": c.key, "count": c.count} for c in counts]
                case Metric.OPEN_DISCREPANCIES_BY_SEVERITY:
                    counts = await q.open_discrepancies_by_severity(customer_id=a.customer_id)
                    rows = [{"key": c.key, "count": c.count} for c in counts]
                case Metric.QUOTATIONS_BY_STATUS:
                    counts = await q.quotations_by_status(
                        start=start, end=end, customer_id=a.customer_id
                    )
                    rows = [{"key": c.key, "count": c.count} for c in counts]
                case Metric.PENDING_APPROVALS_BY_AUTOMATION:
                    counts = await q.pending_approvals_by_automation()
                    rows = [{"key": c.key, "count": c.count} for c in counts]
                case Metric.SHIPMENT_VALUE_BY_CUSTOMER:
                    amounts = await q.shipment_value_by_customer(
                        start=start, end=end, customer_id=a.customer_id
                    )
                    rows = [
                        {
                            "customer_id": x.key,
                            "customer": x.label,
                            "currency": x.currency,
                            "amount": format(x.amount.quantize(QUANT), "f"),
                            "shipments": x.count,
                        }
                        for x in amounts
                    ]
                case _:  # pragma: no cover - every metric is handled above
                    return ToolOutcome.fail(ToolStatus.ERROR, copy.PURSER["not_found"])
        return ToolOutcome.ok(
            {
                "metric": metric.value,
                "period_from": a.period_from.isoformat() if a.period_from else None,
                "period_to": a.period_to.isoformat() if a.period_to else None,
                "rows": rows,
            }
        )

    async def _module_metric(self, a: QueryMetricsInput) -> ToolOutcome:
        metric = a.metric
        if self.sources is None:
            key = {
                Metric.FREIGHT_QUOTE_COMPARISON: "freight_quotes",
                Metric.INCENTIVE_CLAIMS_PENDING: "incentives",
            }.get(metric, "receivables")
            return ToolOutcome.fail(ToolStatus.NOT_AVAILABLE, copy.PURSER_NOT_AVAILABLE[key])
        if metric is Metric.FREIGHT_QUOTE_COMPARISON:
            # Quotes are what we pay: cost access (ADR 0025).
            if not field_visible(self.tc.actor.policy, FieldClass.COST, SensitiveResource.FREIGHT):
                return ToolOutcome.fail(ToolStatus.DENIED, copy.PURSER["tool_denied"])
            result = await self.sources.freight_comparison(self.ctx)
        elif metric is Metric.INCENTIVE_CLAIMS_PENDING:
            result = await self.sources.incentives_pending(
                self.ctx, period_from=a.period_from, period_to=a.period_to
            )
        else:
            result = await self.sources.receivables(
                self.ctx, party_id=a.customer_id, overdue_only=False
            )
            result.data["metric"] = metric.value
        return ToolOutcome.ok(result.data, result.records)

    async def _get_receivables(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, GetReceivablesInput)
        if self.sources is None:
            return ToolOutcome.fail(
                ToolStatus.NOT_AVAILABLE, copy.PURSER_NOT_AVAILABLE["receivables"]
            )
        result = await self.sources.receivables(
            self.ctx, party_id=a.party_id, overdue_only=a.overdue_only
        )
        return ToolOutcome.ok(result.data, result.records)

    # --- #669 list_alerts
    async def _list_alerts(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, ListAlertsInput)
        async with self._repos() as r:
            feed = AlertFeedService(self.ctx, r.lookups.db, self.tc.actor)
            page = await feed.list(
                AlertFilters(
                    kinds=tuple(a.kinds),
                    severities=tuple(a.severities),
                    assignee="me" if a.mine else None,
                ),
                cursor=None,
                limit=a.limit,
            )
        subject_types = {t.value for t in SubjectType}
        items: list[JsonValue] = [
            {
                "key": i.key,
                "kind": i.kind.value,
                "severity": i.severity.value,
                "title": i.title,
                "message": i.message,
                "due_on": i.due_on.isoformat() if i.due_on else None,
                "days_left": i.days_left,
                "amount": (
                    {
                        "currency": i.amount.currency,
                        "amount": str(i.amount.amount) if i.amount.amount is not None else None,
                    }
                    if i.amount is not None
                    else None
                ),
                "assignee_name": i.assignee_name,
                "href": i.subject.href,
            }
            for i in page.items
        ]
        records = [
            RecordRef(i.subject.type, i.subject.id, i.subject.ref or i.title)
            for i in page.items
            if i.subject.type in subject_types
        ]
        counts: JsonValue = page.counts.model_dump(mode="json")
        return ToolOutcome.ok({"counts": counts, "items": items}, records)

    # --- end #669

    async def _get_tracking(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, GetTrackingInput)
        if self.sources is None:
            return ToolOutcome.fail(ToolStatus.NOT_AVAILABLE, copy.PURSER_NOT_AVAILABLE["tracking"])
        result = await self.sources.tracking(self.ctx, a.shipment_id)
        return ToolOutcome.ok(result.data, result.records)

    async def _search_documents(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, SearchDocumentsInput)
        async with self._repos() as r:
            docs = await r.lookups.documents(
                shipment_id=a.shipment_id,
                document_type=a.document_type,
                q=a.q,
                limit=a.limit,
                exclude_cost_bearing=not cost_documents_visible(self.tc.actor.policy),
            )
            fields = await r.lookups.document_fields([d.id for d in docs])
        items: list[JsonValue] = []
        untrusted: list[UntrustedText] = []
        records: list[RecordRef] = []
        for d in docs:
            label = copy.DOCUMENT_TYPES.get(d.document_type_code, d.document_type_code)
            items.append(
                {
                    "id": str(d.id),
                    "type": d.document_type_code,
                    "status": d.status,
                    "source": d.source,
                    "shipment_id": str(d.shipment_id) if d.shipment_id else None,
                    "issued_on": d.issued_on.isoformat() if d.issued_on else None,
                    "fields": len(fields.get(d.id, [])),
                }
            )
            records.append(RecordRef("document", d.id, label))
            lines = [
                f"{f.field_key}{f'[{f.row_index}]' if f.row_index is not None else ''}: "
                f"{self._field_text(f.field_key, f.value_text)} ({f.status})"
                for f in fields.get(d.id, [])
            ]
            if d.doc_number:
                lines.insert(0, f"document number: {d.doc_number}")
            if lines:
                untrusted.append(UntrustedText("\n".join(lines), source="document", ref=str(d.id)))
        return ToolOutcome.ok({"documents": items}, records, untrusted=untrusted)

    def _field_text(self, field_key: str, value: str | None) -> str:
        """Bank details read from documents, masked for roles that don't see them in full."""
        if (
            value
            and is_sensitive_field(field_key)
            and not field_visible(self.tc.actor.policy, FieldClass.BANK, SensitiveResource.DOCUMENT)
        ):
            return mask_tail(value) or ""
        return value or ""

    async def _search_messages(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, SearchMessagesInput)
        async with self._repos() as r:
            threads = await r.lookups.threads(
                q=a.q, shipment_id=a.shipment_id, party_id=a.party_id, limit=a.limit
            )
            names = await r.lookups.party_names([t.party_id for t in threads if t.party_id])
        items: list[JsonValue] = []
        untrusted: list[UntrustedText] = []
        records: list[RecordRef] = []
        for t in threads:
            when = t.last_message_at or t.created_at
            items.append(
                {
                    "id": str(t.id),
                    "channel": t.channel,
                    "party": names.get(t.party_id) if t.party_id else None,
                    "shipment_id": str(t.shipment_id) if t.shipment_id else None,
                    "messages": t.message_count,
                    "last_message_at": _iso(t.last_message_at),
                    "held": t.held,
                    "risk_flags": list(t.risk_flags),
                }
            )
            records.append(RecordRef("message_thread", t.id, f"{t.channel} {when:%d %b}"))
            text = "\n".join(
                x
                for x in (
                    f"subject: {t.subject}" if t.subject else None,
                    f"summary: {t.summary}" if t.summary else None,
                    f"latest: {t.last_message_preview}" if t.last_message_preview else None,
                )
                if x
            )
            if text:
                untrusted.append(UntrustedText(text, source=t.channel, ref=str(t.id)))
        return ToolOutcome.ok({"threads": items}, records, untrusted=untrusted)

    # ================================================================ drafts (approvals only)

    def _risk_flags(self) -> list[str]:
        flags = [RiskFlag.CHAT_DRAFT.value]
        if self.tc.untrusted_history:
            flags.append(RiskFlag.UNTRUSTED_CONTEXT.value)
        return flags

    def _reasoning(self, reason: str, if_approved: str) -> Reasoning:
        return Reasoning(
            trigger=copy.PURSER["trigger"].format(question=_short(self.tc.question, 1900)),
            reasoning=reason[:2000],
            if_approved=if_approved,
        )

    async def _propose(self, r: PurserToolRepositories, proposal: ProposalCreate) -> ToolOutcome:
        outcome = await self._approvals(r).propose(proposal)
        approval = outcome.approval
        return ToolOutcome.ok(
            {
                "approval_id": str(approval.id),
                "summary": approval.summary,
                "status": approval.status.value,
                "waiting_in": "Approvals",
            },
            [RecordRef("approval", approval.id, _short(approval.summary))],
            message=copy.PURSER["draft_waiting"].format(summary=approval.summary),
            approval_ids=[approval.id],
        )

    async def _draft_message(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, DraftMessageInput)
        async with self._repos() as r:
            party = await r.parties.get_live(a.party_id)
            if party is None:
                raise NotFoundError(copy.PURSER["not_found"])
            if a.shipment_id is not None:
                # Read through the entity-scoped session: another entity's (or an unknown)
                # shipment is not found, and no approval is raised about it.
                await (await self._shipments(r)).get(a.shipment_id)
            channel = Channel(a.channel or party.preferred_channel or Channel.EMAIL.value)
            if channel not in (Channel.EMAIL, Channel.WHATSAPP):
                channel = Channel.EMAIL
            contacts = await r.lookups.contacts(party.id)
            contact = next(
                (c for c in contacts if (c.email if channel is Channel.EMAIL else c.whatsapp)),
                None,
            )
            name = party.display_name or party.legal_name
            if contact is None:
                return ToolOutcome.fail(
                    ToolStatus.ERROR,
                    copy.PURSER["no_contact"].format(name=name, channel=channel.value),
                )
            payload: dict[str, JsonValue] = {"body": a.body}
            if a.subject:
                payload["subject"] = a.subject
            proposal = ProposalCreate(
                automation=AutomationKey.PURSER,
                action_type=ActionType.SEND_MESSAGE,
                summary=_short(f"Message to {name}: {a.subject or a.body}", 300),
                subject_type="shipment" if a.shipment_id else None,
                subject_id=a.shipment_id,
                channel=channel,
                recipient_party_id=party.id,
                recipient_contact_ids=[contact.id],
                payload=payload,
                reasoning=self._reasoning(
                    a.reason, copy.PURSER["if_approved_message"].format(name=name)
                ),
                risk_flags=self._risk_flags(),
                inbound_excerpts=[x[:4000] for x in self.tc.untrusted_history[:5]],
            )
            return await self._propose(r, proposal)

    async def _draft_document(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, DraftDocumentInput)
        async with self._repos() as r:
            payload: dict[str, JsonValue] = {
                "document_kind": a.kind.value,
                "title": a.title,
                "notes": a.notes,
            }
            if a.kind is DraftDocumentKind.PRICE_LIST:
                payload.update(await self._price_list(r, a))
            else:
                if a.shipment_id is not None:
                    await (await self._shipments(r)).get(a.shipment_id)
                    payload["shipment_id"] = str(a.shipment_id)
            if a.customer_id is not None:
                if await r.parties.get_live(a.customer_id) is None:
                    raise NotFoundError(copy.PURSER["not_found"])
                payload["customer_id"] = str(a.customer_id)
            kind_label = a.kind.value.replace("_", " ")
            proposal = ProposalCreate(
                automation=AutomationKey.PURSER,
                action_type=ActionType.FINALIZE_DOCUMENT,
                summary=_short(f"Draft {kind_label}: {a.title}", 300),
                subject_type="shipment" if a.shipment_id else None,
                subject_id=a.shipment_id,
                payload=payload,
                reasoning=self._reasoning(
                    a.reason, copy.PURSER["if_approved_document"].format(kind=kind_label)
                ),
                risk_flags=self._risk_flags(),
            )
            return await self._propose(r, proposal)

    async def _price_list(
        self, r: PurserToolRepositories, a: DraftDocumentInput
    ) -> dict[str, JsonValue]:
        products = (
            await r.lookups.products(a.product_ids)
            if a.product_ids
            else await r.lookups.active_products(limit=50)
        )
        ids = [p.id for p in products]
        prices = await r.lookups.latest_quoted_prices(
            ids, currency=a.currency, customer_id=a.customer_id
        )
        if a.customer_id is not None and len(prices) < len(ids):
            general = await r.lookups.latest_quoted_prices(ids, currency=a.currency)
            prices = {**general, **prices}
        currency = a.currency or _most_common([p.currency for p in prices.values()])
        if currency is None:
            tenant = await r.tenants.get(self.ctx.tenant_id)
            currency = tenant.base_currency if tenant else "USD"
        lines: list[JsonValue] = []
        for p in products:
            price = prices.get(p.id)
            usable = price is not None and price.currency == currency
            lines.append(
                {
                    "product_id": str(p.id),
                    "sku": p.sku,
                    "name": p.name,
                    "hs_code": p.hs_code,
                    "unit": price.unit if price and usable else p.unit,
                    "unit_price": format(price.unit_price.quantize(QUANT), "f")
                    if price and usable
                    else None,
                    "price_source": price.quotation_ref if price and usable else None,
                    "note": None if usable else copy.PURSER["price_missing"],
                }
            )
        return {
            "currency": currency,
            "valid_from": a.valid_from.isoformat() if a.valid_from else None,
            "valid_to": a.valid_to.isoformat() if a.valid_to else None,
            "lines": lines,
        }

    async def _draft_quotation(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, DraftQuotationInput)
        async with self._repos() as r:
            party = await r.parties.get_live(a.customer_id)
            if party is None:
                raise NotFoundError(copy.PURSER["not_found"])
            ids = [x.product_id for x in a.lines]
            products = {p.id: p for p in await r.lookups.products(ids)}
            if len(products) != len(set(ids)):
                raise NotFoundError(copy.PURSER["not_found"])
            currency = a.currency or party.default_currency
            prices = await r.lookups.latest_quoted_prices(
                ids, currency=currency, customer_id=party.id
            )
            missing = [i for i in ids if i not in prices]
            if missing:
                prices = {
                    **await r.lookups.latest_quoted_prices(missing, currency=currency),
                    **prices,
                }
            if not prices:
                return ToolOutcome.fail(ToolStatus.ERROR, copy.PURSER["no_prices"])
            currency = currency or _most_common([p.currency for p in prices.values()])
            assert currency is not None
            total = Decimal(0)
            lines: list[JsonValue] = []
            for line in a.lines:
                price = prices.get(line.product_id)
                usable = price is not None and price.currency == currency
                amount = (
                    (line.quantity * price.unit_price).quantize(QUANT) if price and usable else None
                )
                if amount is not None:
                    total += amount
                lines.append(
                    {
                        "product_id": str(line.product_id),
                        "name": products[line.product_id].name,
                        "quantity": format(line.quantity, "f"),
                        "unit": line.unit,
                        "unit_price": format(price.unit_price.quantize(QUANT), "f")
                        if price and usable
                        else None,
                        "line_amount": format(amount, "f") if amount is not None else None,
                        "price_source": price.quotation_ref if price and usable else None,
                    }
                )
            if total <= 0:
                return ToolOutcome.fail(ToolStatus.ERROR, copy.PURSER["no_prices"])
            name = party.display_name or party.legal_name
            # A quotation always belongs to an entity (#631): the one the member chose (or a
            # restricted member's home), else the workspace default, like a root record's
            # `set_entity_id`. A member of another entity can't see or approve it.
            entity_id = self.ctx.entity_id
            if entity_id is None:
                entity_id = (await LegalEntityRepository(r.approvals.session).default()).id
            proposal = ProposalCreate(
                automation=AutomationKey.PURSER,
                action_type=ActionType.CHANGE_BUYER_COMMITMENT,
                summary=_short(f"Quotation for {name}: {currency} {total:f}", 300),
                subject_type="party",
                subject_id=party.id,
                recipient_party_id=party.id,
                payload={
                    "document_kind": "quotation",
                    "currency": currency,
                    "incoterm": a.incoterm,
                    "lines": lines,
                    "total": format(total, "f"),
                },
                reasoning=self._reasoning(
                    a.reason, copy.PURSER["if_approved_quotation"].format(name=name)
                ),
                risk_flags=self._risk_flags(),
                money=MoneyIn(amount=total, currency=currency),
                entity_id=entity_id,
            )
            return await self._propose(r, proposal)

    async def _propose_rule(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, ProposeRuleInput)
        async with self._repos() as r:
            rules = RulePackService(
                self.ctx,
                r.rule_packs,
                r.rule_pack_versions,
                r.doc_rules,
                r.doc_dependencies,
                r.rule_suggestions,
                r.audit,
                r.events,
            )
            spec = RuleSpec(
                rule_key=f"purser.{a.document_type.lower()}.{uuid.uuid4().hex[:8]}",
                name=a.title,
                document_type_code=a.document_type,
                conditions=RuleConditions(
                    destination_countries=list(a.destination_countries),
                    hs_prefixes=list(a.hs_prefixes),
                ),
                provider=RuleProvider.SELLER,
                needed_by_stage=RequirementStage.DOCS,
                note=a.reason[:2000],
            )
            suggestion = await rules.create_suggestion(
                RuleSuggestionCreate(
                    title=a.title,
                    rule_pack_id=a.rule_pack_id,
                    proposed_rule=spec,
                    evidence=[
                        SuggestionEvidence(
                            kind="purser",
                            ref=str(self.tc.conversation_id),
                            summary=_short(self.tc.question, 1000),
                        )
                    ],
                    source=RuleSuggestionSource.AI,
                )
            )
            proposal = ProposalCreate(
                automation=AutomationKey.PURSER,
                action_type=ActionType.ADOPT_RULE,
                summary=_short(f"Add rule: {a.title}", 300),
                subject_type="rule_suggestion",
                subject_id=suggestion.id,
                payload={
                    "suggestion_id": str(suggestion.id),
                    "title": a.title,
                    "document_type": a.document_type,
                },
                reasoning=self._reasoning(a.reason, copy.PURSER["if_approved_rule"]),
                risk_flags=self._risk_flags(),
            )
            out = await self._propose(r, proposal)
        return ToolOutcome.ok(
            {**out.data, "rule_suggestion_id": str(suggestion.id)},
            [*out.records, RecordRef("rule_suggestion", suggestion.id, _short(a.title))],
            message=copy.PURSER["rule_waiting"].format(title=a.title),
            approval_ids=out.approval_ids,
        )

    async def _propose_memory(self, a: ToolInput) -> ToolOutcome:
        assert isinstance(a, ProposeMemoryInput)
        async with self._repos() as r:
            memory = self._memory(r)
            item = await memory.propose(
                MemoryProposal(
                    scope=a.scope,
                    scope_id=a.scope_id,
                    scope_key=a.scope_key,
                    kind=a.kind,
                    text=a.text,
                    source=MemorySource.PURSER,
                    provenance=[
                        ProvenanceEntry(
                            kind="purser_conversation",
                            ref=str(self.tc.conversation_id),
                            summary=_short(self.tc.question, 500),
                            at=clock.now(),
                        )
                    ],
                    confidence=Decimal("0.5"),
                )
            )
            proposal = ProposalCreate(
                automation=AutomationKey.PURSER,
                action_type=ActionType.CONFIRM_MEMORY,
                summary=_short(f"Remember: {a.text}", 300),
                subject_type="memory_item",
                subject_id=item.id,
                recipient_party_id=a.scope_id if a.scope.value == "party" else None,
                payload={"memory_id": str(item.id), "text": a.text, "scope": a.scope.value},
                reasoning=self._reasoning(a.reason, copy.PURSER["if_approved_memory"]),
                risk_flags=self._risk_flags(),
            )
            out = await self._propose(r, proposal)
            await memory.link_approval(item.id, out.approval_ids[0])
        return ToolOutcome.ok(
            {**out.data, "memory_id": str(item.id), "status": "proposed"},
            out.records,
            message=copy.PURSER["memory_waiting"].format(text=_short(a.text)),
            approval_ids=out.approval_ids,
            memory_ids=[item.id],
        )


# ---------------------------------------------------------------- helpers


def _iso(at: datetime | date | None) -> str | None:
    return at.isoformat() if at is not None else None


def _short(text: str, limit: int = 120) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _start_of(day: date | None) -> datetime | None:
    return datetime.combine(day, time.min, tzinfo=UTC) if day is not None else None


def _most_common(values: Sequence[str]) -> str | None:
    return Counter(values).most_common(1)[0][0] if values else None


# --- #600 Purser run_report


def refused_outcome(report: Report, dropped: Sequence[Dropped]) -> ToolOutcome:
    """Nothing ran: what was refused, and the report's own filters, groupings and sort columns."""
    entry: JsonValue = json.loads(offered_catalogue({report.key: report}))[0]
    items: list[JsonValue] = [{"key": d.key, "reason": d.reason} for d in dropped]
    return ToolOutcome(
        ToolStatus.ERROR,
        data={"dropped": items, "report": entry},
        message=copy.PURSER["report_refused"],
    )


def report_outcome(data: ReportData) -> ToolOutcome:
    """A report's first page as the model reads it: rows without ids, money as exact strings, and
    the linked records as citable references."""
    dumped = data.model_dump(mode="json")
    columns: list[JsonValue] = [
        {"key": c["key"], "label": c["label"], "type": c["type"], "currency": c["currency"]}
        for c in dumped["columns"]
    ]
    body: dict[str, JsonValue] = {
        "report": dumped["key"],
        "title": dumped["title"],
        "as_of": dumped["as_of"],
        "base_currency": dumped["base_currency"],
        "filters": dumped["filters"],
        "group_by": dumped["group_by"],
        "sort": dumped["sort"],
        "columns": columns,
        "rows": [{"group": r["group"], "values": r["values"]} for r in dumped["rows"]],
        "groups": dumped["groups"],
        "totals": dumped["totals"],
        "costs_visible": dumped["costs_visible"],
        "amounts_visible": dumped["amounts_visible"],
        "missing_rates": dumped["missing_rates"],
        "notes": dumped["notes"],
        "more": data.next_cursor is not None,
    }
    records: dict[tuple[str, uuid.UUID], RecordRef] = {}
    for row in data.rows:
        for column in data.columns:
            link = row.links.get(column.key)
            if column.link_type and link is not None:
                cell = row.values.get(column.key)
                ref = RecordRef(column.link_type, link, "" if cell is None else str(cell))
                records.setdefault(ref.key, ref)
    return ToolOutcome.ok(body, list(records.values()))


# --- end #600
