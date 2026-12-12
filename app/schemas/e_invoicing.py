"""E-invoicing scope settings of a legal entity (SET-04)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import BaseModel, StringConstraints, field_validator

from app.schemas.common import StrictModel


class EInvoicePhaseRead(BaseModel):
    starts: date
    scope: str
    threshold: str | None
    currency: str | None


class EInvoiceScopeWrite(StrictModel):
    in_scope: bool
    since: date | None = None
    basis: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
        | None
    ) = None

    @field_validator("basis", mode="before")
    @classmethod
    def _blank_basis_clears(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v


class EInvoiceScopeRead(BaseModel):
    scheme_code: str
    scheme_name: str
    issued_through: str
    phases: list[EInvoicePhaseRead]
    status: str
    # None: never answered. A missing answer is not "in scope".
    in_scope: bool | None
    since: date | None
    basis: str | None
    version: int | None


class EInvoiceScopeList(BaseModel):
    items: list[EInvoiceScopeRead]
