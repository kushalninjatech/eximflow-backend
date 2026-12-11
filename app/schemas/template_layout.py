"""A document template's layout as data (#333): blocks the designer arranges, validated here.

The designer (TPL-04) sends `TemplateLayout`; the server renders the template `source` from it
(`app/services/compose/layout_renderer.py`). Shapes only: which item keys a block may hold and which
options a kind takes are checked by the renderer module, which owns the allow-list.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.common import StrictModel

BlockId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,40}$")]
ItemKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
# Document wording in the template's language, stored as given and escaped when printed.
Label = Annotated[str, Field(max_length=200)]
LAYOUT_VERSION: Final = 1


class BlockKind(StrEnum):
    LETTERHEAD = "letterhead"
    TITLE = "title"
    META = "meta"
    PARTIES = "parties"
    REFERENCES = "references"
    ROUTE = "route"
    GOODS = "goods"
    LINES = "lines"
    TOTALS = "totals"
    PACKING = "packing"
    TERMS = "terms"
    DECLARATION = "declaration"
    NOTE = "note"
    SIGNATURE = "signature"
    FOOTER = "footer"


class BlockAlign(StrEnum):
    START = "start"
    CENTER = "center"
    END = "end"


class LayoutItem(StrictModel):
    key: ItemKey
    label: Label
    on: bool = True


class LayoutOptions(StrictModel):
    """Per-kind settings; a kind takes only the ones its spec lists (`layout_invalid` otherwise)."""

    heading: Label | None = None
    text: Annotated[str, Field(max_length=4000)] | None = None
    stamp: bool | None = None
    columns: Literal[2, 4] | None = None


class LayoutBlock(StrictModel):
    id: BlockId
    kind: BlockKind
    # None: the kind's default (signature end, footer centre, the rest start); stored filled in.
    align: BlockAlign | None = None
    items: Annotated[list[LayoutItem], Field(max_length=40)] = Field(default_factory=list)
    options: LayoutOptions = Field(default_factory=LayoutOptions)


class LayoutPage(StrictModel):
    size: Literal["A4", "Letter"] = "A4"
    margins_mm: Annotated[int, Field(ge=5, le=40)] = 15


class TemplateLayout(StrictModel):
    version: Literal[1] = LAYOUT_VERSION
    page: LayoutPage = Field(default_factory=LayoutPage)
    blocks: Annotated[list[LayoutBlock], Field(min_length=1, max_length=40)]


# ---------------------------------------------------------------- layout-schema


class LayoutItemSpecRead(BaseModel):
    key: str
    # The default label in every language compose prints in (English where a catalog lacks it).
    default_labels: dict[str, str]
    # The short key the first designer saved before keys followed the view (accepted on input).
    legacy_key: str


class LayoutBlockSpecRead(BaseModel):
    kind: BlockKind
    unique: bool
    default_align: BlockAlign | None
    aligns: list[BlockAlign]
    items: list[LayoutItemSpecRead]
    options: list[str]


class TemplateLayoutSchemaRead(BaseModel):
    version: int
    languages: list[str]
    page_sizes: list[str]
    margins_mm_min: int
    margins_mm_max: int
    blocks: list[LayoutBlockSpecRead]
