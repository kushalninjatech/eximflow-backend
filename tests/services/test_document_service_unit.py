"""DocumentService checks that run before the database: size, type, virus scan."""

from __future__ import annotations

from datetime import timedelta
from typing import cast

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import MARKER, FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.exceptions import (
    BadRequestError,
    FileRejectedError,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
)
from app.core.tenancy import TenantContext
from app.repositories.document import DocumentRepositories
from app.schemas.document import DocumentUploadMeta, UploadedFile
from app.services.document_service import DocumentService, DocumentSettings, object_key
from tests.synthetic_documents import pdf


def service(ctx: TenantContext, *, max_bytes: int = 10_000) -> tuple[DocumentService, FakeScanner]:
    scanner = FakeScanner()
    # Every check below fails before a repository is touched.
    repos = cast(DocumentRepositories, object())
    return (
        DocumentService(
            ctx,
            repos,
            FakeStorage(),
            scanner,
            FakeTaskQueue(),
            DocumentSettings(max_bytes=max_bytes, signed_url_ttl=timedelta(minutes=5)),
        ),
        scanner,
    )


async def test_empty_file_is_refused(tenant_a: TenantContext) -> None:
    svc, _ = service(tenant_a)
    with pytest.raises(BadRequestError, match="empty"):
        await svc.upload(DocumentUploadMeta(), UploadedFile("a.pdf", "application/pdf", b""))


async def test_too_large_is_refused(tenant_a: TenantContext) -> None:
    svc, _ = service(tenant_a, max_bytes=3 * 2**20)
    with pytest.raises(PayloadTooLargeError, match="3 MB"):
        await svc.upload(DocumentUploadMeta(), UploadedFile("a.pdf", None, b"%PDF-" + b"0" * 2**22))


@pytest.mark.parametrize(
    ("data", "declared"),
    [
        (b"<html><script>", "application/pdf"),  # lies about its type
        (b"PK\x03\x04", "application/zip"),
        (b"plain text", None),
    ],
)
async def test_type_comes_from_the_bytes_not_the_name(
    tenant_a: TenantContext, data: bytes, declared: str | None
) -> None:
    svc, _ = service(tenant_a)
    with pytest.raises(UnsupportedMediaTypeError):
        await svc.upload(DocumentUploadMeta(), UploadedFile("invoice.pdf", declared, data))


async def test_virus_scan_rejects_before_anything_is_stored(tenant_a: TenantContext) -> None:
    svc, scanner = service(tenant_a, max_bytes=10**7)
    with pytest.raises(FileRejectedError, match="virus scan"):
        await svc.upload(
            DocumentUploadMeta(), UploadedFile("bl.pdf", "application/pdf", pdf() + MARKER)
        )
    assert scanner.scanned == ["bl.pdf"]


def test_object_key_is_content_addressed() -> None:
    sha = "ab" + "0" * 62
    assert object_key(sha) == f"documents/sha256/ab/{sha}"
