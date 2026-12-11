"""Typed outputs of the money-at-risk tasks (#671, ADR 0701 "AI layer").

`money_at_risk_rank.v1`: the model only reorders the items it was given and writes one sentence
per item; code refuses the whole answer when a key is unknown, the ranks are not 1..n, or a
sentence carries a number that is not in the input (`app.services.money_at_risk.ai`).

`money_at_risk_draft.v1`: the subject and body of one message about one item. Recipients come from
master data, never from the model; amounts and dates in the text must come from the input.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RankedMoneyItem(_Strict):
    key: Annotated[str, StringConstraints(min_length=1, max_length=130)]
    rank: int = Field(ge=1, le=200)
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=240)]


class MoneyAtRiskRanking(_Strict):
    items: list[RankedMoneyItem] = Field(min_length=1, max_length=30)


class MoneyAtRiskDraft(_Strict):
    subject: Annotated[str, StringConstraints(min_length=1, max_length=150)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
