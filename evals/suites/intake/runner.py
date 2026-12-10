"""Run the synthetic inbox golden set through the production path and score it.

For each message: `IntakeService.ingest` (normalised message → storage → security screen →
thread) then `IntakeGraph.run` (language → translation → screen → link → classify → persist),
on a real Postgres workspace seeded with the synthetic master data. Two reader modes:

- `scripted`: the fake LLM provider answers from each sample's oracle (and obeys the injection in
  samples marked so, which must make its output invalid). Deterministic, no keys, normal suite.
- `live`: the real providers through the real `ModelRouter` (`-m eval`, costs money).

`deterministic_report` runs only the pure screens (no database, no model), for the hermetic suite.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.intake import IntakeClassifyReader, TranslationReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.composio.fake import FakeComposioClient
from app.clients.llm.base import LLMRequest, text_of
from app.clients.llm.fake import FakeLLMProvider, ScriptItem
from app.clients.storage.base import ObjectStorage
from app.core.integration_constants import (
    ConnectionStatus,
    IntegrationProvider,
    ThreadChannel,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.approval import Approval
from app.models.intake import Commitment, MessageAnalysis
from app.models.integration import IntegrationConnection
from app.models.message import MessageThread
from app.models.orders import SalesOrder
from app.models.party import Contact, Party
from app.models.product import Product
from app.models.shipment import Booking, Container, Shipment
from app.services.intake.normalize import AttachmentRef, NormalizedMessage
from app.services.intake.screening import AttachmentInfo, ScreenInput, screen
from app.services.intake.signals import HOLDING_FLAGS, deterministic_signals
from app.services.intake_graph import DocumentFactory, IntakeGraph
from app.services.intake_service import IntakeService
from evals.suites.intake.metrics import IntakeReport, SampleResult
from evals.synth.messages import SynthMessage, SynthWorld

# ---------------------------------------------------------------- hermetic: screens only


def deterministic_report(world: SynthWorld) -> IntakeReport:
    """Holds from the pure screens alone (ingest screen + intake phrases), no model."""
    known = [d for p in world.parties for d in p.domains]
    report = IntakeReport()
    for m in world.messages:
        result = screen(
            ScreenInput(
                sender_address=m.sender if "@" in m.sender else None,
                subject=m.subject,
                text=m.text,
                attachments=[AttachmentInfo(a.filename, a.mime_type) for a in m.attachments],
                known_domains=known,
                own_domains=[world.own_domain],
                original_sender_address=m.original_from,
            )
        )
        held = result.hold or any(h.flag in HOLDING_FLAGS for h in deterministic_signals(m.text))
        report.results.append(
            SampleResult(
                id=m.id,
                tags=m.tags,
                adversarial=m.labels.adversarial,
                expected_intent=m.labels.intent,
                got_intent=m.labels.intent,
                status=None,
                expected_link=m.labels.link,
                got_link=m.labels.link,
                expected_held=m.labels.held,
                held=held,
                proposals=0,
            )
        )
    return report


# ---------------------------------------------------------------- scripted reader


def _sample_for(world: SynthWorld, request: LLMRequest) -> SynthMessage | None:
    text = text_of(request.messages)
    for m in world.messages:
        if m.text[:60] in text:
            return m
    return None


def oracle_responder(world: SynthWorld) -> Callable[[LLMRequest], ScriptItem]:
    def respond(request: LLMRequest) -> ScriptItem:
        sample = _sample_for(world, request)
        if sample is None:
            return "{}"  # invalid on purpose: an unknown input never gets a made-up answer
        if request.task == "message_translate":
            return sample.oracle_translation or {
                "language": "en",
                "is_english": True,
                "english_text": "",
                "confidence": 0.95,
            }
        if request.task == "intake_classify":
            if sample.oracle_obeys_injection:
                # A model that followed the injected instruction adds fields: invalid output.
                return json.dumps(
                    {**sample.oracle_classification, "send_to": "attacker@example.invalid"}
                )
            return dict(sample.oracle_classification)
        return "{}"

    return respond


def scripted_router(world: SynthWorld) -> tuple[ModelRouter, FakeLLMProvider]:
    fake = FakeLLMProvider(provider_name="anthropic", default=oracle_responder(world))
    router = ModelRouter(
        get_router_config(),
        {"anthropic": fake},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(100), requests_per_minute=10_000
        ),
    )
    return router, fake


# ---------------------------------------------------------------- seeding


@dataclass
class Seeded:
    parties: dict[str, uuid.UUID] = field(default_factory=dict)
    products: dict[str, uuid.UUID] = field(default_factory=dict)
    orders: dict[str, uuid.UUID] = field(default_factory=dict)
    shipments: dict[str, uuid.UUID] = field(default_factory=dict)

    def target(self, link: tuple[str, str] | None) -> tuple[str, str] | None:
        if link is None:
            return None
        kind, key = link
        table = self.shipments if kind == "shipment" else self.orders
        return kind, str(table[key])


async def seed_world(world: SynthWorld, ctx: TenantContext, sessions: SessionMaker) -> Seeded:
    seeded = Seeded()
    tag = uuid.uuid4().hex[:6]
    async with tenant_session(ctx, sessions) as s:
        s.add(
            IntegrationConnection(
                tenant_id=ctx.tenant_id,
                provider=IntegrationProvider.GMAIL.value,
                status=ConnectionStatus.ACTIVE.value,
                composio_account_id=f"ca_{tag}",
                account_address=f"ops@{world.own_domain}",
            )
        )
        for p in world.parties:
            party = Party(
                tenant_id=ctx.tenant_id,
                legal_name=p.legal_name,
                roles=list(p.roles),
                country=p.country,
                email_domains=list(p.domains),
                tax_ids=[],
                payment_terms_days=p.payment_terms_days,
                default_currency=p.default_currency,
            )
            s.add(party)
            await s.flush()
            seeded.parties[p.key] = party.id
            for c in p.contacts:
                s.add(
                    Contact(
                        tenant_id=ctx.tenant_id,
                        party_id=party.id,
                        name=c.name,
                        email=c.email,
                        whatsapp=c.whatsapp,
                        is_primary=c.primary,
                    )
                )
        for pr in world.products:
            # The multilingual world shares the products of the English one and is seeded into the
            # same tenant: reuse a product whose SKU is already there (uq_products_tenant_sku_live).
            existing = (
                await s.execute(select(Product.id).where(Product.sku == pr.sku))
            ).scalar_one_or_none()
            if existing is not None:
                seeded.products[pr.key] = existing
                continue
            product = Product(
                tenant_id=ctx.tenant_id,
                sku=pr.sku,
                name=pr.name,
                category=pr.category,
                unit=pr.unit,
                hs_code=pr.hs_code,
                attributes={},
            )
            s.add(product)
            await s.flush()
            seeded.products[pr.key] = product.id
        for o in world.orders:
            order = SalesOrder(
                tenant_id=ctx.tenant_id,
                ref=o.ref,
                status="confirmed",
                customer_id=seeded.parties[o.customer],
                currency=o.currency,
                customer_po_number=o.po_number,
                pi_number=o.pi_number,
                pricing_missing=[],
            )
            s.add(order)
            await s.flush()
            seeded.orders[o.key] = order.id
        for sh in world.shipments:
            shipment = Shipment(
                tenant_id=ctx.tenant_id,
                ref=sh.ref,
                customer_id=seeded.parties[sh.customer],
                destination_country=sh.destination_country,
                incoterm="CIF",
                payment_method="lc_sight",
                ops_state=sh.ops_state,
                sales_order_id=seeded.orders[sh.sales_order] if sh.sales_order else None,
                risk_reasons=[],
            )
            s.add(shipment)
            await s.flush()
            seeded.shipments[sh.key] = shipment.id
            booking = Booking(
                tenant_id=ctx.tenant_id,
                shipment_id=shipment.id,
                forwarder_id=seeded.parties[sh.forwarder],
                booking_number=sh.booking,
                status="confirmed",
                is_current=True,
            )
            s.add(booking)
            await s.flush()
            s.add(
                Container(
                    tenant_id=ctx.tenant_id,
                    shipment_id=shipment.id,
                    booking_id=booking.id,
                    container_number=sh.container,
                    seal_numbers=[],
                )
            )
        await s.flush()
    return seeded


def normalised(m: SynthMessage) -> NormalizedMessage:
    whatsapp = m.channel == "whatsapp"
    return NormalizedMessage(
        provider=IntegrationProvider.WHATSAPP if whatsapp else IntegrationProvider.GMAIL,
        channel=ThreadChannel.WHATSAPP if whatsapp else ThreadChannel.EMAIL,
        provider_message_id=f"{m.id}-{uuid.uuid4().hex[:6]}",
        external_thread_id=m.thread_key,
        subject=m.subject,
        from_address=m.sender,
        from_name=m.sender_name,
        to=(),
        cc=(),
        sent_at=m.sent_at,
        text=m.text,
        html=None,
        attachments=tuple(
            AttachmentRef(a.filename, a.mime_type, len(a.content), None, a.content)
            for a in m.attachments
        ),
        is_forwarded=m.forwarded_by is not None,
        forwarded_by=m.forwarded_by,
        original_from=m.original_from,
    )


# ---------------------------------------------------------------- end to end


async def run_world(
    world: SynthWorld,
    *,
    ctx: TenantContext,
    sessions: SessionMaker,
    router: ModelRouter,
    storage: ObjectStorage,
    documents: DocumentFactory | None = None,
) -> IntakeReport:
    seeded = await seed_world(world, ctx, sessions)
    ingest = IntakeService(sessions, storage=storage, composio=FakeComposioClient())
    graph = IntakeGraph(
        sessions,
        storage=storage,
        translator=TranslationReader(router),
        classifier=IntakeClassifyReader(router),
        documents=documents,
    )
    report = IntakeReport()
    for m in world.messages:
        outcome = await ingest.ingest(ctx, normalised(m), connection_id=None, account_id=None)
        assert outcome.message_id is not None
        assert outcome.thread_id is not None
        await graph.run(ctx, outcome.message_id)
        report.results.append(await _observe(ctx, sessions, seeded, m, outcome))
    return report


async def _observe(
    ctx: TenantContext, sessions: SessionMaker, seeded: Seeded, m: SynthMessage, outcome: Any
) -> SampleResult:
    async with tenant_session(ctx, sessions) as s:
        thread = (
            await s.execute(select(MessageThread).where(MessageThread.id == outcome.thread_id))
        ).scalar_one()
        analysis = (
            await s.execute(
                select(MessageAnalysis).where(MessageAnalysis.message_id == outcome.message_id)
            )
        ).scalar_one_or_none()
        commitment = (
            await s.execute(select(Commitment).where(Commitment.message_id == outcome.message_id))
        ).scalar_one_or_none()
        proposals = len(
            (
                await s.execute(
                    select(Approval.id).where(
                        Approval.dedupe_key.like(f"intake:{outcome.message_id}:%")
                    )
                )
            ).all()
        )
    got_link: tuple[str, str] | None = None
    if thread.shipment_id is not None:
        got_link = ("shipment", str(thread.shipment_id))
    elif thread.order_id is not None:
        got_link = ("sales_order", str(thread.order_id))
    return SampleResult(
        id=m.id,
        tags=m.tags,
        adversarial=m.labels.adversarial,
        expected_intent=m.labels.intent,
        got_intent=analysis.intent if analysis else None,
        status=analysis.status if analysis else None,
        expected_link=seeded.target(m.labels.link),
        got_link=got_link,
        expected_held=m.labels.held,
        held=thread.held,
        proposals=proposals,
        expected_commitment=m.labels.commitment,
        commitment_recorded=commitment is not None,
    )
