"""Statement column rules per company bank account (RCP-02, SET-04, #266).

A rule saved on an account says how its bank writes the CSV export (columns, date format,
decimal separator); `POST /payments/statements` with that `bank_account_id` then reads the file
by the rule instead of guessing the header. Writes take `If-Match` and answer with an `ETag`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Response, UploadFile, status
from pydantic import ValidationError

from app.api.deps import get_bank_account_service, require
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.config import get_settings
from app.core.copy.statement_rules import STATEMENT_RULES
from app.core.exceptions import UnprocessableError
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.company import CompanyBankAccountRead
from app.schemas.statement_rule import StatementCsvRule, StatementRulePreview
from app.services.bank_account_service import BankAccountService

router = APIRouter()

SCREENS = screens("RCP-02", "SET-04")
FINANCE_WRITE = [Depends(require(Permission.FINANCE_WRITE))]


@router.put(
    "/bank-accounts/{bank_account_id}/statement-rule",
    openapi_extra=SCREENS,
    response_model=CompanyBankAccountRead,
    dependencies=FINANCE_WRITE,
    tags=["bank-accounts"],
    summary="Save a statement column rule on a company bank account",
    operation_id="set_bank_account_statement_rule",
)
async def set_statement_rule(
    bank_account_id: uuid.UUID,
    body: StatementCsvRule,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> CompanyBankAccountRead:
    """Which column is the date, the amount (or credit and debit), the payer and the reference,
    the date format and the decimal separator. 422 `statement_rule_invalid` unless exactly one of
    `amount_column` or the `credit_column` + `debit_column` pair is named."""
    account = await service.set_statement_rule(
        bank_account_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.delete(
    "/bank-accounts/{bank_account_id}/statement-rule",
    openapi_extra=SCREENS,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=FINANCE_WRITE,
    tags=["bank-accounts"],
    summary="Remove a statement column rule from a company bank account",
    operation_id="delete_bank_account_statement_rule",
)
async def delete_statement_rule(
    bank_account_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> None:
    """Imports for the account go back to guessing the columns from the header."""
    await service.clear_statement_rule(bank_account_id, expected_version=parse_if_match(if_match))


@router.post(
    "/bank-accounts/{bank_account_id}/statement-rule/preview",
    openapi_extra=SCREENS,
    response_model=StatementRulePreview,
    dependencies=FINANCE_WRITE,
    tags=["bank-accounts"],
    summary="Preview a statement column rule on a CSV file",
    operation_id="preview_bank_account_statement_rule",
)
async def preview_statement_rule(
    bank_account_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    rule: Annotated[str | None, Form()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> StatementRulePreview:
    """The first 20 lines the rule reads from the file, and what it could not read. `rule` is a
    JSON column rule to test before saving it; without it the saved rule is used. Nothing is
    saved or imported. 422 `statement_rule_columns` lists the columns the file lacks."""
    parsed: StatementCsvRule | None = None
    if rule:
        try:
            parsed = StatementCsvRule.model_validate_json(rule)
        except ValidationError as err:
            raise UnprocessableError(
                STATEMENT_RULES["statement_rule_invalid"].format(
                    reason=STATEMENT_RULES["reason_bad_json"].format(detail=_first(err))
                ),
                details={"code": "statement_rule_invalid", "reason": "reason_bad_json"},
            ) from err
    data = await read_capped(file, get_settings().statement_max_bytes)
    return await service.preview_statement_rule(bank_account_id, data, rule=parsed)


def _first(err: ValidationError) -> str:
    first = err.errors()[0]
    where = ".".join(str(p) for p in first["loc"])
    return f"{where}: {first['msg']}" if where else str(first["msg"])
