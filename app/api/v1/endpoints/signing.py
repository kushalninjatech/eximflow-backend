"""Signing certificates of company signatories and the signatures of a document — thin
(DOC-06; ADR 0362). Signing itself happens on `POST /documents/{id}/finalize` with `sign`.

Uploading or removing a certificate needs `settings:manage` and is rate-limited as a sensitive
action; reading one needs `tenant:read`; reading a document's signatures needs `trade:read`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status

from app.api.deps import get_current_user, get_signing_service, require
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.config import get_settings
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.signing import SignatureInfo, SigningCertificateRead
from app.services.signing_service import SigningService

router = APIRouter(tags=["documents"])

CERT_PATH = "/company/signatories/{signatory_id}/signing-certificate"
CERT_WRITE = [
    Depends(require(Permission.SETTINGS_MANAGE)),
    Depends(sensitive_action_limit("signing_certificate")),
]
SCREENS = screens("DOC-06")


@router.post(
    CERT_PATH,
    response_model=SigningCertificateRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=CERT_WRITE,
    openapi_extra=SCREENS,
    summary="Upload a signatory's signing certificate",
)
async def upload_signing_certificate(
    signatory_id: uuid.UUID,
    file: Annotated[UploadFile, File(description="PKCS#12 (.p12 / .pfx): key and certificate")],
    password: Annotated[str, Form(description="The file's password; used once, never kept")] = "",
    current: CurrentUser = Depends(get_current_user),
    service: SigningService = Depends(get_signing_service),
) -> SigningCertificateRead:
    """Opened once to check it (readable, has a key allowed to sign, not expired), then stored
    encrypted without its password. Replaces the signatory's current certificate."""
    data = await read_capped(file, get_settings().signing_certificate_max_bytes)
    return await service.upload(signatory_id, data, password, current)


@router.get(
    CERT_PATH,
    response_model=SigningCertificateRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=SCREENS,
    summary="Get a signatory's signing certificate",
)
async def get_signing_certificate(
    signatory_id: uuid.UUID,
    service: SigningService = Depends(get_signing_service),
) -> SigningCertificateRead:
    """Public facts only: subject, issuer, serial, validity and fingerprint."""
    return await service.get(signatory_id)


@router.delete(
    CERT_PATH,
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=CERT_WRITE,
    openapi_extra=SCREENS,
    summary="Remove a signatory's signing certificate",
)
async def remove_signing_certificate(
    signatory_id: uuid.UUID,
    service: SigningService = Depends(get_signing_service),
) -> Response:
    """Archived, never deleted; documents are no longer signed with it."""
    await service.remove(signatory_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/documents/{document_id}/signatures",
    response_model=list[SignatureInfo],
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=SCREENS,
    summary="List a document's signatures",
)
async def list_document_signatures(
    document_id: uuid.UUID,
    service: SigningService = Depends(get_signing_service),
) -> list[SignatureInfo]:
    """The signatures in the document's current file, checked offline: intact, sound, covering
    the whole file, certificate valid at signing time. Revocation is not checked."""
    return await service.signatures(document_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1540
