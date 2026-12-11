"""Duty and tax on an import declaration (#93, BM-114, CUS-07): the stored result of the pack's
levy formula, and the person's override of one levy amount.

Amounts are in the declaration's base currency, 4 decimals. A levy `rate` is a percentage
(7.5 = 7.5 %), as the pack states it. `DeclarationDutiesResult` is the ticket's
`DutyComputeResult` (the contract of the duty endpoints), named apart from the #78 shapes in `app.schemas.import_side`, which
`tests/schemas/test_import_side.py` keeps out of the served schema.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.packs.facts import FactStatus
from app.schemas.common import CurrencyCode, Decimal4, StrictModel
from app.schemas.import_side import LevyRate
from app.schemas.money import MoneyOrZero, Reason

_DECLARATION = "0193a7c2-6f00-7000-8000-0000000000d1"
_LINE = "0193a7c2-6f00-7000-8000-0000000000c0"


class DeclarationDutyLine(BaseModel):
    """One levy on one declaration line. `rate` is a percentage of `base_amount`; null for an
    amount a person entered. `source` is `pack` (computed) or `entered`. (The #78 read of the same
    row types `source` as the enum shared with buying, whose schema name collides in OpenAPI.)"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    declaration_line_id: uuid.UUID
    levy_code: str
    levy_name: str
    position: int
    base_amount: Decimal4
    rate: LevyRate | None
    amount: Decimal4
    currency: CurrencyCode
    recoverable: bool | None
    source: Literal["pack", "entered"]
    fact_status: FactStatus | None
    created_at: datetime
    updated_at: datetime


class LineDuties(BaseModel):
    """One declaration line: its customs value on the pack's basis and its levies, in order.
    `customs_value` is null when the declaration can no longer state it (a missing addition)."""

    line_id: uuid.UUID
    line_no: int
    customs_value: Decimal4 | None
    duties: list[DeclarationDutyLine]


class LevyTotal(BaseModel):
    """One levy summed over the lines. `recoverable` null: the pack doesn't say."""

    levy_code: str
    amount: Decimal4
    recoverable: bool | None


class DeclarationDutiesResult(BaseModel):
    """`duty_payable` sums every levy; `recoverable_tax` the part the pack marks creditable as
    input tax (a levy it doesn't say about is not counted, and is cost in landed cost)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "declaration_id": _DECLARATION,
                    "currency": "INR",
                    "basis": "CIF",
                    "value_total": "1000000.0000",
                    "lines": [
                        {
                            "line_id": _LINE,
                            "line_no": 1,
                            "customs_value": "1000000.0000",
                            "duties": [],
                        }
                    ],
                    "totals": [
                        {"levy_code": "BCD", "amount": "75000.0000", "recoverable": False},
                        {"levy_code": "SWS", "amount": "7500.0000", "recoverable": False},
                        {"levy_code": "IGST", "amount": "194850.0000", "recoverable": True},
                    ],
                    "duty_payable": "277350.0000",
                    "recoverable_tax": "194850.0000",
                    "fact_status": "verified",
                }
            ]
        }
    )

    declaration_id: uuid.UUID
    currency: CurrencyCode
    basis: str | None
    value_total: Decimal4
    lines: list[LineDuties]
    totals: list[LevyTotal]
    duty_payable: Decimal4
    recoverable_tax: Decimal4
    # The weakest provenance among the pack facts used: `to_verify` if any is.
    fact_status: FactStatus | None


class DutyOverride(StrictModel):
    """A person's amount for one levy on one line (an exemption, a licence debit): it replaces
    the computed amount and survives a recompute."""

    amount: MoneyOrZero
    reason: Reason
