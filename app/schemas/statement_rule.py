"""Statement column rule of a company bank account (#266): how the bank writes its CSV export.

The combination checks (exactly one of `amount_column` or the credit/debit pair) live in
`app.services.payments.csv_rules.validate_rule` so a bad rule answers `statement_rule_invalid`,
not a generic schema error.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

DateFormat = Literal["DD/MM/YYYY", "YYYY-MM-DD", "MM/DD/YYYY", "DD.MM.YYYY"]
ColumnName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class StatementCsvRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_column: ColumnName
    date_format: DateFormat
    # Either one signed amount column ...
    amount_column: ColumnName | None = None
    # ... or a credit and a debit column.
    credit_column: ColumnName | None = None
    debit_column: ColumnName | None = None
    # With `amount_column`: whether a positive amount is a credit or a debit.
    sign: Literal["credit_positive", "debit_positive"] = "credit_positive"
    counterparty_column: ColumnName | None = None
    reference_columns: list[ColumnName] = Field(default_factory=list, max_length=5)
    currency_column: ColumnName | None = None
    decimal_separator: Literal[".", ","] = "."
    # Rows above the header row to ignore (bank preamble).
    skip_rows: int = Field(default=0, ge=0, le=100)


class StatementRulePreviewLine(BaseModel):
    line_no: int
    direction: Literal["credit", "debit"]
    value_date: date
    amount: Decimal
    currency: str
    counterparty: str | None
    reference: str | None
    description: str | None


class StatementRulePreviewIssue(BaseModel):
    line_no: int
    code: str
    detail: str


class StatementRulePreview(BaseModel):
    lines: list[StatementRulePreviewLine]
    issues: list[StatementRulePreviewIssue]
    # `issues` holds at most 100; `issue_count` is how many the file has.
    issue_count: int = 0
    issues_truncated: bool = False
