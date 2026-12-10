"""#56 read an LC from a PDF or scan

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.readers.lc_swift import LcSwiftReader
from app.ai.router.router import ModelRouter
from app.api.deps.base import DB, get_model_router, get_tenant_context, get_upload_scanner
from app.api.deps.document_sets import get_document_renderer
from app.clients.ocr.base import OcrEngine
from app.clients.ocr.factory import get_ocr
from app.clients.rendering.base import DocumentRenderer
from app.clients.scanning.base import VirusScanner
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.services.ai_usage_service import UsageMeter
from app.services.lc_read_service import LcReadService


def get_lc_swift_reader(router: ModelRouter = Depends(get_model_router)) -> LcSwiftReader:
    return LcSwiftReader(router)


def get_lc_read_ocr() -> OcrEngine | None:
    """The OCR port for scans (None when switched off); overridden in tests."""
    return get_ocr()


def get_lc_read_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    reader: LcSwiftReader = Depends(get_lc_swift_reader),
    renderer: DocumentRenderer = Depends(get_document_renderer),
    ocr: OcrEngine | None = Depends(get_lc_read_ocr),
    scanner: VirusScanner = Depends(get_upload_scanner),
) -> LcReadService:
    return LcReadService(
        ctx,
        reader,
        renderer,
        ocr,
        scanner,
        UsageMeter.on(ctx, db),
        ocr_languages=get_settings().ocr_languages,
    )
