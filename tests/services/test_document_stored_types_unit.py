"""DocumentService.upload(renderable_only=True) refuses stored-only types before the database."""

from __future__ import annotations

from typing import cast

import pytest

from app.core import copy
from app.core.exceptions import UnsupportedMediaTypeError
from app.core.tenancy import TenantContext
from app.schemas.document import DocumentUploadMeta, UploadedFile
from tests import stored_types_support as s
from tests.services.test_document_service_unit import service


@pytest.mark.parametrize("name", sorted(s.STORED))
async def test_renderable_only_refuses_stored_only_types(
    tenant_a: TenantContext, name: str
) -> None:
    data, _, filename = s.STORED[name]
    svc, scanner = service(tenant_a)
    with pytest.raises(UnsupportedMediaTypeError) as err:
        await svc.upload(
            DocumentUploadMeta(),
            UploadedFile(filename, "application/octet-stream", data),
            renderable_only=True,
        )
    assert err.value.message == copy.DOCUMENTS["unsupported_type"]
    assert scanner.scanned == []


async def test_a_type_nobody_takes_lists_the_accepted_ones(tenant_a: TenantContext) -> None:
    svc, _ = service(tenant_a)
    with pytest.raises(UnsupportedMediaTypeError) as err:
        await svc.upload(DocumentUploadMeta(), UploadedFile("a.docm", None, s.DOCM))
    assert err.value.message == copy.DOCUMENTS["unsupported_upload_type"]


async def test_a_stale_render_task_leaves_a_stored_only_document_alone() -> None:
    from types import SimpleNamespace
    from typing import Any

    from app.clients.rendering.base import RenderLimits
    from app.clients.rendering.fake import FakeRenderer
    from app.clients.storage.fake import FakeStorage
    from app.services.document_render_service import DocumentRenderService, RenderOutcome

    svc = DocumentRenderService(
        cast(Any, object()),
        FakeStorage(),
        FakeRenderer(),
        RenderLimits(dpi=72, max_px=2000, max_pages=5),
    )
    doc = SimpleNamespace(render_status="failed", render_error="no preview", mime_type=s.DOCX_MIME)
    out = await svc._claim_found(cast(Any, None), cast(Any, object()), cast(Any, doc))
    assert out is RenderOutcome.SKIPPED
    assert (doc.render_status, doc.render_error) == ("failed", "no preview")
