"""Typed output of the optional document-drafting assist (ADR 0053). Off by default.

The model may only (a) pick one of the template variants we offer, and (b) quote the span of the
letter of credit's goods description (field 45A) that the invoice should carry. The quote is
checked deterministically against the 45A text; anything not found verbatim is discarded.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ComposeAssist(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    variant: str = Field(
        max_length=40, description="One of the offered template variants, exactly as given."
    )
    goods_description_quote: str | None = Field(
        default=None,
        max_length=2000,
        description="Verbatim text copied from the LC goods description block, or null.",
    )
    explanation: str = Field(max_length=500, description="Why, in one or two short sentences.")
    conflicts: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Conflicts between the LC wording and our order lines, each one short.",
    )
    confidence: float = Field(ge=0, le=1)
