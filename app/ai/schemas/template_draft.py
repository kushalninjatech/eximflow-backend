"""Typed output of "template from a sample" (`template_from_sample`, `template_draft.v1`; #662).

A draft of #333's designer layout (`app/schemas/template_layout.py`): the page, the blocks in the
sample's order, each item a merge-field key with the sample's own label, plus the values the model
could not map. The draft types subclass #333's with looser limits on purpose (orchestrator
decision on #662): keys are plain strings and labels may run to 2000 characters, so an invented
key or an over-long label reaches the deterministic checks (`template_sample_checks`), which drop
or cut it and report it, instead of failing the whole draft. The layout that is saved is always
#333's real type, validated by #333's `normalise`.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from app.schemas.common import StrictModel
from app.schemas.template_layout import (
    LayoutBlock,
    LayoutItem,
    LayoutOptions,
    LayoutPage,
)

Probability = Annotated[float, Field(ge=0, le=1)]
DraftText = Annotated[str, StringConstraints(max_length=2000)]


class DraftItem(LayoutItem):
    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] = (
        Field(description="A merge-field key from the allowed keys of this block's kind.")
    )
    label: DraftText = Field(
        description="The label printed next to the value, copied from the sample."
    )


class DraftOptions(LayoutOptions):
    heading: DraftText | None = None


class DraftBlock(LayoutBlock):
    id: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    items: Annotated[list[DraftItem], Field(max_length=40)] = Field(default_factory=list)  # type: ignore[assignment]
    options: DraftOptions = Field(default_factory=DraftOptions)


class DraftUnmapped(StrictModel):
    text: Annotated[str, StringConstraints(min_length=1, max_length=2000)] = Field(
        description="The sample's text that maps to no allowed key, as printed."
    )
    page: Annotated[int, Field(ge=1)] | None = None
    block_id: Annotated[str, StringConstraints(max_length=80)] | None = None
    cell: Annotated[str, StringConstraints(max_length=20)] | None = None


class TemplateDraft(StrictModel):
    page: LayoutPage = Field(default_factory=LayoutPage)
    blocks: Annotated[list[DraftBlock], Field(min_length=1, max_length=40)]
    unmapped: Annotated[list[DraftUnmapped], Field(max_length=100)] = Field(default_factory=list)
    confidence: Probability
