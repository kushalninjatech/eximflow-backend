"""Typed output of `report_summary` (#107): which prepared facts to word, and how.

The model never supplies a number or a row: it picks `fact_id`s from the list code built and
words each. Code checks that every number in `text` is in that fact.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportSummaryLine(_Strict):
    # Plain `str`: `narrow_choices` swaps in the offered fact ids.
    fact_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=300)]


class ReportSummaryOutput(_Strict):
    highlights: list[ReportSummaryLine] = Field(max_length=5)
