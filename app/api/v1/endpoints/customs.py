"""Customs (CUS-01…05, ADR 0098): the broker's job on a shipment, checklist review, declarations
and their events — thin.

Versioned records answer with an `ETag`; writes take `If-Match`; creates accept an
`Idempotency-Key`. Nothing here files anything with customs: we record what was filed.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from app.api.deps import (
    get_customs_correction_note_service,
    get_customs_declaration_service,
    get_customs_job_service,
    get_idempotency_service,
    require,
)
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.config import get_settings
from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.common import CountryCode
from app.schemas.customs import (
    ChecklistDecisionIn,
    ChecklistRead,
    CorrectionNoteIn,
    CorrectionNoteRead,
    CustomsJobRead,
    CustomsJobUpdate,
    DeclarationCreate,
    DeclarationEventIn,
    DeclarationRead,
    DeclarationTransitionIn,
    DeclarationTypeRead,
    DeclarationUpdate,
)
from app.schemas.document import UploadedFile
from app.schemas.pagination import Page
from app.services.customs_correction_note_service import CustomsCorrectionNoteService
from app.services.customs_declaration_service import CustomsDeclarationService
from app.services.customs_job_service import CustomsJobService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(tags=["customs"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Jobs = Annotated[CustomsJobService, Depends(get_customs_job_service)]
CorrectionNotes = Annotated[
    CustomsCorrectionNoteService, Depends(get_customs_correction_note_service)
]
Declarations = Annotated[CustomsDeclarationService, Depends(get_customs_declaration_service)]
Limit = Annotated[int | None, Query(ge=1, le=200)]
JOB = "/shipments/{shipment_id}/customs-job"
DECLARATION = "/customs-declarations/{customs_declaration_id}"
DECLARATION_SCREENS = screens("CUS-04", "CUS-06", "CUS-07")

# ---------------------------------------------------------------- customs job (CUS-02/03)


@router.get(
    JOB,
    response_model=CustomsJobRead,
    dependencies=READ,
    openapi_extra=screens("CUS-02"),
    summary="Get a shipment's customs broker job",
)
async def get_customs_job(
    shipment_id: uuid.UUID, response: Response, service: Jobs
) -> CustomsJobRead:
    """The broker, documents sent, charges, checklist versions and the shipment's declarations.
    Before the first save the job is empty with version 0."""
    job = await service.get(shipment_id)
    response.headers["ETag"] = etag_for(job.version)
    return job


@router.put(
    JOB,
    response_model=CustomsJobRead,
    dependencies=WRITE,
    openapi_extra=screens("CUS-02"),
    summary="Save a shipment's customs broker job",
)
async def put_customs_job(
    shipment_id: uuid.UUID,
    body: CustomsJobUpdate,
    response: Response,
    service: Jobs,
    if_match: Annotated[str | None, Header()] = None,
) -> CustomsJobRead:
    """Replaces the job. Send `If-Match: W/"0"` the first time."""
    job = await service.put(shipment_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(job.version)
    return job


@router.post(
    f"{JOB}/checklists",
    response_model=ChecklistRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("CUS-03"),
    summary="Add a customs checklist version",
)
async def add_customs_checklist(
    shipment_id: uuid.UUID,
    service: Jobs,
    file: Annotated[UploadFile | None, File(description="PDF, PNG, JPEG or TIFF")] = None,
    document_id: Annotated[uuid.UUID | None, Form()] = None,
    note: Annotated[str | None, Form(max_length=2000)] = None,
) -> ChecklistRead:
    """The broker's draft declaration: upload the file, or name a document we already hold (an
    attachment saved from an email). A pending earlier version is superseded."""
    upload = None
    if file is not None:
        data = await read_capped(file, get_settings().document_max_bytes)
        upload = UploadedFile(file.filename, file.content_type, data)
    return await service.add_checklist(
        shipment_id, file=upload, document_id=document_id, note=(note or "").strip() or None
    )


@router.post(
    f"{JOB}/checklists/{{version_no}}/decision",
    response_model=ChecklistRead,
    dependencies=WRITE,
    openapi_extra=screens("CUS-03"),
    summary="Approve or return a customs checklist",
)
async def decide_customs_checklist(
    shipment_id: uuid.UUID,
    version_no: Annotated[int, Path(ge=1, le=9999)],
    body: ChecklistDecisionIn,
    service: Jobs,
) -> ChecklistRead:
    """Only the latest version, once. A return lists the corrections for the broker."""
    return await service.decide(shipment_id, version_no, body)


# --- #702 checklist correction note
@router.post(
    f"{JOB}/checklists/{{version_no}}/correction-note",
    response_model=CorrectionNoteRead,
    dependencies=WRITE,
    openapi_extra=screens("CUS-03"),
    summary="Draft the correction note to the customs broker",
)
async def draft_checklist_correction_note(
    shipment_id: uuid.UUID,
    version_no: Annotated[int, Path(ge=1, le=9999)],
    service: CorrectionNotes,
    body: CorrectionNoteIn | None = None,
) -> CorrectionNoteRead:
    """Puts the note to the broker, listing the returned checklist's corrections, in Approvals.
    Nothing is sent until a person approves it. Calling again returns the same approval."""
    return await service.draft(shipment_id, version_no, body or CorrectionNoteIn())


# --- end #702


# --- #647 checklist check (ADR 0720)
from app.api.deps import get_customs_checklist_check_service  # noqa: E402
from app.schemas.customs_checklist_check import (  # noqa: E402
    ChecklistComparisonRead,
    ChecklistFindingRead,
    FindingDecisionIn,
)
from app.services.customs_checklist_check_service import (  # noqa: E402
    CustomsChecklistCheckService,
)

ChecklistChecks = Annotated[
    CustomsChecklistCheckService, Depends(get_customs_checklist_check_service)
]
COMPARISON = f"{JOB}/checklists/{{version_no}}/comparison"


@router.post(
    COMPARISON,
    response_model=ChecklistComparisonRead,
    dependencies=WRITE,
    openapi_extra=screens("CUS-03"),
    summary="Compare a customs checklist with our records",
)
async def compare_customs_checklist(
    shipment_id: uuid.UUID,
    version_no: Annotated[int, Path(ge=1, le=9999)],
    service: ChecklistChecks,
) -> ChecklistComparisonRead:
    """Field by field (and item by item) against the shipment, invoice, packing list and company
    records. Only the latest pending version, once its reading has finished; can be run again (an
    unchanged difference keeps its decision). Deterministic: no AI is used."""
    return await service.compare(shipment_id, version_no)


@router.get(
    COMPARISON,
    response_model=ChecklistComparisonRead,
    dependencies=READ,
    openapi_extra=screens("CUS-03"),
    summary="Get a customs checklist's comparison with our records",
)
async def get_customs_checklist_comparison(
    shipment_id: uuid.UUID,
    version_no: Annotated[int, Path(ge=1, le=9999)],
    service: ChecklistChecks,
) -> ChecklistComparisonRead:
    """The stored comparison (`compared_at` null and no findings while never compared)."""
    return await service.get(shipment_id, version_no)


@router.post(
    f"{JOB}/checklists/{{version_no}}/findings/{{finding_id}}/decision",
    response_model=ChecklistFindingRead,
    dependencies=WRITE,
    openapi_extra=screens("CUS-03"),
    summary="Decide a difference found on a customs checklist",
)
async def decide_customs_checklist_finding(
    shipment_id: uuid.UUID,
    version_no: Annotated[int, Path(ge=1, le=9999)],
    finding_id: uuid.UUID,
    body: FindingDecisionIn,
    response: Response,
    service: ChecklistChecks,
    if_match: Annotated[str | None, Header()] = None,
) -> ChecklistFindingRead:
    """Ask the broker to correct it, the broker is right, or not important. Only blocking and
    worth-a-check differences of a pending version; send `If-Match` from the finding's version."""
    finding = await service.decide(
        shipment_id, version_no, finding_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(finding.version)
    return finding


# --- end #647


# --- #648 shipping bill proposal (ADR 0720)
from app.api.deps.declaration_proposal import get_declaration_proposal_service  # noqa: E402
from app.schemas.declaration_proposal import (  # noqa: E402
    DeclarationProposalIn,
    DeclarationProposalRead,
)
from app.services.declaration_proposal_service import DeclarationProposalService  # noqa: E402

Proposals = Annotated[DeclarationProposalService, Depends(get_declaration_proposal_service)]


@router.post(
    "/customs-declarations/proposals",
    response_model=DeclarationProposalRead,
    # `update` lists only the fields to change: unset fields stay out of the response.
    response_model_exclude_unset=True,
    dependencies=WRITE,
    openapi_extra=screens("CUS-04"),
    summary="Propose the export declaration from its filed document",
)
async def propose_customs_declaration(
    body: DeclarationProposalIn, service: Proposals
) -> DeclarationProposalRead:
    """Maps the filed shipping bill's fields (read or typed) to the origin pack's export
    declaration: a `create` body for `POST /customs-declarations`, or, when the shipment already
    has one, an `update` with only the differing fields for `PATCH` (`If-Match` with
    `existing_version`). Each value names its field; `not_read` lists what is missing, `issues`
    what the pack would refuse, `mismatches` the differences from the invoice. Writes nothing and
    uses no AI."""
    return await service.propose(body.document_id)


# --- end #648


# ---------------------------------------------------------------- declarations (CUS-01/04/05)


@router.get(
    "/customs-declaration-types",
    response_model=list[DeclarationTypeRead],
    dependencies=READ,
    openapi_extra=screens("CUS-04", "CUS-05", "CUS-06"),
    summary="List customs declaration types and their fields",
)
async def list_customs_declaration_types(
    service: Declarations,
    country: CountryCode | None = None,
    direction: TradeDirection | None = None,
) -> list[DeclarationTypeRead]:
    """What the country pack asks for (default: the workspace's country): fields, line fields,
    number and office shapes, and the events customs records."""
    return await service.types(country, direction)


@router.get(
    "/customs-declarations",
    response_model=Page[DeclarationRead],
    dependencies=READ,
    openapi_extra=screens("CUS-01"),
    summary="List customs declarations",
)
async def list_customs_declarations(
    service: Declarations,
    type_: Annotated[str | None, Query(alias="type", max_length=32)] = None,
    status_: Annotated[CustomsDeclarationStatus | None, Query(alias="status")] = None,
    shipment_id: uuid.UUID | None = None,
    country: CountryCode | None = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[DeclarationRead]:
    """The register (shipping bills; later bills of entry and others), newest first."""
    return await service.list_declarations(
        type_code=type_.strip().upper() if type_ else None,
        status=status_,
        shipment_id=shipment_id,
        country=country,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/customs-declarations",
    response_model=DeclarationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=DECLARATION_SCREENS,
    summary="Record a customs declaration",
)
async def create_customs_declaration(
    body: DeclarationCreate,
    request: Request,
    response: Response,
    service: Declarations,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> DeclarationRead:
    """Validated by the country pack; refused with every issue listed (422
    `declaration_invalid`). With a number and date it is filed."""
    declaration = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=DeclarationRead,
    )
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.get(
    DECLARATION,
    response_model=DeclarationRead,
    dependencies=READ,
    openapi_extra=DECLARATION_SCREENS,
    summary="Get a customs declaration",
)
async def get_customs_declaration(
    customs_declaration_id: uuid.UUID, response: Response, service: Declarations
) -> DeclarationRead:
    declaration = await service.get(customs_declaration_id)
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.patch(
    DECLARATION,
    response_model=DeclarationRead,
    dependencies=WRITE,
    openapi_extra=DECLARATION_SCREENS,
    summary="Update a customs declaration",
)
async def update_customs_declaration(
    customs_declaration_id: uuid.UUID,
    body: DeclarationUpdate,
    response: Response,
    service: Declarations,
    if_match: Annotated[str | None, Header()] = None,
) -> DeclarationRead:
    """Only the fields sent change; `data` merges (a key sent as null is removed); `lines`
    replace all lines."""
    declaration = await service.update(
        customs_declaration_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.post(
    f"{DECLARATION}/events",
    response_model=DeclarationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("CUS-05"),
    summary="Record a customs event",
)
async def add_customs_declaration_event(
    customs_declaration_id: uuid.UUID,
    body: DeclarationEventIn,
    response: Response,
    service: Declarations,
) -> DeclarationRead:
    """What customs or the carrier did, by the pack's event kinds (IN: `leo`, `egm`, `ooc`,
    `amendment`). Clearance moves the shipment's regulatory track."""
    declaration = await service.add_event(customs_declaration_id, body)
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.post(
    f"{DECLARATION}/transitions",
    response_model=DeclarationRead,
    dependencies=WRITE,
    openapi_extra=DECLARATION_SCREENS,
    summary="Cancel a customs declaration",
)
async def transition_customs_declaration(
    customs_declaration_id: uuid.UUID,
    body: DeclarationTransitionIn,
    response: Response,
    service: Declarations,
    if_match: Annotated[str | None, Header()] = None,
) -> DeclarationRead:
    """`{to: cancelled, reason}`, before clearance only."""
    declaration = await service.transition(
        customs_declaration_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 440
