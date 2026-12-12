"""Document checks: check rules, check runs and discrepancies — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, Header, Query, Response

from app.api.deps import get_check_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.rules_constants import DiscrepancyStatus, Severity
from app.schemas.check import (
    CheckRuleRead,
    CheckRuleUpdate,
    CheckRunRead,
    CheckRunRequest,
    DiscrepancyDecision,
    DiscrepancyRead,
)
from app.schemas.pagination import Page
from app.services.check_service import CheckService

router = APIRouter(tags=["document checks"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
MANAGE = [Depends(require(Permission.SETTINGS_MANAGE))]
Service = Annotated[CheckService, Depends(get_check_service)]


@router.post(
    "/check-runs",
    response_model=CheckRunRead,
    dependencies=WRITE,
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def create_check_run(body: CheckRunRequest, service: Service) -> CheckRunRead:
    return await service.run(body)


@router.get(
    "/check-runs/{check_run_id}",
    response_model=CheckRunRead,
    dependencies=READ,
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def get_check_run(check_run_id: uuid.UUID, service: Service) -> CheckRunRead:
    return await service.get_run(check_run_id)


@router.get(
    "/check-rules",
    response_model=list[CheckRuleRead],
    dependencies=READ,
    openapi_extra=screens("SET-12"),
)
async def list_check_rules(service: Service) -> list[CheckRuleRead]:
    return await service.list_rules()


@router.post(
    "/check-rules/install-starter",
    response_model=list[CheckRuleRead],
    dependencies=MANAGE,
    openapi_extra=screens("SET-12"),
)
async def install_starter_check_rules(service: Service) -> list[CheckRuleRead]:
    return await service.install_starter()


@router.patch(
    "/check-rules/{check_rule_id}",
    response_model=CheckRuleRead,
    dependencies=MANAGE,
    openapi_extra=screens("SET-12"),
)
async def update_check_rule(
    check_rule_id: uuid.UUID,
    body: CheckRuleUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> CheckRuleRead:
    rule = await service.update_rule(check_rule_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(rule.version)
    return rule


@router.get(
    "/discrepancies",
    response_model=Page[DiscrepancyRead],
    dependencies=READ,
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def list_discrepancies(
    service: Service,
    shipment_id: uuid.UUID | None = None,
    status_: Annotated[list[DiscrepancyStatus] | None, Query(alias="status")] = None,
    severity: Severity | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[DiscrepancyRead]:
    return await service.list_discrepancies(
        shipment_id=shipment_id,
        statuses=[s.value for s in status_ or []],
        severity=severity,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/discrepancies/{discrepancy_id}",
    response_model=DiscrepancyRead,
    dependencies=READ,
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def get_discrepancy(discrepancy_id: uuid.UUID, service: Service) -> DiscrepancyRead:
    return await service.get_discrepancy(discrepancy_id)


@router.post(
    "/discrepancies/{discrepancy_id}/accept",
    response_model=DiscrepancyRead,
    dependencies=WRITE,
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def accept_discrepancy(
    discrepancy_id: uuid.UUID,
    service: Service,
    body: Annotated[DiscrepancyDecision | None, Body()] = None,
) -> DiscrepancyRead:
    return await service.accept(discrepancy_id, body or DiscrepancyDecision())


@router.post(
    "/discrepancies/{discrepancy_id}/dismiss",
    response_model=DiscrepancyRead,
    dependencies=WRITE,
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def dismiss_discrepancy(
    discrepancy_id: uuid.UUID,
    service: Service,
    body: Annotated[DiscrepancyDecision | None, Body()] = None,
) -> DiscrepancyRead:
    return await service.dismiss(discrepancy_id, body or DiscrepancyDecision())


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 420
