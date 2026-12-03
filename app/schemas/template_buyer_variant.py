"""Buyer variant API schemas (ADR 0358). Named "buyer variant" throughout: the template's own
`variant` column is a named layout, a different thing.

Wording and locale are checked in the service so the ticket's error codes answer, not a generic
schema error.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from app.core.compose_constants import ComposeDocType
from app.schemas.common import StrictModel
from app.schemas.money import Notes

# Defaults when the buyer variant doesn't say (ADR 0358): hs codes, net weight and the buyer's PO
# show; unit prices on a packing list and the amount in words are off.
OPTION_DEFAULTS: dict[str, bool] = {
    "show_hs_codes": True,
    "show_net_weight": True,
    "show_origin_per_line": False,
    "show_unit_prices": False,
    "show_buyer_po": True,
    "amount_in_words": False,
}
WORDING_SLOTS: tuple[str, ...] = ("declaration", "payment_note", "marks_note", "footer")
WORDING_MAX = 2000

# Loose request cap so a giant body never reaches the service; the 2,000-character rule (and its
# error code) is the service's.
_RAW_WORDING = Annotated[str, Field(max_length=20_000)]


class VariantOptions(BaseModel):
    show_hs_codes: bool
    show_net_weight: bool
    show_origin_per_line: bool
    show_unit_prices: bool
    show_buyer_po: bool
    amount_in_words: bool


class VariantOptionsIn(StrictModel):
    """Any of the switches; the rest keep their default (create) or current value (change)."""

    show_hs_codes: bool | None = None
    show_net_weight: bool | None = None
    show_origin_per_line: bool | None = None
    show_unit_prices: bool | None = None
    show_buyer_po: bool | None = None
    amount_in_words: bool | None = None


class VariantWording(BaseModel):
    declaration: str | None = None
    payment_note: str | None = None
    marks_note: str | None = None
    footer: str | None = None


class VariantWordingIn(StrictModel):
    """On a change, a slot sent as null is removed."""

    declaration: _RAW_WORDING | None = None
    payment_note: _RAW_WORDING | None = None
    marks_note: _RAW_WORDING | None = None
    footer: _RAW_WORDING | None = None


class TemplateVariantCreate(StrictModel):
    party_id: uuid.UUID
    locale: str | None = None  # checked by the service (`language_unavailable`)
    template_id: uuid.UUID | None = None
    options: VariantOptionsIn | None = None
    wording: VariantWordingIn | None = None
    notes: Notes | None = None


class TemplateVariantUpdate(StrictModel):
    locale: str | None = None  # checked by the service (`language_unavailable`)
    # Sent as null, the layout falls back to the workspace's own template for the type.
    template_id: uuid.UUID | None = None
    options: VariantOptionsIn | None = None
    wording: VariantWordingIn | None = None
    notes: Notes | None = None


class TemplateVariantRead(BaseModel):
    id: uuid.UUID
    document_type_code: ComposeDocType
    party_id: uuid.UUID
    party_name: str
    party_country: str
    locale: str
    template_id: uuid.UUID | None
    options: VariantOptions
    wording: VariantWording
    notes: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
