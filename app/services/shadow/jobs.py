"""Jobs a person starts when the feature is on, started by events in shadow mode (ADR 0212).

With the feature on, a person asks for a payment suggestion from a bank advice
(`POST /inbox/messages/{id}/suggest-payment`) or for a forwarder's reply to be read into a quote
(`POST /freight-quotes/{id}/parse-reply`). In shadow those endpoints answer 409 (staff see nothing),
so the same jobs run on the events that would have led a person there:

- Payment matching: a message the Smart inbox classified as a payment advice (intake starts it).
- Freight quote reading: a reply from a forwarder with a quote still `requested` (ingest starts it).

Both run their real code; the suggestion is read-only already, and the quote reading runs inside a
dry run. What they produced becomes a shadow run.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from app.ai.readers.freight_quote import FreightQuoteReader
from app.ai.readers.payment_advice import PaymentAdviceReader
from app.clients.storage.base import ObjectStorage
from app.core.ai_features import AIFeature, AIMode
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.shadow import ShadowJob, shadow_scope
from app.core.tenancy import TenantContext
from app.db.dry_run import dry_run
from app.db.session import DbSession, SessionMaker, tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.message import (
    MessageAttachmentRepository,
    MessageRepository,
    MessageThreadRepository,
)
from app.repositories.party import PartyRepository
from app.repositories.payments import InvoiceRepository
from app.repositories.shadow import ShadowObservationRepository, ShadowRunRepository
from app.repositories.tracking_unit import TrackingUnit
from app.schemas.freight import FreightQuoteRead
from app.schemas.shadow import (
    FreightShadowOutput,
    PaymentShadowOutput,
    ShadowCharge,
    ShadowInvoice,
    ShadowRunCreate,
    ShadowRunRef,
)
from app.services.ai_feature_service import AIFeatureGate
from app.services.freight_quote_service import FreightQuoteService
from app.services.inbox_service import InboxService
from app.services.payment_advice_service import PaymentAdviceService
from app.services.shadow.dry_runs import shadow_approvals
from app.services.shadow.sink import DbShadowSink

log = get_logger("shadow.jobs")

# A reply is read against at most this many open requests to the same forwarder.
MAX_QUOTES_PER_REPLY = 3


def _inbox(ctx: TenantContext, db: DbSession, storage: ObjectStorage) -> InboxService:
    return InboxService(
        ctx,
        MessageThreadRepository(db),
        MessageRepository(db),
        MessageAttachmentRepository(db),
        AuditRepository(db),
        EventRepository(db),
        storage,
    )


class _InboxText:
    def __init__(self, inbox: InboxService) -> None:
        self._inbox = inbox

    async def message_text(self, message_id: uuid.UUID) -> str:
        return (await self._inbox.message_body(message_id)).text


class ShadowJobs:
    def __init__(
        self,
        sessions: SessionMaker,
        *,
        storage: ObjectStorage,
        payment_reader: PaymentAdviceReader,
        freight_reader: FreightQuoteReader,
        features: AIFeatureGate | None = None,
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._payment_reader = payment_reader
        self._freight_reader = freight_reader
        self._features = features or AIFeatureGate.on(sessions)

    async def _in_shadow(self, ctx: TenantContext, feature: AIFeature) -> bool:
        return await self._features.mode(ctx, feature) is AIMode.SHADOW

    # ================================================================ payment matching

    async def payment_advice(
        self, ctx: TenantContext, message_id: uuid.UUID
    ) -> ShadowRunRef | None:
        """The payment Collections would have suggested from this bank advice."""
        if not await self._in_shadow(ctx, AIFeature.COLLECTIONS):
            return None
        key = f"{ShadowJob.PAYMENT_MATCHING.value}:{message_id}"
        async with tenant_session(ctx, self._sessions) as s:
            runs = ShadowRunRepository(s)
            if await runs.by_dedupe_key(key) is not None:
                return None
            service = PaymentAdviceService(
                ctx,
                _inbox(ctx, s, self._storage),
                MessageThreadRepository(s),
                MessageRepository(s),
                PartyRepository(s),
                InvoiceRepository(s),
                self._payment_reader,
            )
            try:
                with shadow_scope(ShadowJob.PAYMENT_MATCHING):
                    suggestion = await service.suggest(message_id)
            except AppError as exc:  # held, unreadable, gone: nothing to measure
                log.info("shadow_payment_advice_skipped", reason=type(exc).__name__)
                return None
            payment = suggestion.payment
            output = PaymentShadowOutput(
                is_payment_advice=suggestion.is_payment_advice,
                amount=payment.amount if payment else None,
                currency=payment.currency if payment else None,
                value_date=payment.value_date if payment else None,
                payer_party_id=suggestion.payer_party_id,
                bank_charges=payment.bank_charges if payment else None,
                invoices=[
                    ShadowInvoice(invoice_id=c.invoice_id, matched_by=c.matched_by)
                    for c in suggestion.invoice_candidates
                ],
                warnings=[w.code for w in suggestion.warnings],
            )
            return await DbShadowSink(ctx, runs).record(
                ShadowRunCreate(
                    job=ShadowJob.PAYMENT_MATCHING,
                    subject_type="message",
                    subject_id=message_id,
                    output=output.model_dump(mode="json"),
                    context={
                        "message_id": str(message_id),
                        "thread_id": str(suggestion.thread_id),
                        "payer_party_id": str(suggestion.payer_party_id)
                        if suggestion.payer_party_id
                        else None,
                    },
                    ai_run_ids=[suggestion.ai_run_id] if suggestion.ai_run_id else [],
                    model=suggestion.model,
                    prompt_version=suggestion.prompt_version,
                    confidence=suggestion.confidence,
                    dedupe_key=key,
                )
            )

    # ================================================================ freight quote reading

    async def quotes_awaiting(
        self, ctx: TenantContext, message_id: uuid.UUID
    ) -> builtins.list[uuid.UUID]:
        """Requested quotes this inbound message may answer (same forwarder, from master data),
        when Freight quotes runs in shadow."""
        if not await self._in_shadow(ctx, AIFeature.FREIGHT_QUOTES):
            return []
        async with tenant_session(ctx, self._sessions) as s:
            message = await MessageRepository(s).get_by_id(message_id)
            if message is None:
                return []
            thread = await MessageThreadRepository(s).get(message.thread_id)
            if thread is None or thread.party_id is None or thread.held:
                return []
            return await ShadowObservationRepository(s).requested_quotes(
                thread.party_id, before=message.created_at, limit=MAX_QUOTES_PER_REPLY
            )

    async def freight_quote(
        self, ctx: TenantContext, quote_id: uuid.UUID, message_id: uuid.UUID
    ) -> ShadowRunRef | None:
        """The quote Freight quotes would have read from this reply (dry run)."""
        if not await self._in_shadow(ctx, AIFeature.FREIGHT_QUOTES):
            return None
        key = f"{ShadowJob.FREIGHT_QUOTE_READING.value}:{quote_id}:{message_id}"
        async with tenant_session(ctx, self._sessions) as s:
            runs = ShadowRunRepository(s)
            if await runs.by_dedupe_key(key) is not None:
                return None
            read = await self._read_quote(ctx, s, quote_id, message_id)
            if read is None:
                return None
            quote, issue = read.quote, read.issue
            output = FreightShadowOutput(
                charges=[
                    ShadowCharge(
                        code=line.charge_code,
                        side=line.side,
                        basis=line.basis,
                        unit_amount=line.unit_amount,
                        currency=line.currency,
                    )
                    for line in (quote.lines if quote else [])
                ],
                carrier_name=quote.carrier_name if quote else None,
                transit_days=quote.transit_days if quote else None,
                valid_until=quote.valid_until if quote else None,
                container_count=quote.container_count if quote else None,
                issues=[issue] if issue else list(quote.pricing_issues if quote else []),
            )
            return await DbShadowSink(ctx, runs).record(
                ShadowRunCreate(
                    job=ShadowJob.FREIGHT_QUOTE_READING,
                    subject_type="freight_quote",
                    subject_id=quote_id,
                    output=output.model_dump(mode="json"),
                    context={"quote_id": str(quote_id), "message_id": str(message_id)},
                    ai_run_ids=[read.ai_run_id] if read.ai_run_id else [],
                    model=read.model,
                    prompt_version=read.prompt_version,
                    confidence=quote.confidence if quote else None,
                    dedupe_key=key,
                )
            )

    async def _read_quote(
        self, ctx: TenantContext, db: DbSession, quote_id: uuid.UUID, message_id: uuid.UUID
    ) -> _QuoteReading | None:
        approvals, _sink = shadow_approvals(ctx, db, ShadowJob.FREIGHT_QUOTE_READING)
        unit = TrackingUnit.on(db)
        service = FreightQuoteService(
            ctx,
            unit,
            approvals=approvals,
            reader=self._freight_reader,
            messages=_InboxText(_inbox(ctx, db, self._storage)),
        )
        reading: _QuoteReading | None = None
        with shadow_scope(ShadowJob.FREIGHT_QUOTE_READING):
            async with dry_run(db):
                try:
                    quote = await service.parse_reply(quote_id, message_id)
                except AppError as exc:
                    code = (exc.details or {}).get("code")
                    log.info("shadow_freight_quote_unread", reason=type(exc).__name__)
                    if code in {"not_a_quote", "parse_failed"}:
                        reading = _QuoteReading(None, str(code), None, None, None)
                else:
                    row = await unit.freight.quotes.get_one(quote_id)
                    reading = _QuoteReading(
                        quote,
                        None,
                        row.ai_run_id if row else None,
                        row.model if row else None,
                        row.prompt_version if row else None,
                    )
        return reading


@dataclass(frozen=True)
class _QuoteReading:
    """What the reader produced, copied out of the dry run before it is rolled back."""

    quote: FreightQuoteRead | None
    issue: str | None
    ai_run_id: uuid.UUID | None
    model: str | None
    prompt_version: str | None


ShadowJobsFactory = Callable[[], ShadowJobs]
