"""DocumentService.upload(renderable_only=True) refuses stored-only types before the database."""

from __future__ import annotations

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
