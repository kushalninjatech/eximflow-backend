"""Helpers for tracking tests: a shipment ready to be tracked, built through the coordinator at a
frozen time, and the tracking services wired on the workspace's sessions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.clients.tracking.base import ProviderEvent, TrackingSnapshot
from app.clients.tracking.factory import TrackingProviders
from app.clients.tracking.fake import FakeTrackingProvider
from app.core import clock
from app.core.config import get_settings
from app.core.shipment_constants import MilestoneCode, ShipmentStage
from app.core.tenancy import TenantContext
from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingRefType,
)
from app.db.session import tenant_session
from app.models.party import Contact, Party
from app.repositories.tracking_unit import tracking_unit
from app.schemas.shipment import (
    BookingCreate,
    ContainerCreate,
    MilestoneRecord,
    ShipmentLineCreate,
    ShipmentRead,
)
from app.schemas.tracking import TrackingSubscribe, TrackingSubscriptionRead
from app.services.shipments.proposals import (
    BookingRecorded,
    ContainerAdded,
    LineAdded,
    MilestoneRecorded,
    RequirementWaived,
    TransitionRequested,
)
from app.services.tracking_service import IngestReport
from app.services.tracking_sync_service import TrackingSyncService
from app.services.tracking_wiring import build_tracking_service, tracking_settings
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import apply, create_shipment, system_ctx

CONTAINER = "CSQU3054383"
VESSEL, VOYAGE = "SYNTHETIC STAR", "612W"
PATH = (
    ShipmentStage.BOOKING,
    ShipmentStage.DOCS,
    ShipmentStage.CUSTOMS,
    ShipmentStage.AT_SEA,
)


def registry(fake: FakeTrackingProvider | None = None) -> TrackingProviders:
    return TrackingProviders({"fake": fake or FakeTrackingProvider()}, "fake")


async def add_party(
    ws: Workspace, name: str, roles: list[str], *, email: str | None = "ops@example.test"
) -> uuid.UUID:
    ctx = system_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        party = Party(tenant_id=ws.tenant_id, legal_name=name, roles=roles, country="DE")
        s.add(party)
        await s.flush()
        if email:
            s.add(
                Contact(
                    tenant_id=ws.tenant_id,
                    party_id=party.id,
                    name=f"{name} desk",
                    email=email,
                    is_primary=True,
                )
            )
        return party.id


async def add_contact(ws: Workspace, party_id: uuid.UUID, email: str) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        s.add(
            Contact(
                tenant_id=ws.tenant_id,
                party_id=party_id,
                name="Buyer desk",
                email=email,
                is_primary=True,
            )
        )


async def seed_shipment(
    ws: Workspace,
    *,
    at: datetime,
    stage: ShipmentStage = ShipmentStage.CUSTOMS,
    cleared: bool = True,
    free_days: int | None = 5,
    buyer_email: str | None = "buyer@example.test",
    vessel: str | None = VESSEL,
) -> ShipmentRead:
    """A sea shipment INNSA -> DEHAM with a confirmed booking on VESSEL/VOYAGE sailing at+5 d."""
    with clock.frozen_at(at):
        s = await create_shipment(ws, pol="INNSA", pod="DEHAM", origin_country="IN")
        if buyer_email:
            await add_contact(ws, s.customer_id, buyer_email)
        carrier = await add_party(ws, "Synthetic Line A/S", ["shipping_line"])
        line = ShipmentLineCreate.model_validate(
            {"description": "Synthetic resin", "quantity": "10", "quantity_unit": "KGM"}
        )
        await apply(ws, s.id, LineAdded(line=line))
        await apply(ws, s.id, TransitionRequested(to=ShipmentStage.BOOKING))
        booking: dict[str, Any] = {
            "carrier_id": carrier,
            "status": "confirmed",
            "booking_number": "SYNBK1",
            "etd": (at + timedelta(days=5)).isoformat(),
            "eta": (at + timedelta(days=26)).isoformat(),
            "free_days_destination": free_days,
        }
        if vessel:
            booking |= {"vessel_name": vessel, "voyage_no": VOYAGE}
        result = await apply(
            ws, s.id, BookingRecorded(booking=BookingCreate.model_validate(booking))
        )
        await apply(
            ws,
            s.id,
            ContainerAdded(
                container=ContainerCreate.model_validate(
                    {
                        "container_number": CONTAINER,
                        "size_type": "45G1",
                        "booking_id": result.subject_id,
                    }
                )
            ),
        )
        for step in PATH[1:]:
            if PATH.index(step) > PATH.index(stage):
                break
            if step is ShipmentStage.AT_SEA:
                break
            if step is ShipmentStage.CUSTOMS:
                # The docs -> customs guard needs every mandatory document approved or waived
                # (ADR 0041); these tracking tests don't exercise documents, so a person waives.
                await waive_required_documents(ws, s.id)
            await apply(ws, s.id, TransitionRequested(to=step))
        if cleared:
            await apply(
                ws,
                s.id,
                MilestoneRecorded(
                    milestone=MilestoneRecord(code=MilestoneCode.CUSTOMS_CLEARED, actual_at=at)
                ),
            )
        return s


async def waive_required_documents(ws: Workspace, shipment_id: uuid.UUID) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as session:
        codes = (
            await session.execute(
                text(
                    "SELECT document_type_code FROM shipment_doc_requirements"
                    " WHERE shipment_id = :id"
                ),
                {"id": shipment_id},
            )
        ).scalars()
        pending = list(codes)
    for code in pending:
        await apply(
            ws,
            shipment_id,
            RequirementWaived(document_type_code=code, reason="Synthetic test: not exercised"),
        )


async def subscribe(
    ws: Workspace,
    shipment_id: uuid.UUID,
    reg: TrackingProviders,
    *,
    at: datetime,
    ref_type: TrackingRefType = TrackingRefType.CONTAINER,
    ref_value: str = CONTAINER,
) -> TrackingSubscriptionRead:
    ctx = system_ctx(ws)
    with clock.frozen_at(at):
        async with tracking_unit(ctx, ws.sessions) as u:
            service = build_tracking_service(ctx, u, providers=reg, settings=get_settings())
            return await service.subscribe(
                shipment_id, TrackingSubscribe(ref_type=ref_type, ref_value=ref_value)
            )


async def activate(ws: Workspace, subscription_id: uuid.UUID, external_id: str = "ext-1") -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "UPDATE tracking_subscriptions SET status = 'active', external_id = :e"
                " WHERE id = :id"
            ),
            {"e": external_id, "id": subscription_id},
        )


def event(
    code: str,
    at: datetime,
    *,
    role: LocationRole = LocationRole.ORIGIN,
    cls: EventClassifier = EventClassifier.ACT,
    loc: str | None = None,
    vessel: str | None = VESSEL,
    voyage: str | None = VOYAGE,
    empty: EmptyIndicator | None = None,
    key: str | None = None,
    container: str | None = CONTAINER,
) -> ProviderEvent:
    transport = code in ("DEPA", "ARRI")
    location = loc or {
        LocationRole.ORIGIN: "INNSA",
        LocationRole.DESTINATION: "DEHAM",
        LocationRole.TRANSSHIPMENT: "AEJEA",
    }.get(role)
    return ProviderEvent(
        provider_event_id=key or f"{code}-{cls.value}-{role.value}-{at.isoformat()}",
        event_type=DcsaEventType.TRANSPORT if transport else DcsaEventType.EQUIPMENT,
        event_code=code,
        classifier=cls,
        event_at=at,
        location_unlocode=location,
        location_role=role,
        vessel_name=vessel,
        voyage_no=voyage,
        container_number=container,
        empty_indicator=empty or (None if transport else EmptyIndicator.LADEN),
        source_event=f"test.{code}",
        raw={"code": code},
    )


def snapshot(*events: ProviderEvent, **kw: Any) -> TrackingSnapshot:
    return TrackingSnapshot(status=SubscriptionStatus.ACTIVE, events=tuple(events), **kw)


async def ingest(
    ws: Workspace,
    subscription_id: uuid.UUID,
    events: Sequence[ProviderEvent],
    *,
    at: datetime,
    reg: TrackingProviders | None = None,
    **kw: Any,
) -> IngestReport:
    ctx = system_ctx(ws)
    with clock.frozen_at(at):
        async with tracking_unit(ctx, ws.sessions) as u:
            service = build_tracking_service(
                ctx, u, providers=reg or registry(), settings=get_settings()
            )
            sub = await u.tracking.subscriptions.get(subscription_id)
            assert sub is not None
            return await service.ingest(sub, snapshot(*events, **kw))


def sync_service(ws: Workspace, reg: TrackingProviders) -> TrackingSyncService:
    settings = get_settings()
    return TrackingSyncService(
        ws.sessions,
        reg,
        settings=tracking_settings(settings),
        build=lambda ctx, unit: build_tracking_service(ctx, unit, providers=reg, settings=settings),
    )


async def rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


def ctx_of(ws: Workspace) -> TenantContext:
    return system_ctx(ws)
