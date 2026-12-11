"""Bank statements as records (#258, ADR 0374, RCP-02) — thin.

Every uploaded statement is kept with all its lines. Reads need `finance:read`, writes
`finance:write`; suggesting and confirming a match also need the cost visibility payments out need
(403 `costs_hidden`). Record only: no money moves.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import require
from app.api.deps.bank_statements import get_bank_statement_service
from app.api.screens import screens
from app.core.bank_statement_constants import MAX_INLINE_LINES, StatementStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.bank_statement import (
    BankStatementDetail,
    BankStatementRead,
    LineActionResult,
    LineIgnore,
    LineMatch,
    LineUnmatch,
    MatchSuggestionList,
)
from app.schemas.pagination import Page
from app.services.bank_statement_service import BankStatementService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("RCP-02")

IfMatch = Annotated[str | None, Header()]
Service = Annotated[BankStatementService, Depends(get_bank_statement_service)]

router = APIRouter(prefix="/bank-statements", tags=["bank-statements"])


@router.get(
    "",
    response_model=Page[BankStatementRead],
    dependencies=READ,
    summary="Bank statements with their reconciliation status",
    openapi_extra=SCREENS,
)
async def list_bank_statements(
    service: Service,
    bank_account_id: uuid.UUID | None = None,
    status: Annotated[list[StatementStatus] | None, Query(description="Repeatable")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[BankStatementRead]:
    return await service.list(
        bank_account_id=bank_account_id, statuses=status, cursor=cursor, limit=limit
    )


@router.get(
    "/{statement_id}",
    response_model=BankStatementDetail,
    dependencies=READ,
    summary="A bank statement with its lines",
    openapi_extra=SCREENS,
)
async def get_bank_statement(
    statement_id: uuid.UUID,
    response: Response,
    service: Service,
    line_cursor: str | None = None,
    line_limit: Annotated[int | None, Query(ge=1, le=MAX_INLINE_LINES)] = None,
) -> BankStatementDetail:
    result = await service.get(statement_id, line_cursor=line_cursor, line_limit=line_limit)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "/{statement_id}/lines/{line_id}/suggestions",
    response_model=MatchSuggestionList,
    dependencies=READ,
    summary="Recorded payments out that may match a debit line",
    openapi_extra=SCREENS,
)
async def suggest_bank_statement_line_matches(
    statement_id: uuid.UUID, line_id: uuid.UUID, service: Service
) -> MatchSuggestionList:
    return await service.suggestions(statement_id, line_id)


@router.post(
    "/{statement_id}/lines/{line_id}/match",
    response_model=LineActionResult,
    dependencies=WRITE,
    summary="Confirm a debit line against a recorded payment out",
    openapi_extra=SCREENS,
)
async def match_bank_statement_line(
    statement_id: uuid.UUID,
    line_id: uuid.UUID,
    body: LineMatch,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LineActionResult:
    result = await service.match(
        statement_id, line_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.statement.version)
    return result


@router.post(
    "/{statement_id}/lines/{line_id}/ignore",
    response_model=LineActionResult,
    dependencies=WRITE,
    summary="Mark a line as not a payment (a transfer, a fee) with a reason",
    openapi_extra=SCREENS,
)
async def ignore_bank_statement_line(
    statement_id: uuid.UUID,
    line_id: uuid.UUID,
    body: LineIgnore,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LineActionResult:
    result = await service.ignore(
        statement_id, line_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.statement.version)
    return result


@router.post(
    "/{statement_id}/lines/{line_id}/unmatch",
    response_model=LineActionResult,
    dependencies=WRITE,
    summary="Undo a match or an ignore; the statement is open again",
    openapi_extra=SCREENS,
)
async def unmatch_bank_statement_line(
    statement_id: uuid.UUID,
    line_id: uuid.UUID,
    body: LineUnmatch,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LineActionResult:
    result = await service.unmatch(
        statement_id, line_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.statement.version)
    return result


def _optional_version(header: str | None) -> int | None:
    """Ignore and unmatch check the statement's version only when the client sends it."""
    return parse_if_match(header) if header is not None else None
