"""Typed output of `hs_suggest` (#94): up to three tariff code suggestions with reasons.

Code checks that each code exists in the pack's tariff reference data; existence is never the
model's word.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Quote = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
Probability = Annotated[float, Field(ge=0, le=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HsSuggestion(_Strict):
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{4,12}$")] = Field(
        description="Digits only, no dots or spaces."
    )
    reason: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    confidence: Probability
    quote: Quote | None = Field(default=None, description="The product text the reason relies on.")


class HsSuggestions(_Strict):
    suggestions: list[HsSuggestion] = Field(max_length=3)
