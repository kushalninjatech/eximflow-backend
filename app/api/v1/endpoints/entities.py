"""Legal entities of the workspace (SET-18; ADR 0130): profiles, members limited to entities,
entity numbering series, inter-company trades and the group summary. Thin: the service decides.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status

from app.api.deps import get_entity_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.activity import NumberingSeriesRead, NumberingSeriesWrite
from app.schemas.entity import (
    EntityCreate,
    EntityDetail,
    EntityRead,
    EntityUpdate,
    GroupSummary,
    IntercompanyLinkRead,
    IntercompanyPurchaseOrderCreate,
    MemberEntitiesRead,
    MemberEntitiesWrite,
)
from app.schemas.orders import PurchaseOrderDetail
from app.schemas.pagination import Page
from app.services.entity_service import EntityService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(tags=["entities"])

READ = [Depends(require(Permission.TENANT_READ))]
WRITE = [Depends(require(Permission.SETTINGS_MANAGE))]
SCREENS = screens("SET-18")
Limit = Annotated[int | None, Query(ge=1, le=200)]
SeriesKey = Annotated[str, Path(min_length=2, max_length=40, pattern=r"^[a-z][a-z_]*$")]


@router.get(
    "/entities",
    response_model=Page[EntityRead],
    dependencies=READ,
    summary="List the workspace's legal entities",
    openapi_extra=SCREENS,
)
async def list_entities(
    include_archived: Annotated[
        bool, Query(description="Also list archived entities (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Limit = None,
    service: EntityService = Depends(get_entity_service),
) -> Page[EntityRead]:
    """Members limited to some entities see only theirs."""
    return await service.list(include_archived=include_archived, cursor=cursor, limit=limit)


@router.post(
    "/entities",
    response_model=EntityDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a legal entity",
    openapi_extra=SCREENS,
)
async def create_entity(
    body: EntityCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: EntityService = Depends(get_entity_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> EntityDetail:
    """Without `party_id`, a customer-and-supplier party is created to stand for the entity in
    inter-company trades."""
    entity = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=EntityDetail,
    )
    response.headers["ETag"] = etag_for(entity.version)
    return entity


@router.get(
    "/entities/group-summary",
    response_model=GroupSummary,
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    summary="Open orders and receivables per entity, consolidated without inter-company",
    openapi_extra=SCREENS,
)
async def get_group_summary(service: EntityService = Depends(get_entity_service)) -> GroupSummary:
    return await service.group_summary()


@router.get(
    "/entities/intercompany-links",
    response_model=Page[IntercompanyLinkRead],
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="Inter-company trades: each sale with the matching purchase",
    openapi_extra=SCREENS,
)
async def list_intercompany_links(
    entity_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: EntityService = Depends(get_entity_service),
) -> Page[IntercompanyLinkRead]:
    return await service.intercompany_links(entity_id=entity_id, cursor=cursor, limit=limit)


@router.get(
    "/entities/{entity_id}",
    response_model=EntityDetail,
    dependencies=READ,
    summary="Get a legal entity",
    openapi_extra=SCREENS,
)
async def get_entity(
    entity_id: uuid.UUID,
    response: Response,
    service: EntityService = Depends(get_entity_service),
) -> EntityDetail:
    entity = await service.get(entity_id)
    response.headers["ETag"] = etag_for(entity.version)
    return entity


@router.patch(
    "/entities/{entity_id}",
    response_model=EntityDetail,
    dependencies=WRITE,
    summary="Edit a legal entity or make it the default",
    openapi_extra=SCREENS,
)
async def update_entity(
    entity_id: uuid.UUID,
    body: EntityUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: EntityService = Depends(get_entity_service),
) -> EntityDetail:
    """Editing the default entity edits the workspace's company profile too."""
    entity = await service.update(entity_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(entity.version)
    return entity


@router.delete(
    "/entities/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a legal entity (409 while it has open work or is the default)",
    openapi_extra=SCREENS,
)
async def delete_entity(
    entity_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: EntityService = Depends(get_entity_service),
) -> None:
    await service.archive(entity_id, expected_version=parse_if_match(if_match))


@router.get(
    "/entities/{entity_id}/numbering-series",
    response_model=list[NumberingSeriesRead],
    dependencies=READ,
    summary="An entity's own numbering series",
    openapi_extra=SCREENS,
)
async def list_entity_numbering_series(
    entity_id: uuid.UUID, service: EntityService = Depends(get_entity_service)
) -> list[NumberingSeriesRead]:
    """Keys without a series of their own use the workspace series."""
    return await service.numbering_series(entity_id)


@router.put(
    "/entities/{entity_id}/numbering-series/{key}",
    response_model=NumberingSeriesRead,
    dependencies=WRITE,
    summary="Set an entity's own numbering series for a key",
    openapi_extra=SCREENS,
)
async def put_entity_numbering_series(
    entity_id: uuid.UUID,
    key: SeriesKey,
    body: NumberingSeriesWrite,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: EntityService = Depends(get_entity_service),
) -> NumberingSeriesRead:
    """`If-Match` is required to change an existing series (not to create one)."""
    expected = parse_if_match(if_match) if if_match is not None else None
    series = await service.put_numbering_series(entity_id, key, body, expected_version=expected)
    response.headers["ETag"] = etag_for(series.version)
    return series


@router.get(
    "/workspace/members/{member_id}/entities",
    response_model=MemberEntitiesRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    summary="The entities a member may work in",
    openapi_extra=screens("SET-06", "SET-18"),
)
async def get_member_entities(
    member_id: uuid.UUID, service: EntityService = Depends(get_entity_service)
) -> MemberEntitiesRead:
    return await service.member_entities(member_id)


@router.put(
    "/workspace/members/{member_id}/entities",
    response_model=MemberEntitiesRead,
    dependencies=[Depends(require(Permission.MEMBERS_MANAGE))],
    summary="Limit a member to some entities (empty: every entity)",
    openapi_extra=screens("SET-06", "SET-18"),
)
async def put_member_entities(
    member_id: uuid.UUID,
    body: MemberEntitiesWrite,
    service: EntityService = Depends(get_entity_service),
) -> MemberEntitiesRead:
    """The first entity is the member's home entity: their new records go there unless they
    choose another one with `X-Entity-Id`. Owners can't be limited."""
    return await service.set_member_entities(member_id, body)


@router.post(
    "/orders/sales-orders/{sales_order_id}/intercompany-purchase-order",
    response_model=PurchaseOrderDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Raise the buying entity's purchase order for an inter-company sale",
    openapi_extra=screens("SO-02", "SO-02d", "PO-02"),
)
async def create_intercompany_purchase_order(
    sales_order_id: uuid.UUID,
    body: IntercompanyPurchaseOrderCreate,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: EntityService = Depends(get_entity_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PurchaseOrderDetail:
    """The order's customer must be another of our entities; its purchase order mirrors the
    order's lines, prices and terms, and the two are linked (counted once in group figures)."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.intercompany_purchase_order(sales_order_id, body),
        model=PurchaseOrderDetail,
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 100
