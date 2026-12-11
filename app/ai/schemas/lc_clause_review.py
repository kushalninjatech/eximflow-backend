"""Typed output of `lc_clause_review` (#200): findings on an LC's 46A/47A clauses.

Data only, `extra="forbid"` (ADR 0016). Each finding names one clause (`46A.<n>` / `47A.<n>`,
narrowed per call to the clauses code offered), quotes the clause, says what a person should look
at and how much it matters, and names the order or shipment facts it relates to (narrowed to the
fact keys code offered). Code drops a finding whose quote is not verbatim in that clause.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ClauseSeverity(StrEnum):
    """How much a finding matters: `high` can make the documents non-compliant or the credit
    unworkable, `medium` needs a check or an amendment request, `low` is worth knowing."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ClauseFinding(_Strict):
    # Plain `str`: `narrow_choices` swaps in the offered clause ids.
    clause_id: Annotated[str, StringConstraints(min_length=1, max_length=20)] = Field(
        description="The clause the finding is about, exactly as offered (46A.1, 47A.3...)."
    )
    quote: Annotated[str, StringConstraints(min_length=1, max_length=1000)] = Field(
        description="The exact words of the clause the finding is about, copied verbatim."
    )
    finding: Annotated[str, StringConstraints(min_length=1, max_length=500)] = Field(
        description="What a person should check or ask to amend, in one or two plain sentences."
    )
    severity: ClauseSeverity
    # Plain `list[str]`: narrowed to the fact keys offered.
    related_fields: list[Annotated[str, StringConstraints(min_length=1, max_length=60)]] = Field(
        default_factory=list, max_length=10
    )


class LcClauseReview(_Strict):
    findings: list[ClauseFinding] = Field(max_length=40)
