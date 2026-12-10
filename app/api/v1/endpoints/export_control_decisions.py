"""Export controls on a sales order (SO-02i; #116, ADR 0284): where each line stands under the
seller's regimes, and a person's decision per line and regime — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import get_export_control_decision_service, require, require_any
from app.api.screens import screens
from app.core.http import etag_for
from app.core.permissions import Permission
from app.services.export_controls.decision_service import (
    ExportControlDecisionPut,
    ExportControlDecisionRead,
    ExportControlDecisionService,
    ExportControlStatusRead,
)

router = APIRouter(prefix="/orders/sales-orders", tags=["orders"])

READ = [Depends(require(Permission.TRADE_READ))]
# Recording a decision needs `trade:write`; overriding a "yes" catch-all answer needs
# `approvals:decide`. The service checks which.
DECIDE = [Depends(require_any(Permission.TRADE_WRITE, Permission.APPROVALS_DECIDE))]

Decisions = Annotated[ExportControlDecisionService, Depends(get_export_control_decision_service)]


@router.get(
    "/{order_id}/export-control",
    response_model=ExportControlStatusRead,
    dependencies=READ,
    summary="Where each line of the order stands under the seller's export-control regimes",
    description=(
        "One row per line and regime the seller entity's pack declares: `ok`, "
        "`needs_classification`, `needs_decision`, `licence_insufficient` or "
        "`catch_all_flagged`, with the decision on file. No regime declared: no rows, `ok`. "
        "(`needs_order_line` is only in an export declaration's 409: a shipment line from no "
        "sales-order line.)"
    ),
    openapi_extra=screens("SO-02i"),
)
async def get_sales_order_export_control(
    order_id: uuid.UUID, service: Decisions
) -> ExportControlStatusRead:
    return await service.status(order_id)


@router.put(
    "/{order_id}/lines/{line_id}/export-control/{regime}",
    response_model=ExportControlDecisionRead,
    dependencies=DECIDE,
    summary="Record the export-control decision for one line under one regime",
    description=(
        "A listed product: no licence needed (with the reason) or the licence that covers it. "
        'A product not on the list: the catch-all answers; a "yes" waits for `override: true` '
        "with the reason (`approvals:decide`). Replacing a decision needs `If-Match`. "
        "422 `export_control_regime_unknown`, `export_control_reason_required`, "
        "`export_control_licence_missing`, `export_control_catch_all_required`, "
        "`licence_not_found`, `licence_regime_mismatch`; 409 `product_not_classified`, "
        "`order_not_open`; 403 `export_control_override_forbidden`."
    ),
    openapi_extra=screens("SO-02i"),
)
async def put_sales_order_line_export_control(
    order_id: uuid.UUID,
    line_id: uuid.UUID,
    regime: str,
    body: ExportControlDecisionPut,
    response: Response,
    service: Decisions,
    if_match: Annotated[str | None, Header()] = None,
) -> ExportControlDecisionRead:
    row = await service.decide(order_id, line_id, regime, body, if_match=if_match)
    response.headers["ETag"] = etag_for(row.version)
    return row


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1470
