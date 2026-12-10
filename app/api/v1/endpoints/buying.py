"""Buying and stock endpoints — thin (ADRs 0139-0141): goods receipts, lots and stock, allocations,
FEFO suggestions, supplier bills and the purchasing settings.

Receipts, lots and stock need `trade:read` to read and `trade:write` to write. Supplier bills are
costs: reading them needs costs visibility (`finance:read` or `trade:write`, 403 `costs_hidden`
otherwise) and writing them `finance:write`. Writes to an existing record take `If-Match`; PATCH
requires it. Creates accept an `Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_current_user,
    get_goods_receipt_service,
    get_idempotency_service,
    get_purchasing_settings_service,
    get_stock_service,
    get_vendor_bill_service,
    require,
)
from app.api.screens import screens
from app.core.buying_constants import (
    CostCategory,
    GoodsReceiptStatus,
    LotStatus,
    MatchStatus,
    StockGroupBy,
    VendorBillKind,
    VendorBillStatus,
)
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.buying import (
    AllocationsPut,
    AnyBillCreate,
    FefoSuggestion,
    GoodsReceiptCreate,
    GoodsReceiptDetail,
    GoodsReceiptRead,
    GoodsReceiptReverse,
    GoodsReceiptUpdate,
    LotAllocationCreate,
    LotCreate,
    LotDetail,
    LotMovementCreate,
    LotRead,
    LotUpdate,
    PurchasingSettingsRead,
    PurchasingSettingsUpdate,
    StockRowRead,
    VendorBillDetail,
    VendorBillRead,
    VendorBillTransitionIn,
    VendorBillUpdate,
)
from app.schemas.common import DecimalIn, UnitCode
from app.schemas.pagination import Page
from app.services.goods_receipt_service import GoodsReceiptService
from app.services.idempotency_service import IdempotencyService
from app.services.record_support import ensure_can_see_archived
from app.services.stock_service import PurchasingSettingsService, StockService
from app.services.vendor_bill_service import VendorBillService

TRADE_READ = [Depends(require(Permission.TRADE_READ))]
TRADE_WRITE = [Depends(require(Permission.TRADE_WRITE))]
FINANCE_WRITE = [Depends(require(Permission.FINANCE_WRITE))]
Q = Annotated[str | None, Query(max_length=100)]
Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Days = Annotated[int | None, Query(ge=0, le=3650)]

RECEIPT_SCREENS = screens("GRN-01", "PO-02")
STOCK_SCREENS = screens("STK-01", "STK-02")
LOT_SCREENS = screens("STK-01", "STK-02")
ALLOCATION_SCREENS = screens("STK-03")
FEFO_SCREENS = screens("STK-03")
MOVEMENT_SCREENS = screens("STK-02")
BILL_SCREENS = screens("CST-01", "CST-02", "PO-02")
# Service bills and their allocations to shipments (ADR 0370).
SERVICE_BILL_SCREENS = screens("CST-01", "CST-02", "SHP-03i")
LIST_BILL_SCREENS = screens("CST-01", "CST-02", "PO-02", "SHP-03i")
SETTINGS_SCREENS = screens("SET-01")

goods_receipts_router = APIRouter(prefix="/goods-receipts", tags=["buying"])
stock_router = APIRouter(prefix="/stock", tags=["buying"])
lots_router = APIRouter(prefix="/lots", tags=["buying"])
vendor_bills_router = APIRouter(prefix="/vendor-bills", tags=["buying"])
settings_router = APIRouter(prefix="/settings", tags=["settings"])


def _optional_version(if_match: str | None) -> int | None:
    """Actions accept `If-Match` (checked when sent); the row lock serialises them either way."""
    return parse_if_match(if_match) if if_match is not None else None


# ---------------------------------------------------------------- goods receipts


@goods_receipts_router.get(
    "",
    response_model=Page[GoodsReceiptRead],
    dependencies=TRADE_READ,
    openapi_extra=RECEIPT_SCREENS,
)
async def list_goods_receipts(
    purchase_order_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    status_: Annotated[list[GoodsReceiptStatus] | None, Query(alias="status")] = None,
    q: Q = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: GoodsReceiptService = Depends(get_goods_receipt_service),
) -> Page[GoodsReceiptRead]:
    """Goods receipts, newest first; filter by purchase order, supplier or status."""
    return await service.list(
        purchase_order_id=purchase_order_id,
        supplier_id=supplier_id,
        statuses=status_,
        q=q,
        cursor=cursor,
        limit=limit,
    )


@goods_receipts_router.post(
    "",
    response_model=GoodsReceiptDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    openapi_extra=RECEIPT_SCREENS,
)
async def create_goods_receipt(
    body: GoodsReceiptCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: GoodsReceiptService = Depends(get_goods_receipt_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> GoodsReceiptDetail:
    """Post goods received against a purchase order: received, accepted and rejected per PO
    line; each accepted line becomes a lot."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=GoodsReceiptDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@goods_receipts_router.get(
    "/{goods_receipt_id}",
    response_model=GoodsReceiptDetail,
    dependencies=TRADE_READ,
    openapi_extra=RECEIPT_SCREENS,
)
async def get_goods_receipt(
    goods_receipt_id: uuid.UUID,
    response: Response,
    service: GoodsReceiptService = Depends(get_goods_receipt_service),
) -> GoodsReceiptDetail:
    result = await service.get(goods_receipt_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@goods_receipts_router.patch(
    "/{goods_receipt_id}",
    response_model=GoodsReceiptDetail,
    dependencies=TRADE_WRITE,
    openapi_extra=RECEIPT_SCREENS,
)
async def update_goods_receipt(
    goods_receipt_id: uuid.UUID,
    body: GoodsReceiptUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: GoodsReceiptService = Depends(get_goods_receipt_service),
) -> GoodsReceiptDetail:
    """Change the delivery reference, location label or notes (quantities are reversed, never
    edited)."""
    result = await service.update(goods_receipt_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@goods_receipts_router.post(
    "/{goods_receipt_id}/reverse",
    response_model=GoodsReceiptDetail,
    dependencies=TRADE_WRITE,
    openapi_extra=RECEIPT_SCREENS,
)
async def reverse_goods_receipt(
    goods_receipt_id: uuid.UUID,
    body: GoodsReceiptReverse,
    response: Response,
    if_match: IfMatch = None,
    service: GoodsReceiptService = Depends(get_goods_receipt_service),
) -> GoodsReceiptDetail:
    """Undo a receipt with a reason: 409 when its lots are allocated or moved, or an approved
    three-way bill depends on it."""
    result = await service.reverse(
        goods_receipt_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# ---------------------------------------------------------------- stock


@stock_router.get(
    "",
    response_model=Page[StockRowRead],
    dependencies=TRADE_READ,
    openapi_extra=STOCK_SCREENS,
)
async def list_stock(
    group_by: StockGroupBy = StockGroupBy.PRODUCT,
    product_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    container_id: uuid.UUID | None = None,
    expiring_within_days: Days = None,
    include_empty: bool = False,
    cursor: str | None = None,
    limit: Limit = None,
    service: StockService = Depends(get_stock_service),
) -> Page[StockRowRead]:
    """Stock by product, by product in each place (`location`), or per lot: on hand, allocated,
    available and blocked (held or expired)."""
    return await service.stock(
        group_by=group_by,
        product_id=product_id,
        location_id=location_id,
        container_id=container_id,
        expiring_within_days=expiring_within_days,
        include_empty=include_empty,
        cursor=cursor,
        limit=limit,
    )


@stock_router.get(
    "/fefo-suggestion",
    response_model=FefoSuggestion,
    dependencies=TRADE_READ,
    summary="Suggest lots to allocate, first expired first out",
    openapi_extra=FEFO_SCREENS,
)
async def suggest_fefo_lots(
    product_id: uuid.UUID,
    quantity: Annotated[DecimalIn, Query(gt=0, max_digits=18, decimal_places=4)],
    unit: Annotated[UnitCode | None, Query()] = None,
    location_id: uuid.UUID | None = None,
    container_id: uuid.UUID | None = None,
    min_expiry: date | None = None,
    service: StockService = Depends(get_stock_service),
) -> FefoSuggestion:
    """Lots to take `quantity` from, oldest expiry first; `min_expiry` skips lots that expire
    sooner (a buyer's minimum shelf life). A suggestion: allocate with `POST /lots/{id}/allocations`."""
    return await service.fefo(
        product_id=product_id,
        quantity=Decimal(quantity),
        unit=unit,
        location_id=location_id,
        container_id=container_id,
        min_expiry=min_expiry,
    )


# ---------------------------------------------------------------- lots


@lots_router.get(
    "", response_model=Page[LotRead], dependencies=TRADE_READ, openapi_extra=LOT_SCREENS
)
async def list_lots(
    product_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    container_id: uuid.UUID | None = None,
    goods_receipt_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    status_: Annotated[list[LotStatus] | None, Query(alias="status")] = None,
    expiring_within_days: Days = None,
    with_stock: bool = False,
    q: Q = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: StockService = Depends(get_stock_service),
) -> Page[LotRead]:
    """Lots, soonest expiry first (reversed lots only when asked for by status)."""
    return await service.list_lots(
        product_id=product_id,
        location_id=location_id,
        container_id=container_id,
        goods_receipt_id=goods_receipt_id,
        supplier_id=supplier_id,
        statuses=status_,
        expiring_within_days=expiring_within_days,
        with_stock=with_stock,
        q=q,
        cursor=cursor,
        limit=limit,
    )


@lots_router.post(
    "",
    response_model=LotDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    openapi_extra=LOT_SCREENS,
)
async def create_lot(
    body: LotCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: StockService = Depends(get_stock_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> LotDetail:
    """Record opening stock (or stock found in a count) by hand, with a reason."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_lot(body),
        model=LotDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@lots_router.get(
    "/{lot_id}", response_model=LotDetail, dependencies=TRADE_READ, openapi_extra=LOT_SCREENS
)
async def get_lot(
    lot_id: uuid.UUID,
    response: Response,
    service: StockService = Depends(get_stock_service),
) -> LotDetail:
    result = await service.get_lot(lot_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@lots_router.patch(
    "/{lot_id}", response_model=LotDetail, dependencies=TRADE_WRITE, openapi_extra=LOT_SCREENS
)
async def update_lot(
    lot_id: uuid.UUID,
    body: LotUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: StockService = Depends(get_stock_service),
) -> LotDetail:
    """Batch details and dates, the bin label, notes; put on hold (with a reason) or release."""
    result = await service.update_lot(lot_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@lots_router.post(
    "/{lot_id}/allocations",
    response_model=LotDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    openapi_extra=ALLOCATION_SCREENS,
)
async def allocate_lot(
    lot_id: uuid.UUID,
    body: LotAllocationCreate,
    response: Response,
    if_match: IfMatch = None,
    service: StockService = Depends(get_stock_service),
) -> LotDetail:
    """Reserve part of the lot for a sales-order line or a shipment line."""
    result = await service.allocate(lot_id, body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@lots_router.delete(
    "/{lot_id}/allocations/{allocation_id}",
    response_model=LotDetail,
    dependencies=TRADE_WRITE,
    summary="Release an allocation",
    openapi_extra=ALLOCATION_SCREENS,
)
async def release_lot_allocation(
    lot_id: uuid.UUID,
    allocation_id: uuid.UUID,
    response: Response,
    reason: Annotated[str | None, Query(min_length=1, max_length=500)] = None,
    if_match: IfMatch = None,
    service: StockService = Depends(get_stock_service),
) -> LotDetail:
    """Free what the allocation still holds; it stays in the lot's history as released."""
    result = await service.release(
        lot_id, allocation_id, reason=reason, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@lots_router.post(
    "/{lot_id}/movements",
    response_model=LotDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    openapi_extra=MOVEMENT_SCREENS,
)
async def create_lot_movement(
    lot_id: uuid.UUID,
    body: LotMovementCreate,
    response: Response,
    if_match: IfMatch = None,
    service: StockService = Depends(get_stock_service),
) -> LotDetail:
    """Issue stock (optionally against an allocation), adjust it or write it off, with a
    reason."""
    result = await service.move(lot_id, body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# ---------------------------------------------------------------- supplier bills


@vendor_bills_router.get(
    "",
    response_model=Page[VendorBillRead],
    dependencies=TRADE_READ,
    openapi_extra=LIST_BILL_SCREENS,
)
async def list_vendor_bills(
    purchase_order_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    status_: Annotated[list[VendorBillStatus] | None, Query(alias="status")] = None,
    match_status: Annotated[list[MatchStatus] | None, Query()] = None,
    due_by: date | None = None,
    include_archived: bool = False,
    q: Q = None,
    cursor: str | None = None,
    limit: Limit = None,
    kind: VendorBillKind | None = None,
    shipment_id: uuid.UUID | None = None,
    sales_order_id: uuid.UUID | None = None,
    cost_category: CostCategory | None = None,
    current: CurrentUser = Depends(get_current_user),
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> Page[VendorBillRead]:
    """Supplier bills (payables), goods and service, newest first. `kind` picks one;
    `shipment_id` / `sales_order_id` keep service bills charged to that record, `cost_category`
    those with such a line. 403 `costs_hidden` for roles that may not see what we pay suppliers;
    archived drafts for owners and admins (`include_archived`)."""
    ensure_can_see_archived(current.permissions, include_archived)
    return await service.list(
        purchase_order_id=purchase_order_id,
        supplier_id=supplier_id,
        statuses=status_,
        match_statuses=match_status,
        due_by=due_by,
        include_archived=include_archived,
        q=q,
        cursor=cursor,
        limit=limit,
        kind=kind,
        shipment_id=shipment_id,
        sales_order_id=sales_order_id,
        cost_category=cost_category,
    )


@vendor_bills_router.post(
    "",
    response_model=VendorBillDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=LIST_BILL_SCREENS,
)
async def create_vendor_bill(
    body: AnyBillCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: VendorBillService = Depends(get_vendor_bill_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> VendorBillDetail:
    """Record a supplier's bill: for goods against a purchase order (matched at once), or with
    `"kind": "service"` a bill for a service (no purchase order, no match) whose cost lines are
    charged to shipments and sales orders. 422 `service_bill_fields` for fields of the other
    kind, `payee_role` for a buyer-side vendor, `allocation_exceeds_line` when a line's
    allocations add up to more than its amount."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=VendorBillDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@vendor_bills_router.get(
    "/{vendor_bill_id}",
    response_model=VendorBillDetail,
    dependencies=TRADE_READ,
    openapi_extra=BILL_SCREENS,
)
async def get_vendor_bill(
    vendor_bill_id: uuid.UUID,
    response: Response,
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> VendorBillDetail:
    result = await service.get(vendor_bill_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@vendor_bills_router.patch(
    "/{vendor_bill_id}",
    response_model=VendorBillDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=BILL_SCREENS,
)
async def update_vendor_bill(
    vendor_bill_id: uuid.UUID,
    body: VendorBillUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> VendorBillDetail:
    """Edit a draft bill; a goods bill is matched again. A service bill takes its header fields
    only (422 `service_bill_fields` otherwise)."""
    result = await service.update(vendor_bill_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@vendor_bills_router.delete(
    "/{vendor_bill_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=FINANCE_WRITE,
    summary="Archive a draft supplier bill",
    openapi_extra=BILL_SCREENS,
)
async def delete_vendor_bill(
    vendor_bill_id: uuid.UUID,
    if_match: IfMatch = None,
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> None:
    """Archive a draft (ADR 0074); an approved bill is cancelled with a reason instead.
    `If-Match` is required."""
    await service.archive(vendor_bill_id, expected_version=_optional_version(if_match))


@vendor_bills_router.post(
    "/{vendor_bill_id}/match",
    response_model=VendorBillDetail,
    dependencies=FINANCE_WRITE,
    summary="Match a supplier bill again",
    openapi_extra=BILL_SCREENS,
)
async def match_vendor_bill(
    vendor_bill_id: uuid.UUID,
    response: Response,
    if_match: IfMatch = None,
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> VendorBillDetail:
    """Match the bill against its purchase order and receipts again (after receipts or the
    tolerances changed). 422 `service_bill_fields` on a service bill (nothing to match)."""
    result = await service.match(vendor_bill_id, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@vendor_bills_router.post(
    "/{vendor_bill_id}/transitions",
    response_model=VendorBillDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=BILL_SCREENS,
)
async def transition_vendor_bill(
    vendor_bill_id: uuid.UUID,
    body: VendorBillTransitionIn,
    response: Response,
    if_match: IfMatch = None,
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> VendorBillDetail:
    """Approve (a mismatch needs a reason), reopen (with a reason) or cancel (with a reason)."""
    result = await service.transition(
        vendor_bill_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@vendor_bills_router.put(
    "/{vendor_bill_id}/lines/{line_id}/allocations",
    response_model=VendorBillDetail,
    dependencies=FINANCE_WRITE,
    summary="Replace a service-bill line's allocations",
    openapi_extra=SERVICE_BILL_SCREENS,
)
async def put_vendor_bill_allocations(
    vendor_bill_id: uuid.UUID,
    line_id: uuid.UUID,
    body: AllocationsPut,
    response: Response,
    if_match: IfMatch = None,
    service: VendorBillService = Depends(get_vendor_bill_service),
) -> VendorBillDetail:
    """Charge a service-bill line to shipments and sales orders (replacing what it charged
    before). `If-Match` on the bill is required; 422 `allocation_exceeds_line` when the
    allocations add up to more than the line's amount (its tax is never allocated), 409
    `vendor_bill_locked` on a cancelled or archived bill, 404 for another workspace's records."""
    result = await service.put_allocations(
        vendor_bill_id, line_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# ---------------------------------------------------------------- settings


@settings_router.get(
    "/purchasing",
    response_model=PurchasingSettingsRead,
    dependencies=TRADE_READ,
    summary="Get the purchasing settings",
    openapi_extra=SETTINGS_SCREENS,
)
async def get_purchasing_settings(
    response: Response,
    service: PurchasingSettingsService = Depends(get_purchasing_settings_service),
) -> PurchasingSettingsRead:
    result = await service.get()
    response.headers["ETag"] = etag_for(result.version)
    return result


@settings_router.put(
    "/purchasing",
    response_model=PurchasingSettingsRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    summary="Set the purchasing settings",
    openapi_extra=SETTINGS_SCREENS,
)
async def set_purchasing_settings(
    body: PurchasingSettingsUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: PurchasingSettingsService = Depends(get_purchasing_settings_service),
) -> PurchasingSettingsRead:
    """Matching tolerances, the over-receipt allowance, the default match type and how many
    days before expiry lots raise an alert."""
    result = await service.update(body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


routers = (goods_receipts_router, stock_router, lots_router, vendor_bills_router, settings_router)


# Where app/api/v1/router.py includes this module's routers (#799).
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = (
    (910, goods_receipts_router),
    (920, stock_router),
    (930, lots_router),
    (940, vendor_bills_router),
    (950, settings_router),
)
