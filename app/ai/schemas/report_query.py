"""Typed output of `report_query_plan` (#99): a question answered as a catalogue report.

There is no SQL path. `report_key` is a plain `str` here; #99 narrows it per call to the
catalogue keys with `narrow_choices`. Confidence is not a model output: code sets it from the
validator. Structured output cannot carry an open dict, so filters are a list of key/value pairs
that code turns into the report's filter dict.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ShortStr = Annotated[str, StringConstraints(min_length=1, max_length=60)]
Explanation = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportFilterValue(_Strict):
    key: ShortStr
    value: (
        str
        | float
        | bool
        | Annotated[list[Annotated[str, StringConstraints(max_length=200)]], Field(max_length=50)]
        | None
    ) = Field(description="A scalar, or a list of at most 50 strings.")


class ReportQueryAlternative(_Strict):
    report_key: ShortStr
    explanation: Explanation


class ReportQuery(_Strict):
    # Plain `str` with field-level limits, so `narrow_choices` can swap in a `Literal`.
    report_key: str | None = Field(
        min_length=1,
        max_length=60,
        description="A catalogue report key; null when no catalogue report answers the question.",
    )
    filters: list[ReportFilterValue] = Field(max_length=30)
    group_by: Annotated[str, StringConstraints(max_length=60)] | None = None
    sort: Annotated[str, StringConstraints(max_length=60)] | None = None
    explanation: Explanation
    alternatives: list[ReportQueryAlternative] = Field(max_length=3)
