"""Build shipments directly through the coordinator (no HTTP), for coordinator and timer tests."""

from __future__ import annotations

import uuid

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.party import Party
from app.repositories.activity import AuditRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment import ShipmentCreate, ShipmentRead
from app.services.numbering_service import NumberingService
from app.services.shipments.coordinator import ApplyResult, ShipmentCoordinator
from app.services.shipments.proposals import ShipmentProposal
from tests.integration.conftest import Workspace


def system_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def create_shipment(ws: Workspace, **overrides: object) -> ShipmentRead:
    ctx = system_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        repos = ShipmentRepositories.from_session(s)
        party = await repos.parties.add(
            Party(
                tenant_id=ws.tenant_id,
                legal_name=f"Synthetic Customer {uuid.uuid4().hex[:6]}",
                roles=["customer"],
                country="DE",
            )
        )
        numbering = NumberingService(
            ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=1
        )
        data = ShipmentCreate.model_validate(
            {
                "customer_id": party.id,
                "destination_country": "DE",
                "incoterm": "CIF",
                "payment_method": "lc_sight",
                **overrides,
            }
        )
        return await ShipmentCoordinator(ctx, repos, numbering).create(data)


async def apply(
    ws: Workspace,
    shipment_id: uuid.UUID,
    proposal: ShipmentProposal,
    *,
    expected_version: int | None = None,
) -> ApplyResult:
    ctx = system_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        coordinator = ShipmentCoordinator(ctx, ShipmentRepositories.from_session(s))
        return await coordinator.apply(shipment_id, proposal, expected_version=expected_version)
