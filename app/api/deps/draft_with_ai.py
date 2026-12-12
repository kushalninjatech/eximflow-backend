"""#94 Draft with AI

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.readers.form_draft import FormDraftReader, FormDraftVisionReader
from app.ai.readers.hs_suggest import HsSuggestReader
from app.ai.router.router import ModelRouter
from app.api.deps.base import (
    get_ai_router,
    get_current_user,
    get_object_storage,
    get_product_index,
    get_session_factory,
    get_tenant_context,
)
from app.clients.ocr.base import OcrEngine
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.price_list import PriceListRepository
from app.repositories.product_catalog import CatalogReferenceRepository, ProductUnitRepository
from app.schemas.auth import CurrentUser
from app.services.ai_draft_service import AIDraftService
from app.services.numbering_service import NumberingService
from app.services.price_list_service import PriceListService
from app.services.product_index_service import ProductIndexService


def get_ai_draft_service(
    # #604: lazy Depends (string annotation, resolved at route build): `get_ai_draft_ocr` is
    # defined later in its own append-only block, so an eager `= Depends(...)` would NameError.
    ocr: Annotated[OcrEngine | None, Depends(get_ai_draft_ocr)],
    ctx: TenantContext = Depends(get_tenant_context),
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    router: ModelRouter = Depends(get_ai_router),
    products: ProductIndexService = Depends(get_product_index),
    current: CurrentUser = Depends(get_current_user),
) -> AIDraftService:
    """Opens its own short transactions: none is held across the model call."""

    async def price_lists(s: AsyncSession) -> PriceListService:
        # As `get_price_list_service`, on the draft's own session (only `lookup` is used).
        tenant = await TenantRepository(s).get(ctx.tenant_id)
        numbering = NumberingService(
            ctx,
            NumberingRepository(s),
            AuditRepository(s),
            fiscal_year_start_month=tenant.fiscal_year_start_month if tenant else 1,
        )
        return PriceListService(
            ctx,
            PriceListRepository(s),
            ProductUnitRepository(s),
            CatalogReferenceRepository(s),
            AuditRepository(s),
            EventRepository(s),
            numbering,
            permissions=current.permissions,
        )

    return AIDraftService(
        ctx,
        sessions,
        storage=storage,
        reader=FormDraftReader(router),
        products=products,
        price_lists=price_lists,
        permissions=current.permissions,
        policy=current.policy,
        user_id=current.user_id,
        ocr=ocr,
        vision_reader=FormDraftVisionReader(router),
        ocr_languages=get_settings().ocr_languages,
        hs_reader=HsSuggestReader(router),
        hs_suggest_enabled=get_settings().ai_hs_suggest_enabled,
    )


# Defined by later modules; called at run time only (#799).
from app.api.deps.draft_with_ai_part_1b import get_ai_draft_ocr  # noqa: E402
