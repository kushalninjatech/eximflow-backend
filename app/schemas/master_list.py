"""Request and response bodies for `/master-lists/{kind}` (SET-10; ADR 0255).

One body shape serves the three kinds: the kind-specific fields are optional here and the service
refuses the ones that don't belong to the kind in the URL (422 naming the field).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from app.core.master_list_constants import CODE_PATTERN, PlaceKind
from app.core.reference_constants import UnitKind
from app.schemas.common import CountryCode, DecimalIn, Name, StrictModel, UnitCode, _upper


def _plain(value: Decimal) -> str:
    """`50.0000000000` as `50`: the exact value without padding."""
    text = format(value.normalize(), "f")
    return text


Exact = Annotated[Decimal, PlainSerializer(_plain, return_type=str, when_used="json")]

EntryCode = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=CODE_PATTERN)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Symbol = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
Subdivision = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10)]
Locode = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{2}[A-Z2-9]{3}$")
]
Factor = Annotated[DecimalIn, Field(gt=0, max_digits=24, decimal_places=10)]
Size = Annotated[DecimalIn, Field(gt=0, max_digits=12, decimal_places=3)]
Tare = Annotated[DecimalIn, Field(ge=0, max_digits=12, decimal_places=3)]


class MasterEntryFields(StrictModel):
    """The kind-specific fields, all optional until the service knows the kind."""

    unit_kind: UnitKind | None = None
    symbol: Symbol | None = None
    base_code: UnitCode | None = None
    factor_to_base: Factor | None = None
    length_cm: Size | None = None
    width_cm: Size | None = None
    height_cm: Size | None = None
    tare_kg: Tare | None = None
    country_code: CountryCode | None = None
    subdivision: Subdivision | None = None
    place_kind: PlaceKind | None = None
    nearest_port: Locode | None = None


class MasterEntryCreate(MasterEntryFields):
    code: EntryCode
    name: Name
    notes: Notes | None = None


class MasterEntryUpdate(MasterEntryFields):
    code: EntryCode | None = None
    name: Name | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _not_blank(self) -> MasterEntryUpdate:
        for field in ("code", "name"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} can't be removed")
        return self


class MasterEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    code: str
    name: str
    notes: str | None
    unit_kind: str | None
    symbol: str | None
    base_code: str | None
    factor_to_base: Exact | None
    length_cm: Exact | None
    width_cm: Exact | None
    height_cm: Exact | None
    tare_kg: Exact | None
    country_code: str | None
    subdivision: str | None
    place_kind: str | None
    nearest_port: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int
