"""Rule packs, the required-documents preview and rule suggestions — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_rule_pack_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.rules_constants import RulePackStatus, RuleSuggestionStatus
from app.schemas.pagination import Page
from app.schemas.rule_pack import (
    RequiredDocumentsPreview,
    RequiredDocumentsPreviewRequest,
    RulePackCreate,
    RulePackDetail,
    RulePackPublish,
    RulePackRead,
    RulePackUpdate,
    RulePackVersionRead,
    RuleSuggestionAccept,
    RuleSuggestionCreate,
    RuleSuggestionRead,
    RuleSuggestionReject,
)
from app.services.idempotency_service import IdempotencyService
from app.services.rule_pack_service import RulePackService

router = APIRouter(tags=["rule packs"])

READ = [Depends(require(Permission.TRADE_READ))]
MANAGE = [Depends(require(Permission.SETTINGS_MANAGE))]
Service = Annotated[RulePackService, Depends(get_rule_pack_service)]


@router.get(
    "/rule-packs",
    response_model=Page[RulePackRead],
    dependencies=READ,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def list_rule_packs(
    service: Service,
    status_: Annotated[RulePackStatus | None, Query(alias="status")] = None,
    jurisdiction: Annotated[str | None, Query(max_length=10)] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[RulePackRead]:
    return await service.list_packs(
        status=status_, jurisdiction=jurisdiction, cursor=cursor, limit=limit
    )


@router.post(
    "/rule-packs",
    response_model=RulePackDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=MANAGE,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def create_rule_pack(
    body: RulePackCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> RulePackDetail:
    pack = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=RulePackDetail,
    )
    response.headers["ETag"] = etag_for(pack.version)
    return pack


@router.post(
    "/rule-packs/install-starter",
    response_model=list[RulePackDetail],
    dependencies=MANAGE,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def install_starter_rule_packs(service: Service) -> list[RulePackDetail]:
    return await service.install_starter()


@router.get(
    "/rule-packs/{rule_pack_id}",
    response_model=RulePackDetail,
    dependencies=READ,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def get_rule_pack(
    rule_pack_id: uuid.UUID, response: Response, service: Service
) -> RulePackDetail:
    pack = await service.get(rule_pack_id)
    response.headers["ETag"] = etag_for(pack.version)
    return pack


@router.put(
    "/rule-packs/{rule_pack_id}",
    response_model=RulePackDetail,
    dependencies=MANAGE,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def update_rule_pack(
    rule_pack_id: uuid.UUID,
    body: RulePackUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> RulePackDetail:
    pack = await service.update(rule_pack_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(pack.version)
    return pack


@router.post(
    "/rule-packs/{rule_pack_id}/publish",
    response_model=RulePackDetail,
    dependencies=MANAGE,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def publish_rule_pack(
    rule_pack_id: uuid.UUID,
    response: Response,
    service: Service,
    body: Annotated[RulePackPublish | None, Body()] = None,
    if_match: Annotated[str | None, Header()] = None,
) -> RulePackDetail:
    pack = await service.publish(
        rule_pack_id, expected_version=parse_if_match(if_match), notes=body.notes if body else None
    )
    response.headers["ETag"] = etag_for(pack.version)
    return pack


@router.delete(
    "/rule-packs/{rule_pack_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MANAGE,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def archive_rule_pack(
    rule_pack_id: uuid.UUID, service: Service, if_match: Annotated[str | None, Header()] = None
) -> None:
    await service.archive(rule_pack_id, expected_version=parse_if_match(if_match))


@router.post(
    "/rule-packs/{rule_pack_id}/restore",
    response_model=RulePackDetail,
    dependencies=MANAGE,
    summary="Restore an archived rule pack",
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def restore_rule_pack(
    rule_pack_id: uuid.UUID, response: Response, service: Service
) -> RulePackDetail:
    pack = await service.restore(rule_pack_id)
    response.headers["ETag"] = etag_for(pack.version)
    return pack


@router.get(
    "/rule-packs/{rule_pack_id}/versions",
    response_model=list[RulePackVersionRead],
    dependencies=READ,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def list_rule_pack_versions(
    rule_pack_id: uuid.UUID, service: Service
) -> list[RulePackVersionRead]:
    return await service.versions(rule_pack_id)


@router.get(
    "/rule-packs/{rule_pack_id}/versions/{version_no}",
    response_model=RulePackVersionRead,
    dependencies=READ,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def get_rule_pack_version(
    rule_pack_id: uuid.UUID, version_no: int, service: Service
) -> RulePackVersionRead:
    return await service.version(rule_pack_id, version_no)


# ---------------------------------------------------------------- required documents


@router.post(
    "/required-documents/preview",
    response_model=RequiredDocumentsPreview,
    dependencies=READ,
    openapi_extra=screens("ONB-06", "SET-12"),
)
async def preview_required_documents(
    body: RequiredDocumentsPreviewRequest, service: Service
) -> RequiredDocumentsPreview:
    return await service.preview(body.facts)


# ---------------------------------------------------------------- rule suggestions


@router.get(
    "/rule-suggestions",
    response_model=Page[RuleSuggestionRead],
    dependencies=READ,
    openapi_extra=screens("AI-08"),
)
async def list_rule_suggestions(
    service: Service,
    status_: Annotated[RuleSuggestionStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[RuleSuggestionRead]:
    return await service.list_suggestions(status=status_, cursor=cursor, limit=limit)


@router.post(
    "/rule-suggestions",
    response_model=RuleSuggestionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=MANAGE,
    openapi_extra=screens("AI-08"),
)
async def create_rule_suggestion(
    body: RuleSuggestionCreate, service: Service
) -> RuleSuggestionRead:
    return await service.create_suggestion(body)


@router.get(
    "/rule-suggestions/{rule_suggestion_id}",
    response_model=RuleSuggestionRead,
    dependencies=READ,
    openapi_extra=screens("AI-08"),
)
async def get_rule_suggestion(
    rule_suggestion_id: uuid.UUID, service: Service
) -> RuleSuggestionRead:
    return await service.get_suggestion(rule_suggestion_id)


@router.post(
    "/rule-suggestions/{rule_suggestion_id}/accept",
    response_model=RuleSuggestionRead,
    dependencies=MANAGE,
    openapi_extra=screens("AI-08"),
)
async def accept_rule_suggestion(
    rule_suggestion_id: uuid.UUID, body: RuleSuggestionAccept, service: Service
) -> RuleSuggestionRead:
    return await service.accept_suggestion(rule_suggestion_id, body)


@router.post(
    "/rule-suggestions/{rule_suggestion_id}/reject",
    response_model=RuleSuggestionRead,
    dependencies=MANAGE,
    openapi_extra=screens("AI-08"),
)
async def reject_rule_suggestion(
    rule_suggestion_id: uuid.UUID, body: RuleSuggestionReject, service: Service
) -> RuleSuggestionRead:
    return await service.reject_suggestion(rule_suggestion_id, body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 410
