"""Shadow mode (ADR 0212): shadow runs, their matches, daily metrics, and the read-only lookups the
comparators make into other modules' records ("what did the person do?"). RLS scopes every query;
retention is the one cross-tenant call (a SECURITY DEFINER function returning a count)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Select, and_, cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.approval_constants import APPROVED_STATUSES, MANUAL_AUTOMATION
from app.core.document_constants import HUMAN_FIELD_STATUSES
from app.core.intake_constants import CommitmentStatus
from app.core.shadow import ShadowJob, ShadowRunStatus, Verdict
from app.core.tracking_constants import FreightQuoteStatus
from app.models.approval import Approval
from app.models.document import Document, DocumentField
from app.models.freight import FreightQuote, FreightQuoteLine
from app.models.intake import Commitment
from app.models.message import MessageAttachment, MessageThread
from app.models.orders import Requirement, SalesOrder
from app.models.payments import PaymentAllocation, PaymentReceived
from app.models.shadow import AIJobMetricDaily, ShadowMatch, ShadowRun
from app.models.shipment import Milestone
from app.repositories.base import BaseRepository

# ================================================================ runs


@dataclass(frozen=True)
class SampleFilters:
    job: ShadowJob
    verdict: Verdict | None = None
    pending: bool = False
    critical_only: bool = False
    action_type: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    # True: only samples a reviewer noted; False: only the rest (BM-203).
    reviewed: bool | None = None


class ShadowRunRepository(BaseRepository[ShadowRun]):
    model = ShadowRun

    async def get_run(self, run_id: uuid.UUID) -> ShadowRun | None:
        stmt = select(ShadowRun).where(ShadowRun.id == run_id).limit(1)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_dedupe_key(self, dedupe_key: str) -> ShadowRun | None:
        stmt = select(ShadowRun).where(ShadowRun.dedupe_key == dedupe_key).limit(1)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_unique(self, run: ShadowRun) -> tuple[ShadowRun, bool]:
        """Insert unless a run with the same dedupe key exists. A partitioned table can't carry a
        unique index without the partition key, so concurrent writers of one key are serialised
        with a transaction-scoped advisory lock instead."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"shadow:{run.tenant_id}:{run.dedupe_key}"},
        )
        existing = await self.by_dedupe_key(run.dedupe_key)
        if existing is not None:
            return existing, False
        return await self.add(run), True

    async def pending(self, *, limit: int) -> builtins.list[ShadowRun]:
        stmt = (
            select(ShadowRun)
            .where(ShadowRun.status == ShadowRunStatus.PENDING.value)
            .order_by(ShadowRun.created_at, ShadowRun.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def count_pending(self, job: ShadowJob, *, since: datetime, until: datetime) -> int:
        stmt = select(func.count()).where(
            ShadowRun.job == job.value,
            ShadowRun.status == ShadowRunStatus.PENDING.value,
            ShadowRun.created_at >= since,
            ShadowRun.created_at < until,
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def last_run_at(self, job: ShadowJob) -> datetime | None:
        stmt = select(func.max(ShadowRun.created_at)).where(ShadowRun.job == job.value)
        return (await self.db.execute(stmt)).scalar_one()

    async def runs_by_day(
        self, *, since: datetime, until: datetime
    ) -> builtins.list[tuple[date, str, str, str, int]]:
        """(day, job, action_type, recipient_class, runs) for runs created in [since, until)."""
        day = cast(func.timezone("UTC", ShadowRun.created_at), Date)
        stmt = (
            select(
                day,
                ShadowRun.job,
                func.coalesce(ShadowRun.action_type, ""),
                func.coalesce(ShadowRun.recipient_class, ""),
                func.count(),
            )
            .where(ShadowRun.created_at >= since, ShadowRun.created_at < until)
            .group_by(day, ShadowRun.job, ShadowRun.action_type, ShadowRun.recipient_class)
        )
        return [
            (d, job, action, klass, int(n))
            for d, job, action, klass, n in (await self.db.execute(stmt)).all()
        ]

    async def samples(
        self, filters: SampleFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[ShadowRun], str | None]:
        stmt: Select[Any] = select(ShadowRun).where(ShadowRun.job == filters.job.value)
        if filters.action_type is not None:
            stmt = stmt.where(ShadowRun.action_type == filters.action_type)
        if filters.created_from is not None:
            stmt = stmt.where(ShadowRun.created_at >= filters.created_from)
        if filters.created_to is not None:
            stmt = stmt.where(ShadowRun.created_at < filters.created_to)
        if filters.pending:
            stmt = stmt.where(ShadowRun.status == ShadowRunStatus.PENDING.value)
        if filters.reviewed is not None:
            reviewed = select(ShadowMatch.shadow_run_id).where(ShadowMatch.reviewed_at.is_not(None))
            stmt = stmt.where(
                ShadowRun.id.in_(reviewed) if filters.reviewed else ShadowRun.id.not_in(reviewed)
            )
        if filters.verdict is not None or filters.critical_only:
            matched = select(ShadowMatch.shadow_run_id)
            if filters.verdict is not None:
                matched = matched.where(ShadowMatch.verdict == filters.verdict.value)
            if filters.critical_only:
                matched = matched.where(ShadowMatch.critical_error.is_(True))
            stmt = stmt.where(ShadowRun.id.in_(matched))
        return await self.page(
            stmt,
            sort=[ShadowRun.created_at, ShadowRun.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def purge(self, *, before: datetime, limit: int) -> int:
        """Retention across tenants (scheduler-owned SECURITY DEFINER; returns a count only)."""
        result = await self.db.execute(
            text("SELECT purge_shadow_runs(:before, :n)"), {"before": before, "n": limit}
        )
        return int(result.scalar_one())


# ================================================================ matches


@dataclass(frozen=True)
class MatchTotals:
    """Matches of runs created on one day, for one job, action type and recipient class."""

    day: date
    job: str
    action_type: str
    recipient_class: str
    verdicts: dict[str, int]
    critical_errors: int
    fields_scored: int
    fields_matched: int


@dataclass(frozen=True)
class RecentMatch:
    verdict: Verdict
    critical_error: bool
    run_created_at: datetime


class ShadowMatchRepository(BaseRepository[ShadowMatch]):
    model = ShadowMatch

    async def for_runs(self, run_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, ShadowMatch]:
        ids = list(run_ids)
        if not ids:
            return {}
        stmt = select(ShadowMatch).where(ShadowMatch.shadow_run_id.in_(ids))
        return {m.shadow_run_id: m for m in (await self.db.execute(stmt)).scalars()}

    async def for_run_for_update(self, run_id: uuid.UUID) -> ShadowMatch | None:
        stmt = select(ShadowMatch).where(ShadowMatch.shadow_run_id == run_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def totals_by_day(
        self, *, since: datetime, until: datetime
    ) -> builtins.list[MatchTotals]:
        day = cast(func.timezone("UTC", ShadowMatch.run_created_at), Date)
        stmt = (
            select(
                day,
                ShadowMatch.job,
                func.coalesce(ShadowMatch.action_type, ""),
                func.coalesce(ShadowMatch.recipient_class, ""),
                ShadowMatch.verdict,
                func.count(),
                func.count().filter(ShadowMatch.critical_error.is_(True)),
                func.coalesce(func.sum(ShadowMatch.fields_scored), 0),
                func.coalesce(func.sum(ShadowMatch.fields_matched), 0),
            )
            .where(ShadowMatch.run_created_at >= since, ShadowMatch.run_created_at < until)
            .group_by(
                day,
                ShadowMatch.job,
                ShadowMatch.action_type,
                ShadowMatch.recipient_class,
                ShadowMatch.verdict,
            )
        )
        out: dict[tuple[date, str, str, str], MatchTotals] = {}
        for d, job, action, klass, verdict, n, critical, scored, matched in (
            await self.db.execute(stmt)
        ).all():
            key = (d, job, action, klass)
            current = out.get(key)
            verdicts = dict(current.verdicts) if current else {}
            verdicts[verdict] = verdicts.get(verdict, 0) + int(n)
            out[key] = MatchTotals(
                day=d,
                job=job,
                action_type=action,
                recipient_class=klass,
                verdicts=verdicts,
                critical_errors=(current.critical_errors if current else 0) + int(critical),
                fields_scored=(current.fields_scored if current else 0) + int(scored),
                fields_matched=(current.fields_matched if current else 0) + int(matched),
            )
        return list(out.values())

    async def recent(
        self,
        *,
        jobs: Sequence[ShadowJob] | None,
        action_type: str | None,
        recipient_class: str | None,
        limit: int,
        verdicts: Iterable[Verdict] | None = None,
    ) -> builtins.list[RecentMatch]:
        """The latest `limit` compared runs (newest first) for an action and recipient class."""
        stmt = select(ShadowMatch.verdict, ShadowMatch.critical_error, ShadowMatch.run_created_at)
        if verdicts is not None:
            stmt = stmt.where(ShadowMatch.verdict.in_([v.value for v in verdicts]))
        if jobs is not None:
            stmt = stmt.where(ShadowMatch.job.in_([j.value for j in jobs]))
        if action_type is not None:
            stmt = stmt.where(ShadowMatch.action_type == action_type)
        if recipient_class is not None:
            stmt = stmt.where(ShadowMatch.recipient_class == recipient_class)
        stmt = stmt.order_by(ShadowMatch.run_created_at.desc(), ShadowMatch.id.desc()).limit(limit)
        return [RecentMatch(Verdict(v), bool(c), at) for v, c, at in (await self.db.execute(stmt))]


# ================================================================ daily metrics


@dataclass(frozen=True)
class MetricRow:
    day: date
    job: str
    action_type: str
    recipient_class: str
    metric: str
    value: Decimal
    n: int
    successes: int


class AIJobMetricRepository(BaseRepository[AIJobMetricDaily]):
    model = AIJobMetricDaily

    async def upsert(self, tenant_id: uuid.UUID, rows: Sequence[MetricRow]) -> int:
        if not rows:
            return 0
        stmt = insert(AIJobMetricDaily).values(
            [
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "day": r.day,
                    "job": r.job,
                    "action_type": r.action_type,
                    "recipient_class": r.recipient_class,
                    "metric": r.metric,
                    "value": r.value,
                    "n": r.n,
                    "successes": r.successes,
                }
                for r in rows
            ]
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_ai_job_metrics_daily_key",
            set_={
                "value": stmt.excluded.value,
                "n": stmt.excluded.n,
                "successes": stmt.excluded.successes,
                "updated_at": func.now(),
            },
        )
        await self.db.execute(stmt)
        return len(rows)

    async def between(
        self, *, day_from: date, day_to: date, jobs: Sequence[ShadowJob] | None = None
    ) -> builtins.list[MetricRow]:
        stmt = select(AIJobMetricDaily).where(
            AIJobMetricDaily.day >= day_from, AIJobMetricDaily.day <= day_to
        )
        if jobs is not None:
            stmt = stmt.where(AIJobMetricDaily.job.in_([j.value for j in jobs]))
        return [
            MetricRow(
                day=m.day,
                job=m.job,
                action_type=m.action_type,
                recipient_class=m.recipient_class,
                metric=m.metric,
                value=m.value,
                n=m.n,
                successes=m.successes,
            )
            for m in (await self.db.execute(stmt)).scalars()
        ]


# ================================================================ what the person did


@dataclass(frozen=True)
class PersonField:
    key: str
    row: int | None
    value: str | None
    normalized: Any
    at: datetime | None


@dataclass(frozen=True)
class ThreadLink:
    link_status: str
    target_id: uuid.UUID | None
    linked_by: uuid.UUID | None
    linked_at: datetime | None


@dataclass(frozen=True)
class PersonMessage:
    at: datetime
    subject_type: str | None
    subject_id: uuid.UUID | None
    action_type: str


@dataclass(frozen=True)
class PersonPayment:
    id: uuid.UUID
    at: datetime
    amount: Decimal
    currency: str
    value_date: date
    payer_party_id: uuid.UUID | None
    bank_reference: str | None
    invoice_ids: frozenset[uuid.UUID]


@dataclass(frozen=True)
class QuoteLineView:
    code: str
    side: str
    basis: str
    unit_amount: Decimal
    currency: str


@dataclass(frozen=True)
class QuoteView:
    status: str
    source: str
    updated_at: datetime
    updated_by: uuid.UUID | None
    lines: tuple[QuoteLineView, ...]


class ShadowObservationRepository:
    """Read-only lookups into other modules' tables (the comparators' "what did the person do").
    Each takes trusted ids from a shadow run's context."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def person_fields(self, document_id: uuid.UUID) -> builtins.list[PersonField]:
        stmt = select(DocumentField).where(
            DocumentField.document_id == document_id,
            DocumentField.reviewed_by.is_not(None),
            DocumentField.status.in_([s.value for s in HUMAN_FIELD_STATUSES]),
        )
        return [
            PersonField(f.field_key, f.row_index, f.value_text, f.normalized, f.reviewed_at)
            for f in (await self.db.execute(stmt)).scalars()
        ]

    async def thread_link(self, thread_id: uuid.UUID) -> ThreadLink | None:
        thread = await self.db.get(MessageThread, thread_id)
        if thread is None:
            return None
        return ThreadLink(
            link_status=thread.link_status,
            target_id=thread.shipment_id or thread.order_id,
            linked_by=thread.linked_by,
            linked_at=thread.linked_at,
        )

    async def person_messages(
        self, party_id: uuid.UUID, *, since: datetime, until: datetime
    ) -> builtins.list[PersonMessage]:
        """Messages a person sent this party themselves (composer, inbox reply: ADR 0096)."""
        stmt = (
            select(Approval)
            .where(
                Approval.automation == MANUAL_AUTOMATION,
                Approval.recipient_party_id == party_id,
                Approval.status.in_([s.value for s in APPROVED_STATUSES]),
                Approval.created_at >= since,
                Approval.created_at <= until,
            )
            .order_by(Approval.created_at)
        )
        return [
            PersonMessage(a.created_at, a.subject_type, a.subject_id, a.action_type)
            for a in (await self.db.execute(stmt)).scalars()
        ]

    async def thread_replies(
        self, thread_id: uuid.UUID, *, since: datetime, until: datetime
    ) -> builtins.list[datetime]:
        stmt = (
            select(Approval.created_at)
            .where(
                Approval.automation == MANUAL_AUTOMATION,
                Approval.subject_type == "message_thread",
                Approval.subject_id == thread_id,
                Approval.created_at >= since,
                Approval.created_at <= until,
            )
            .order_by(Approval.created_at)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def requirements_created(
        self,
        *,
        message_id: uuid.UUID,
        party_id: uuid.UUID | None,
        since: datetime,
        until: datetime,
    ) -> builtins.list[datetime]:
        which = Requirement.source_message_id == message_id
        if party_id is not None:
            which = or_(which, Requirement.customer_id == party_id)
        stmt = select(Requirement.created_at).where(
            which, Requirement.created_at >= since, Requirement.created_at <= until
        )
        return sorted((await self.db.execute(stmt)).scalars())

    async def sales_orders_created(
        self, party_id: uuid.UUID, *, since: datetime, until: datetime
    ) -> builtins.list[datetime]:
        stmt = select(SalesOrder.created_at).where(
            SalesOrder.customer_id == party_id,
            SalesOrder.created_at >= since,
            SalesOrder.created_at <= until,
        )
        return sorted((await self.db.execute(stmt)).scalars())

    async def documents_from_message(
        self, message_id: uuid.UUID
    ) -> builtins.list[tuple[str, datetime]]:
        """Documents filed from this message (uploaded with it, or saved from an attachment)."""
        saved = select(MessageAttachment.document_id).where(
            MessageAttachment.message_id == message_id,
            MessageAttachment.document_id.is_not(None),
        )
        stmt = select(Document.document_type_code, Document.created_at).where(
            or_(Document.received_via_message_id == message_id, Document.id.in_(saved))
        )
        return [(code, at) for code, at in (await self.db.execute(stmt)).all()]

    async def payments_received(
        self, *, payer_party_id: uuid.UUID | None, since: datetime, until: datetime
    ) -> builtins.list[PersonPayment]:
        stmt = select(PaymentReceived).where(
            PaymentReceived.created_at >= since, PaymentReceived.created_at <= until
        )
        if payer_party_id is not None:
            stmt = stmt.where(PaymentReceived.payer_party_id == payer_party_id)
        payments = list(
            (await self.db.execute(stmt.order_by(PaymentReceived.created_at))).scalars()
        )
        if not payments:
            return []
        alloc = select(PaymentAllocation.payment_id, PaymentAllocation.invoice_id).where(
            PaymentAllocation.payment_id.in_([p.id for p in payments]),
            PaymentAllocation.reversed_at.is_(None),
        )
        by_payment: dict[uuid.UUID, set[uuid.UUID]] = {}
        for payment_id, invoice_id in (await self.db.execute(alloc)).all():
            by_payment.setdefault(payment_id, set()).add(invoice_id)
        return [
            PersonPayment(
                id=p.id,
                at=p.created_at,
                amount=p.amount,
                currency=p.currency,
                value_date=p.value_date,
                payer_party_id=p.payer_party_id,
                bank_reference=p.bank_reference,
                invoice_ids=frozenset(by_payment.get(p.id, ())),
            )
            for p in payments
        ]

    async def document_arrived(
        self, shipment_id: uuid.UUID, type_code: str, *, since: datetime
    ) -> datetime | None:
        stmt = select(func.min(Document.created_at)).where(
            Document.shipment_id == shipment_id,
            Document.document_type_code == type_code,
            Document.created_at >= since,
        )
        return (await self.db.execute(stmt)).scalar_one()

    async def milestone_done(self, shipment_id: uuid.UUID, code: str) -> datetime | None:
        stmt = select(Milestone.actual_at).where(
            and_(Milestone.shipment_id == shipment_id, Milestone.code == code)
        )
        return (await self.db.execute(stmt)).scalars().first()

    async def commitment_kept(self, commitment_id: uuid.UUID) -> datetime | None:
        row = await self.db.get(Commitment, commitment_id)
        if row is None or row.status != CommitmentStatus.FULFILLED.value:
            return None
        return row.resolved_at

    async def requested_quotes(
        self, provider_party_id: uuid.UUID, *, before: datetime, limit: int
    ) -> builtins.list[uuid.UUID]:
        """Quotes still waiting for this forwarder's reply (shadow freight reading's trigger)."""
        stmt = (
            select(FreightQuote.id)
            .where(
                FreightQuote.provider_party_id == provider_party_id,
                FreightQuote.status == FreightQuoteStatus.REQUESTED.value,
                FreightQuote.created_at <= before,
            )
            .order_by(FreightQuote.created_at.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def freight_quote(self, quote_id: uuid.UUID) -> QuoteView | None:
        quote = await self.db.get(FreightQuote, quote_id)
        if quote is None:
            return None
        lines = select(FreightQuoteLine).where(FreightQuoteLine.quote_id == quote_id)
        return QuoteView(
            status=quote.status,
            source=quote.source,
            updated_at=quote.updated_at,
            updated_by=quote.updated_by,
            lines=tuple(
                QuoteLineView(
                    line.charge_code, line.side, line.basis, line.unit_amount, line.currency
                )
                for line in (
                    await self.db.execute(lines.order_by(FreightQuoteLine.line_no))
                ).scalars()
            ),
        )


@dataclass(frozen=True)
class ShadowRepositories:
    runs: ShadowRunRepository
    matches: ShadowMatchRepository
    metrics: AIJobMetricRepository
    observe: ShadowObservationRepository

    @classmethod
    def for_session(cls, db: AsyncSession) -> ShadowRepositories:
        return cls(
            runs=ShadowRunRepository(db),
            matches=ShadowMatchRepository(db),
            metrics=AIJobMetricRepository(db),
            observe=ShadowObservationRepository(db),
        )
