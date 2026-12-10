"""Government data files — thin (ADR 0396; invoice detail INV-02, shipment documents SHP-03f).

Files a person uploads on a government portal, drafted from the records, and the portal's
response files read back to record the references. EximFlow never submits anything: the drafted
file is a document to download. Reads need `trade:read` or `finance:read` and writes
`trade:write` or `finance:write`; the service then checks the kind's record type (403) and each
record (404).
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from app.api.deps import get_gov_file_service, require_any
from app.api.screens import screens
from app.core.permissions import Permission
from app.packs.gov_files import GovFileRecordType
from app.schemas.gov_files import GovFileGenerate, GovFileKindRead, GovFileRunRead
from app.schemas.pagination import Page
from app.services.gov_files.service import MAX_BYTES, GovFileService

READ = [Depends(require_any(Permission.TRADE_READ, Permission.FINANCE_READ))]
WRITE = [Depends(require_any(Permission.FINANCE_WRITE, Permission.TRADE_WRITE))]
SCREENS = screens("INV-02", "SHP-03f")

router = APIRouter(prefix="/gov-files", tags=["government-files"])


@router.get(
    "/kinds",
    response_model=list[GovFileKindRead],
    dependencies=READ,
    openapi_extra=SCREENS,
)
async def list_gov_file_kinds(
    record_type: GovFileRecordType | None = None,
    service: GovFileService = Depends(get_gov_file_service),
) -> list[GovFileKindRead]:
    """The government files the country packs of the workspace's legal entities declare, for
    the record types you can read. `status: to_verify` means the format isn't verified yet."""
    return await service.kinds(record_type)


@router.post(
    "/generate",
    response_model=GovFileRunRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def generate_gov_file(
    body: GovFileGenerate,
    service: GovFileService = Depends(get_gov_file_service),
) -> GovFileRunRead:
    """Draft the file from the records (one file for all of them), store it as a document linked
    to each record, and return a download link. Nothing is sent to the portal."""
    return await service.generate(body.kind_code, body.record_ids)


@router.post(
    "/import",
    response_model=GovFileRunRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def import_gov_file(
    kind_code: Annotated[str, Form(min_length=1, max_length=48)],
    file: Annotated[UploadFile, File()],
    service: GovFileService = Depends(get_gov_file_service),
) -> GovFileRunRead:
    """Read the portal's response file and record each reference on its invoice. A different
    reference already on an invoice is never overwritten."""
    data = await file.read(MAX_BYTES + 1)
    return await service.import_file(kind_code, file.filename or "upload", data)


@router.get(
    "/runs",
    response_model=Page[GovFileRunRead],
    dependencies=READ,
    openapi_extra=SCREENS,
)
async def list_gov_file_runs(
    kind_code: Annotated[str | None, Query(max_length=48)] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: GovFileService = Depends(get_gov_file_service),
) -> Page[GovFileRunRead]:
    """Files drafted and response files read, newest first."""
    return await service.runs(kind_code=kind_code, cursor=cursor, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1620
