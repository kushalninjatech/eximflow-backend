"""The sales desk's snapshot: one read per source, every fact typed with provenance (ADR 0210
§4.2 step 1, ADR 0456 "Sales desk (#83)").

Sources, each through its repository on the turn's (or the Next steps request's) transaction:
the requirement (enquiry) and its lines; the workspace's time zone; the requirement's analysis
(gaps); messages sent from the requirement and whether the buyer replied on that conversation;
the requirement's quotations (the latest revision of each, oldest first), their lines, buyer
responses, generated quotation documents and the margin floor; the sales order once accepted and
the buyer's current PO with its comparison; the buyer's master-data contact.

Facts are flat keys (`q.<n>.status`, `po.diffs` ...). Gaps come from a reader over an outside
enquiry, so they are `ai_untrusted_input` (codes only); a buyer PO read by AI is too. Our records
are `person`; parties and contacts `master_data`; derived flags `deterministic`. Quotation
lists are capped here, oldest first, so the plan stays inside the selector's limits.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.ai.desks.base import CaseRef, DeskScope
from app.ai.desks.snapshot import CODE, Fact, RecordVersion, Snapshot, fact
from app.core.constants import OutboxStatus
from app.core.desk_constants import DeskKey, Provenance
from app.core.order_constants import (
    QuotationStatus,
    RequirementField,
    SalesOrderStatus,
)
from app.core.sell_constants import (
    DECIDABLE,
    CaptureMethod,
    DifferenceDecision,
    DifferenceSeverity,
    DifferenceStatus,
)
from app.core.subjects import SubjectType
from app.models.orders import Quotation, Requirement, SalesOrder
from app.repositories.approval import ApprovalRepository
from app.repositories.buyer_po import BuyerPoDifferenceRepository, BuyerPoRepository
from app.repositories.company import ApprovalLimitSettingsRepository
from app.repositories.compose import GeneratedDocumentRepository
from app.repositories.identity import TenantRepository
from app.repositories.intake import RequirementAnalysisRepository
from app.repositories.message import MessageRepository
from app.repositories.messaging import OutboundMessageRepository, sent_filter
from app.repositories.orders import (
    ListFilters,
    OrderLookupRepository,
    QuotationLineRepository,
    QuotationRepository,
    RequirementLineRepository,
    RequirementRepository,
    SalesOrderRepository,
)
from app.repositories.party import ContactRepository
from app.repositories.sales import QuotationResponseRepository
from app.services.order_support import margin_gate
from app.validators.incoterms import validate_incoterm

# At most this many quotations (distinct refs, latest revision each), oldest first: a turn then
# has at most 5 quotation items + 5 others (ADR 0456 "Sales desk (#83)").
MAX_QUOTATIONS = 5
# The newest messages sent from the requirement that are looked at for the clarifying question.
MAX_SENT = 10
# The analysis is done when it completed; a gap list from a run that needs review still counts.
ANALYSED = frozenset({"completed", "needs_review"})
# Quotation statuses that are a live offer (draft, out with the buyer, or taken).
LIVE = frozenset(
    {QuotationStatus.DRAFT.value, QuotationStatus.SENT.value, QuotationStatus.ACCEPTED.value}
)
# Gap codes the clarifying question can ask about (the analysis reports these fields).
GAP_CODES = frozenset(f.value for f in RequirementField)
GENERATED_QUOTATION = "QUOTATION"

P = Provenance


def zone_of(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _empty(case: CaseRef, now: datetime) -> Snapshot:
    return Snapshot(
        desk=DeskKey.SALES,
        subject_type=SubjectType.REQUIREMENT.value,
        subject_id=case.subject_id,
        taken_at=now,
    )


async def read_snapshot(scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
    req = await scope.repo(RequirementRepository).get_one(case.subject_id)
    if req is None:
        return _empty(case, now)
    facts: dict[str, Fact] = {}
    versions = [RecordVersion(subject_type="requirement", subject_id=req.id, version=req.version)]
    src = f"requirement:{req.id}"
    lines = await scope.repo(RequirementLineRepository).for_parent(req.id)
    tenant = await scope.repo(TenantRepository).get(scope.ctx.tenant_id)
    facts["req.ref"] = fact(req.ref[:300], P.PERSON, src)
    facts["req.status"] = fact(req.status, P.DETERMINISTIC, src)
    facts["req.created_at"] = fact(req.created_at, P.DETERMINISTIC, src)
    facts["req.lines"] = fact(len(lines), P.PERSON, src)
    facts["req.owner"] = fact(str(req.owner_user_id) if req.owner_user_id else None, P.PERSON, src)
    facts["workspace.time_zone"] = fact(
        str(zone_of(tenant.timezone if tenant else None)),
        P.MASTER_DATA,
        f"tenant:{scope.ctx.tenant_id}",
    )
    await _analysis(scope, req, facts)
    await _clarifying(scope, req, facts)
    await _buyer(scope, req, facts)
    quotations = await _quotations(scope, req, facts, versions, now)
    await _order(scope, req, quotations, facts, versions)
    return Snapshot(
        desk=DeskKey.SALES,
        subject_type=SubjectType.REQUIREMENT.value,
        subject_id=req.id,
        taken_at=now,
        facts=facts,
        versions=tuple(versions),
    )


async def _analysis(scope: DeskScope, req: Requirement, facts: dict[str, Fact]) -> None:
    row = await scope.repo(RequirementAnalysisRepository).for_requirement(req.id)
    src = f"requirement_analysis:{row.id}" if row else f"requirement:{req.id}"
    analysed = row is not None and row.status in ANALYSED
    facts["analysis.done"] = fact(analysed, P.DETERMINISTIC, src)
    if row is None or not analysed:
        return
    gaps = [g for g in row.gaps or [] if g in GAP_CODES and CODE.fullmatch(g)]
    # What a reader found missing in an enquiry from outside the company: codes only.
    facts["analysis.gaps"] = fact(sorted(set(gaps)), P.AI_UNTRUSTED_INPUT, src)
    facts["analysis.clarify_approval"] = fact(
        str(row.clarifying_approval_id) if row.clarifying_approval_id else None,
        P.DETERMINISTIC,
        src,
    )


def _clarify_approval(dedupe_key: str | None) -> bool:
    """A desk's own clarifying question (`desk:<case>:rfq_gaps:<kind>:<hash>`)."""
    return bool(dedupe_key) and ":rfq_gaps:" in str(dedupe_key)


async def _clarifying(scope: DeskScope, req: Requirement, facts: dict[str, Fact]) -> None:
    """The newest clarifying question sent from the requirement (the analysis' or this desk's)
    and whether an inbound message arrived on its conversation after it."""
    src = f"requirement:{req.id}"
    analysis = facts.get("analysis.clarify_approval")
    smart = analysis.value if analysis is not None else None
    rows = await scope.repo(OutboundMessageRepository).sent_for(
        sent_filter(SubjectType.REQUIREMENT, req.id), after=None, limit=MAX_SENT
    )
    approvals = scope.repo(ApprovalRepository)
    sent_at: datetime | None = None
    thread: uuid.UUID | None = None
    for row in rows:  # newest first
        if row.outbox_status != OutboxStatus.SENT.value or row.sent_at is None:
            continue
        approval_id = row.message.approval_id
        if str(approval_id) != smart:
            approval = await approvals.get(approval_id)
            if approval is None or not _clarify_approval(approval.dedupe_key):
                continue
        sent_at, thread = row.sent_at, row.message.thread_id
        break
    if sent_at is not None and thread is None and req.source_message_id is not None:
        source = await scope.repo(MessageRepository).get_by_id(req.source_message_id)
        thread = source.thread_id if source else None
    replied = False
    if sent_at is not None and thread is not None:
        newest = await scope.repo(OutboundMessageRepository).inbound_texts(thread, limit=1)
        replied = any((m.sent_at or m.created_at) > sent_at for m in newest)
    facts["clarify.sent_at"] = fact(sent_at, P.DETERMINISTIC, src)
    facts["clarify.replied"] = fact(replied, P.DETERMINISTIC, src)
    pending = False
    if sent_at is None and isinstance(smart, str):
        approval = await approvals.get(uuid.UUID(smart))
        pending = approval is not None and approval.status == "pending"
    facts["clarify.pending"] = fact(pending, P.DETERMINISTIC, src)


async def _buyer(scope: DeskScope, req: Requirement, facts: dict[str, Fact]) -> None:
    """`party.buyer.id/name/contact/contact_name`: the customer and its first contact with an
    email address (primary first), from master data."""
    if req.customer_id is None:
        return
    source = f"party:{req.customer_id}"
    parties = await scope.repo(OrderLookupRepository).parties([req.customer_id])
    party = parties.get(req.customer_id)
    contact = next(
        (c for c in await scope.repo(ContactRepository).for_party(req.customer_id) if c.email),
        None,
    )
    facts["party.buyer.id"] = fact(str(req.customer_id), P.MASTER_DATA, source)
    facts["party.buyer.name"] = fact(party.name[:300] if party else None, P.MASTER_DATA, source)
    facts["party.buyer.contact"] = fact(str(contact.id) if contact else None, P.MASTER_DATA, source)
    facts["party.buyer.contact_name"] = fact(
        contact.name[:300] if contact else None, P.MASTER_DATA, source
    )


def latest_revisions(rows: Sequence[Quotation]) -> list[Quotation]:
    """The latest revision of each quotation (a superseded one never counts), oldest first."""
    newest: dict[str, Quotation] = {}
    for q in rows:
        held = newest.get(q.ref)
        if held is None or q.revision > held.revision:
            newest[q.ref] = q
    return sorted(
        (q for q in newest.values() if q.archived_at is None),
        key=lambda q: (q.created_at, q.id),
    )


async def _quotations(
    scope: DeskScope,
    req: Requirement,
    facts: dict[str, Fact],
    versions: list[RecordVersion],
    now: datetime,
) -> list[Quotation]:
    rows = latest_revisions(await scope.repo(QuotationRepository).for_requirement(req.id))
    live = [q for q in rows if q.status in LIVE]
    facts["q.live"] = fact(len(live), P.DETERMINISTIC, f"requirement:{req.id}")
    shown = live[:MAX_QUOTATIONS]
    facts["q.count"] = fact(len(shown), P.DETERMINISTIC, f"requirement:{req.id}")
    if not shown:
        return []
    lines = await scope.repo(QuotationLineRepository).for_parents([q.id for q in shown])
    limits = await scope.repo(ApprovalLimitSettingsRepository).current()
    floor = limits.margin_floor_pct if limits is not None else None
    responses = scope.repo(QuotationResponseRepository)
    generated = scope.repo(GeneratedDocumentRepository)
    for n, q in enumerate(shown):
        src = f"quotation:{q.id}"
        versions.append(RecordVersion(subject_type="quotation", subject_id=q.id, version=q.version))
        answered = await responses.for_quotation(q.id)
        last = answered[-1] if answered else None
        docs, _ = await generated.search(
            shipment_id=None,
            sales_order_id=None,
            document_type_code=GENERATED_QUOTATION,
            cursor=None,
            limit=1,
            quotation_id=q.id,
        )
        place_ok = q.incoterm is None or not validate_incoterm(q.incoterm, q.incoterm_place).errors
        facts[f"q.{n}.id"] = fact(str(q.id), P.PERSON, src)
        facts[f"q.{n}.ref"] = fact(q.ref[:300], P.PERSON, src)
        facts[f"q.{n}.revision"] = fact(q.revision, P.PERSON, src)
        facts[f"q.{n}.status"] = fact(q.status, P.DETERMINISTIC, src)
        facts[f"q.{n}.lines"] = fact(len(lines.get(q.id, [])), P.PERSON, src)
        facts[f"q.{n}.priced"] = fact(q.pricing_status == "complete", P.DETERMINISTIC, src)
        facts[f"q.{n}.valid_until"] = fact(q.valid_until, P.PERSON, src)
        facts[f"q.{n}.sent_at"] = fact(q.sent_at, P.DETERMINISTIC, src)
        facts[f"q.{n}.total"] = fact(q.total_amount, P.DETERMINISTIC, src)
        facts[f"q.{n}.currency"] = fact(q.currency, P.PERSON, src)
        facts[f"q.{n}.margin_blocked"] = fact(
            margin_gate(q, floor).required or q.margin_approval_status in ("requested", "rejected"),
            P.DETERMINISTIC,
            src,
        )
        facts[f"q.{n}.place_ok"] = fact(place_ok, P.DETERMINISTIC, src)
        facts[f"q.{n}.document"] = fact(
            str(docs[0].document_id) if docs else None, P.DETERMINISTIC, src
        )
        facts[f"q.{n}.responses"] = fact(len(answered), P.PERSON, src)
        facts[f"q.{n}.response"] = fact(last.outcome if last else None, P.PERSON, src)
        facts[f"q.{n}.response_at"] = fact(last.received_at if last else None, P.PERSON, src)
    return shown


async def _order(
    scope: DeskScope,
    req: Requirement,
    quotations: Sequence[Quotation],
    facts: dict[str, Fact],
    versions: list[RecordVersion],
) -> None:
    """The sales order the enquiry became, and the buyer's current PO compared with it."""
    orders, _ = await scope.repo(SalesOrderRepository).search(
        ListFilters(requirement_id=req.id), cursor=None, limit=5
    )
    live = [o for o in orders if o.status != SalesOrderStatus.CANCELLED.value]
    so: SalesOrder | None = live[0] if live else None
    facts["so.present"] = fact(so is not None, P.DETERMINISTIC, f"requirement:{req.id}")
    if so is None:
        return
    src = f"sales_order:{so.id}"
    versions.append(RecordVersion(subject_type="sales_order", subject_id=so.id, version=so.version))
    facts["so.id"] = fact(str(so.id), P.PERSON, src)
    facts["so.ref"] = fact(so.ref[:300], P.PERSON, src)
    facts["so.status"] = fact(so.status, P.DETERMINISTIC, src)
    po = await scope.repo(BuyerPoRepository).current(so.id)
    facts["po.present"] = fact(po is not None, P.DETERMINISTIC, src)
    if po is None:
        return
    psrc = f"buyer_po:{po.id}"
    read = P.AI_UNTRUSTED_INPUT if po.capture_method == CaptureMethod.AI.value else P.PERSON
    diffs = (await scope.repo(BuyerPoDifferenceRepository).for_pos([po.id])).get(po.id, [])
    open_ = [
        d
        for d in diffs
        if d.status == DifferenceStatus.OPEN.value
        and DifferenceSeverity(d.severity) in DECIDABLE
        and d.decision in (DifferenceDecision.PENDING.value, DifferenceDecision.REJECTED.value)
    ]
    rejected = [d for d in open_ if d.decision == DifferenceDecision.REJECTED.value]
    facts["po.id"] = fact(str(po.id), P.DETERMINISTIC, psrc)
    facts["po.revision"] = fact(po.revision_no, P.DETERMINISTIC, psrc)
    facts["po.received_at"] = fact(po.created_at, P.DETERMINISTIC, psrc)
    facts["po.reviewed"] = fact(po.reviewed_at is not None, P.PERSON, psrc)
    # The comparison is our engine's; what it compared was read off the buyer's document.
    facts["po.diffs"] = fact(sorted({d.code for d in open_ if CODE.fullmatch(d.code)}), read, psrc)
    facts["po.rejected"] = fact(
        sorted({d.code for d in rejected if CODE.fullmatch(d.code)}), read, psrc
    )


async def linked_records(scope: DeskScope, case: CaseRef) -> list[tuple[str, uuid.UUID]]:
    """Every quotation of the enquiry (all revisions) and its sales order."""
    out: list[tuple[str, uuid.UUID]] = [
        (SubjectType.QUOTATION.value, q.id)
        for q in await scope.repo(QuotationRepository).for_requirement(case.subject_id)
    ]
    orders, _ = await scope.repo(SalesOrderRepository).search(
        ListFilters(requirement_id=case.subject_id), cursor=None, limit=5
    )
    out += [(SubjectType.SALES_ORDER.value, o.id) for o in orders]
    return out
