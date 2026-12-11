"""Export proceeds countdown per shipping bill (#865, RLS-01) — thin, read-only.

Open shipping bills with their realisation chain, due date, risk band and ready-to-POST
extension / write-off drafts for `POST /realisation-requests`. Both routes need `finance:read`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import require
from app.api.deps.export_proceeds import get_export_proceeds_service
from app.api.screens import screens
from app.core.export_proceeds_constants import ProceedsBand
from app.core.permissions import Permission
from app.schemas.export_proceeds import ExportProceedsDetail, ExportProceedsPage
from app.services.export_proceeds_service import ExportProceedsService

READ = [Depends(require(Permission.FINANCE_READ))]
SCREENS = screens("RLS-01")

Service = Annotated[ExportProceedsService, Depends(get_export_proceeds_service)]

router = APIRouter(prefix="/export-proceeds", tags=["export-proceeds"])


@router.get(
    "",
    response_model=ExportProceedsPage,
    dependencies=READ,
    summary="Open shipping bills: realisation chain, due date and risk band",
    openapi_extra=SCREENS,
)
async def list_export_proceeds(
    service: Service,
    band: Annotated[
        list[ProceedsBand] | None, Query(alias="band", description="Repeatable")
    ] = None,
    customer_id: uuid.UUID | None = None,
    bank_code: Annotated[str | None, Query(max_length=32)] = None,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    # --- #884 bank confirmation
    differs: Annotated[
        bool | None,
        Query(description="True: only bills whose bank view differs from our records"),
    ] = None,
    # --- end #884
) -> ExportProceedsPage:
    return await service.list(
        bands=band,
        customer_id=customer_id,
        bank_code=bank_code,
        shipment_id=shipment_id,
        cursor=cursor,
        limit=limit,
        differs=differs,  # #884
    )


@router.get(
    "/{declaration_id}",
    response_model=ExportProceedsDetail,
    dependencies=READ,
    summary="One shipping bill's realisation chain with the records behind each step",
    openapi_extra=SCREENS,
)
async def get_export_proceeds(declaration_id: uuid.UUID, service: Service) -> ExportProceedsDetail:
    return await service.get(declaration_id)
