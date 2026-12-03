"""Duty-credit scrips (ADR 0377, INC-03): field names match the frontend's `Scrip`, `ScripCreate`,
`ScripUtilise` and `ScripTransfer`.

Amounts are strings with 4 decimals in the scrip's currency (`Decimal4`). Whether the programme
pays in scrips, the currency, the dates and the linked claims are checked by the service, which
answers with the codes ADR 0377 lists.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

# Re-exported for the endpoints (which never import models).
from app.models.scrip import ScripMovementKind as ScripMovementKind
from app.models.scrip import ScripStatus as ScripStatus
from app.schemas.common import CurrencyCode, Decimal4, StrictModel
from app.schemas.money import Money, MoneyOrZero, Notes, Reason

ScripNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
ProgrammeCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=48)
]
DeclarationRef = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
Counterparty = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


class ScripCreate(StrictModel):
    # The authority's scrip number (unique per programme in the workspace).
    number: ScripNumber
    # A programme of the workspace's country pack that pays in scrips (RODTEP, ROSCTL).
    programme_code: ProgrammeCode
    currency: CurrencyCode
    face_value: Money
    # The day the scrip was created (validity counts from it).
    issued_on: date
    # Defaults to `issued_on` + the pack's validity.
    expires_on: date | None = None
    # Credited claims of the same programme it came from.
    incentive_ids: Annotated[list[uuid.UUID], Field(max_length=200)] = Field(default_factory=list)
    notes: Notes | None = None


class ScripUpdate(StrictModel):
    """PATCH: only the fields sent change; a new expiry date needs its reason (an authority's
    extension, a correction), kept in the scrip's history."""

    notes: Notes | None = None
    expires_on: date | None = None
    expiry_reason: Reason | None = None

    @model_validator(mode="after")
    def _expiry_has_a_reason(self) -> ScripUpdate:
        sent = self.model_fields_set
        if "expires_on" in sent and self.expires_on is None:
            raise ValueError("A scrip always has an expiry date.")
        if "expires_on" in sent and not self.expiry_reason:
            raise ValueError("Say why the expiry date changes (expiry_reason).")
        if "expiry_reason" in sent and "expires_on" not in sent:
            raise ValueError("expiry_reason goes with a new expires_on.")
        return self


class ScripUtilise(StrictModel):
    amount: Money
    # The bill of entry (or other import declaration) number the duty was paid on.
    reference: DeclarationRef
    # Defaults to today.
    on: date | None = None
    # The declaration in customs, when it is recorded there.
    customs_declaration_id: uuid.UUID | None = None


class ScripTransfer(StrictModel):
    amount: Money
    # Who bought the scrip.
    counterparty: Counterparty
    # What they paid, in the scrip's currency (scrips sell at a discount).
    price: MoneyOrZero
    # Defaults to today.
    on: date | None = None


class ScripMovementRead(BaseModel):
    id: uuid.UUID
    kind: ScripMovementKind
    kind_label: str
    amount: Decimal4
    on: date
    reference: str | None
    customs_declaration_id: uuid.UUID | None
    counterparty: str | None
    price: Decimal4 | None
    # Transfer: amount - price (what selling the scrip cost); null for a utilisation.
    discount: Decimal4 | None
    created_at: datetime
    created_by: uuid.UUID | None
    reversed_at: datetime | None
    reversal_reason: str | None


class ScripRead(BaseModel):
    id: uuid.UUID
    number: str
    pack_code: str
    programme_code: str
    programme_name: str
    currency: str
    face_value: Decimal4
    issued_on: date
    expires_on: date
    utilised_amount: Decimal4
    transferred_amount: Decimal4
    balance_amount: Decimal4
    status: ScripStatus
    status_label: str
    incentive_ids: list[uuid.UUID]
    # What the linked claims were credited (claims still credited, in the scrip's currency);
    # shown beside the face value, never required to equal it. Null with no linked claims.
    credited_total: Decimal4 | None
    # Every movement, reversed ones included (with `reversed_at`), in the order recorded.
    movements: list[ScripMovementRead]
    # Sum over live transfers of amount - price: reported, never booked as a cost here.
    transfer_discount: Decimal4
    notes: str | None
    # Always true: only `finance:read` reads scrips.
    amounts_visible: bool = True
    version: int
    created_at: datetime
