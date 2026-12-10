"""Shipment documents built from the shipment (C2): the packing list (SHP-11), VGM per container
(SHP-12) and transport documents (SHP-14). Thin: every write is a shipment proposal; the packing
list and VGM documents are drafted through the document engine (compose), never a PDF endpoint.
Responses carry the shipment's `ETag`; writes check `If-Match` when sent (ADR 0021)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_packing_list_reader,
    get_packing_list_service,
    get_shipment_service,
    get_shipping_instructions_service,
    get_transport_document_service,
    get_vgm_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.messaging import OutboundMessageRead
from app.schemas.shipment_execution import (
    PackingListFinalized,
    PackingListRead,
    PackingListWrite,
    ShippingInstructionsSend,
    TransportDocumentCreate,
    TransportDocumentIssue,
    TransportDocumentRead,
    TransportDocumentRelease,
    TransportDocumentUpdate,
    VgmDeclarationResult,
    VgmDeclare,
)
from app.services.idempotency_service import IdempotencyService
from app.services.packing_list_service import PackingListService
from app.services.shipment_service import ShipmentService
from app.services.shipping_instructions_service import ShippingInstructionsService
from app.services.transport_document_service import TransportDocumentService
from app.services.vgm_service import VgmService

router = APIRouter(prefix="/shipments", tags=["shipment documents"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
# Sending is deciding (as `POST /messages`, ADR 0096); writing to the shipment is checked too.
SEND = [Depends(require(Permission.TRADE_WRITE)), Depends(require(Permission.APPROVALS_DECIDE))]

IfMatch = Annotated[str | None, Header()]
IdempotencyKey = Annotated[str | None, Header()]
Idempotency = Annotated[IdempotencyService, Depends(get_idempotency_service)]
Shipments = Annotated[ShipmentService, Depends(get_shipment_service)]
Transport = Annotated[TransportDocumentService, Depends(get_transport_document_service)]


def _optional_version(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match is not None else None


# ---------------------------------------------------------------- packing list (SHP-11)


@router.get(
    "/{shipment_id}/packing-list",
    response_model=PackingListRead,
    dependencies=READ,
    summary="The packing list being built",
    description=(
        "Package ranges with derived totals (kg, m³), declared totals and the consistency"
        " checks against the cargo lines and container contents (ADR 0092). An empty draft until"
        " it is first saved."
    ),
    openapi_extra=screens("SHP-11"),
)
async def get_packing_list(
    shipment_id: uuid.UUID,
    response: Response,
    service: Annotated[PackingListService, Depends(get_packing_list_reader)],
    shipments: Shipments,
) -> PackingListRead:
    packing_list = await service.get(shipment_id)
    response.headers["ETag"] = etag_for(await shipments.version(shipment_id))
    return packing_list


@router.put(
    "/{shipment_id}/packing-list",
    response_model=PackingListRead,
    dependencies=WRITE,
    summary="Save the packing list",
    description=(
        "Replaces the packages and header. Package numbers can't overlap; a final list needs"
        " `revision_reason` and goes back to draft."
    ),
    openapi_extra=screens("SHP-11"),
)
async def save_packing_list(
    shipment_id: uuid.UUID,
    body: PackingListWrite,
    response: Response,
    service: Annotated[PackingListService, Depends(get_packing_list_reader)],
    if_match: IfMatch = None,
) -> PackingListRead:
    packing_list, version = await service.save(
        shipment_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return packing_list


@router.post(
    "/{shipment_id}/packing-list/finalize",
    response_model=PackingListFinalized,
    dependencies=WRITE,
    summary="Finalize the packing list (drafts the PL document)",
    description=(
        "Refused (409 `packing_list_inconsistent`, with the blocking checks) while the packages"
        " disagree with the cargo lines or container contents. Drafts the packing list document"
        " through the document engine; it waits for finalize in Approvals like every generated"
        " document."
    ),
    openapi_extra=screens("SHP-11"),
)
async def finalize_packing_list(
    shipment_id: uuid.UUID,
    response: Response,
    service: Annotated[PackingListService, Depends(get_packing_list_service)],
    if_match: IfMatch = None,
) -> PackingListFinalized:
    result, version = await service.finalize(
        shipment_id, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return result


# ---------------------------------------------------------------- VGM (SHP-12)


@router.post(
    "/{shipment_id}/containers/{container_id}/vgm",
    response_model=VgmDeclarationResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Declare a container's verified gross mass",
    description=(
        "SOLAS VI/2 method 1 (weighed packed container) or method 2 (packages, packing and"
        " securing material plus tare). Validated (above tare, within the CSC plate's maximum),"
        " recorded on the container and drafted as the container's VGM declaration document"
        " through the document engine (ADR 0091). Every container's VGM sent records"
        " VGM_SUBMITTED."
    ),
    openapi_extra=screens("SHP-12"),
)
async def declare_vgm(
    shipment_id: uuid.UUID,
    container_id: uuid.UUID,
    body: VgmDeclare,
    request: Request,
    response: Response,
    service: Annotated[VgmService, Depends(get_vgm_service)],
    shipments: Shipments,
    idempotency: Idempotency,
    idempotency_key: IdempotencyKey = None,
    if_match: IfMatch = None,
) -> VgmDeclarationResult:
    version: list[int] = []

    async def call() -> VgmDeclarationResult:
        result, v = await service.declare(
            shipment_id, container_id, body, expected_version=_optional_version(if_match)
        )
        version.append(v)
        return result

    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=call,
        model=VgmDeclarationResult,
    )
    response.headers["ETag"] = etag_for(
        version[0] if version else await shipments.version(shipment_id)
    )
    return result


# ---------------------------------------------------------------- shipping instructions (SHP-13)


@router.post(
    "/{shipment_id}/send-shipping-instructions",
    response_model=OutboundMessageRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=SEND,
    summary="Send the shipping instructions to the forwarder",
    description=(
        "A message from the shipment (`POST /messages`): to the shipment's forwarder (else the"
        " booking's) and its contact from master data, with the current SI document attached"
        " (draft it with `POST /documents/generate {type: SI}`). It goes through the outbox with"
        " its undo window; the person's send is the approval."
    ),
    openapi_extra=screens("SHP-13"),
)
async def send_shipping_instructions(
    shipment_id: uuid.UUID,
    body: ShippingInstructionsSend,
    request: Request,
    service: Annotated[ShippingInstructionsService, Depends(get_shipping_instructions_service)],
    idempotency: Idempotency,
    idempotency_key: IdempotencyKey = None,
) -> OutboundMessageRead:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.send(shipment_id, body),
        model=OutboundMessageRead,
    )


# ---------------------------------------------------------------- transport documents (SHP-14)


@router.get(
    "/{shipment_id}/transport-documents",
    response_model=list[TransportDocumentRead],
    dependencies=READ,
    summary="Transport documents (BL, AWB, CMR, CIM)",
    openapi_extra=screens("SHP-14"),
)
async def list_transport_documents(
    shipment_id: uuid.UUID, service: Transport
) -> list[TransportDocumentRead]:
    return await service.list(shipment_id)


@router.post(
    "/{shipment_id}/transport-documents",
    response_model=TransportDocumentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a transport document draft",
    openapi_extra=screens("SHP-14"),
)
async def create_transport_document(
    shipment_id: uuid.UUID,
    body: TransportDocumentCreate,
    request: Request,
    response: Response,
    service: Transport,
    shipments: Shipments,
    idempotency: Idempotency,
    idempotency_key: IdempotencyKey = None,
    if_match: IfMatch = None,
) -> TransportDocumentRead:
    version: list[int] = []

    async def call() -> TransportDocumentRead:
        result, v = await service.record(
            shipment_id, body, expected_version=_optional_version(if_match)
        )
        version.append(v)
        return result

    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=call,
        model=TransportDocumentRead,
    )
    response.headers["ETag"] = etag_for(
        version[0] if version else await shipments.version(shipment_id)
    )
    return result


@router.get(
    "/{shipment_id}/transport-documents/{transport_document_id}",
    response_model=TransportDocumentRead,
    dependencies=READ,
    openapi_extra=screens("SHP-14"),
)
async def get_transport_document(
    shipment_id: uuid.UUID, transport_document_id: uuid.UUID, service: Transport
) -> TransportDocumentRead:
    return await service.get(shipment_id, transport_document_id)


@router.patch(
    "/{shipment_id}/transport-documents/{transport_document_id}",
    response_model=TransportDocumentRead,
    dependencies=WRITE,
    summary="Correct a transport document",
    description=(
        "A change to what the carrier prints after the draft was approved needs approving"
        " again; once issued only the notes and the issued copy can change."
    ),
    openapi_extra=screens("SHP-14"),
)
async def update_transport_document(
    shipment_id: uuid.UUID,
    transport_document_id: uuid.UUID,
    body: TransportDocumentUpdate,
    response: Response,
    service: Transport,
    if_match: IfMatch = None,
) -> TransportDocumentRead:
    result, version = await service.update(
        shipment_id, transport_document_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return result


@router.post(
    "/{shipment_id}/transport-documents/{transport_document_id}/approve-draft",
    response_model=TransportDocumentRead,
    dependencies=WRITE,
    summary="Approve the transport document draft",
    openapi_extra=screens("SHP-14"),
)
async def approve_transport_document_draft(
    shipment_id: uuid.UUID,
    transport_document_id: uuid.UUID,
    response: Response,
    service: Transport,
    if_match: IfMatch = None,
) -> TransportDocumentRead:
    result, version = await service.approve_draft(
        shipment_id, transport_document_id, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return result


@router.post(
    "/{shipment_id}/transport-documents/{transport_document_id}/issue",
    response_model=TransportDocumentRead,
    dependencies=WRITE,
    summary="Record that the carrier issued it",
    openapi_extra=screens("SHP-14"),
)
async def issue_transport_document(
    shipment_id: uuid.UUID,
    transport_document_id: uuid.UUID,
    body: TransportDocumentIssue,
    response: Response,
    service: Transport,
    if_match: IfMatch = None,
) -> TransportDocumentRead:
    result, version = await service.issue(
        shipment_id, transport_document_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return result


@router.post(
    "/{shipment_id}/transport-documents/{transport_document_id}/release",
    response_model=TransportDocumentRead,
    dependencies=WRITE,
    summary="Record its release (originals couriered, telex release …)",
    openapi_extra=screens("SHP-14"),
)
async def release_transport_document(
    shipment_id: uuid.UUID,
    transport_document_id: uuid.UUID,
    body: TransportDocumentRelease,
    response: Response,
    service: Transport,
    if_match: IfMatch = None,
) -> TransportDocumentRead:
    result, version = await service.release(
        shipment_id, transport_document_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 330
