"""Read an LC (MT700) or amendment (MT707) from a PDF or scan into SWIFT text (LC-02, LC-05; #56)
— thin.

Document reading must be on (409 `ai_feature_disabled` while it is off or in shadow). Nothing is
saved: the person reviews the text in the paste box, then creates or amends the LC as usual.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.api.deps import get_lc_read_service, require, require_ai
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.ai_features import AIFeature
from app.core.permissions import Permission
from app.schemas.lc_read import SwiftKind, SwiftReadingRead
from app.services.lc_read_service import MAX_BYTES, LcReadService

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post(
    "/read-swift",
    operation_id="read_swift_from_document",
    response_model=SwiftReadingRead,
    dependencies=[
        Depends(require(Permission.TRADE_WRITE)),
        Depends(require_ai(AIFeature.DOCUMENT_READING)),
    ],
    summary="Read an LC or amendment from a PDF or scan into SWIFT text to review",
    openapi_extra=screens("LC-02", "LC-05"),
)
async def read_swift_from_document(
    file: Annotated[UploadFile, File(description="PDF, PNG, JPEG or TIFF, up to 10 MB, 10 pages.")],
    kind: Annotated[SwiftKind, Form(description="`mt700` (the LC) or `mt707` (an amendment).")],
    service: Annotated[LcReadService, Depends(get_lc_read_service)],
) -> SwiftReadingRead:
    """The upload is read in memory and not stored. Each tag carries its page and the exact text
    it was read from; tags the parser would refuse, that were read at under 0.8 confidence or
    whose quote is not on the page are listed in `unsure`. 413 too large, 415 not a PDF or image,
    422 nothing readable."""
    data = await read_capped(file, MAX_BYTES)
    return await service.read(kind, file.filename, data)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1490
