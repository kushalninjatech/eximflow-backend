"""Duty and tax on an import declaration (#93, BM-114, CUS-07) — thin.

The pack's levy formula applied to the declaration's lines, stored as duty lines. Reads need
`trade:read`, writes `trade:write` and the declaration's `If-Match`. Nothing is filed with customs.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import require
from app.api.deps.import_duties import get_duty_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.import_duties import DeclarationDutiesResult, DutyOverride
from app.services.import_side.duty_service import DutyService

router = APIRouter(tags=["customs"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Duties = Annotated[DutyService, Depends(get_duty_service)]
DUTIES = "/customs-declarations/{customs_declaration_id}/duties"
SCREENS = screens("CUS-07")


@router.post(
    f"{DUTIES}/compute",
    response_model=DeclarationDutiesResult,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Compute an import declaration's duties and taxes",
    operation_id="compute_declaration_duties",
)
async def compute_declaration_duties(
    customs_declaration_id: uuid.UUID,
    response: Response,
    service: Duties,
    if_match: Annotated[str | None, Header()] = None,
) -> DeclarationDutiesResult:
    """Customs value per line on the pack's basis, then every levy in the pack's order. Amounts a
    person entered stay; the computed ones are replaced. 422 `customs_value_rule_missing`,
    `customs_value_addition_missing`, `levy_rate_missing`; 409 `declaration_not_import`,
    `declaration_locked`."""
    result, version = await service.compute(
        customs_declaration_id, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(version)
    return result


@router.get(
    DUTIES,
    response_model=DeclarationDutiesResult,
    dependencies=READ,
    openapi_extra=SCREENS,
    summary="Get an import declaration's stored duties and taxes",
)
async def get_declaration_duties(
    customs_declaration_id: uuid.UUID, response: Response, service: Duties
) -> DeclarationDutiesResult:
    result, version = await service.get(customs_declaration_id)
    response.headers["ETag"] = etag_for(version)
    return result


@router.put(
    f"{DUTIES}/{{line_id}}/{{levy_code}}",
    response_model=DeclarationDutiesResult,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Set one levy's amount on a declaration line (an exemption or licence debit)",
)
async def override_declaration_duty(
    customs_declaration_id: uuid.UUID,
    line_id: uuid.UUID,
    levy_code: str,
    body: DutyOverride,
    response: Response,
    service: Duties,
    if_match: Annotated[str | None, Header()] = None,
) -> DeclarationDutiesResult:
    """The amount replaces the computed one, with the reason kept in the audit trail, and
    survives a recompute."""
    result, version = await service.override(
        customs_declaration_id,
        line_id,
        levy_code,
        body,
        expected_version=parse_if_match(if_match),
    )
    response.headers["ETag"] = etag_for(version)
    return result
