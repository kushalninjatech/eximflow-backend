"""Deterministic checks on a drafted template layout (#662, ADR 0712). Pure: no database, no model.

After the model call (`template_from_sample`), the draft is cut down to what #333 allows:

1. `sanitise`: every item key must be one #333's allow-list offers for its block's kind (a full key
   or the legacy short key); anything else is dropped and listed as unmapped (`key_not_allowed`).
   A label over #333's 200 characters is cut to 200 and listed (`text_too_long`). Options a kind
   doesn't take and an align on a kind that has none are dropped; a second block of a unique kind
   is merged into the first; bad or repeated block ids are renumbered. A block whose kind prints
   items but kept none is dropped. The result is #333's real `TemplateLayout`, through `normalise`.
2. `complete`: for the document types whose shared fields must agree with master data (ADR 0052),
   any required item the layout lacks is added with #333's default label in the template's
   language (or switched on when the model left it off), and reported as added by default.
   Still refused (a COA has no analysis block) -> `TemplateRefusedError`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from app.ai.schemas.template_draft import DraftBlock, TemplateDraft
from app.core.compose_constants import AGREEMENT_TYPES, ComposeDocType
from app.core.exceptions import UnprocessableError
from app.schemas.template_layout import (
    BlockAlign,
    BlockKind,
    LayoutBlock,
    LayoutItem,
    LayoutOptions,
    TemplateLayout,
)
from app.services.compose.layout_renderer import BLOCKS, layout_schema, normalise

MAX_LABEL = 200
MAX_UNMAPPED = 100
MAX_CELL = 20
_BLOCK_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_KIND_ORDER = {kind: i for i, kind in enumerate(BlockKind)}
UnmappedReason = Literal["no_field", "key_not_allowed", "text_too_long"]


@dataclass(frozen=True, slots=True)
class Unmapped:
    text: str
    reason: UnmappedReason
    page: int | None = None
    block_id: str | None = None
    cell: str | None = None


@dataclass(frozen=True, slots=True)
class AddedItem:
    block_id: str
    kind: str
    key: str
    label: str


class NoValidBlockError(ValueError):
    """Nothing in the draft survives the checks."""


class TemplateRefusedError(ValueError):
    """The layout still fails #333's or compose's checks after completion."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def allowed_keys(kind: BlockKind) -> frozenset[str]:
    """The full item keys #333 lets a block of this kind print."""
    return frozenset(s.key for s in BLOCKS[kind].items)


def _full_key(kind: BlockKind, key: str) -> str | None:
    for spec in BLOCKS[kind].items:
        if key in (spec.key, spec.legacy):
            return spec.key
    return None


def _cut(text: str, limit: int = MAX_LABEL) -> str:
    return text[:limit]


def _id_of(block: DraftBlock, used: set[str], counter: list[int]) -> str:
    if _BLOCK_ID.fullmatch(block.id) and block.id not in used:
        return block.id
    while True:
        counter[0] += 1
        candidate = f"b{counter[0]}"
        if candidate not in used:
            return candidate


@dataclass(slots=True)
class _Building:
    id: str
    kind: BlockKind
    align: BlockAlign | None
    options: dict[str, object]
    items: list[LayoutItem] = field(default_factory=list)


def _options(block: DraftBlock, block_id: str, found: list[Unmapped]) -> dict[str, object]:
    spec = BLOCKS[block.kind]
    kept: dict[str, object] = {}
    for name, value in block.options.model_dump(exclude_none=True).items():
        if name not in spec.options:
            continue
        if name == "heading" and isinstance(value, str) and len(value) > MAX_LABEL:
            found.append(Unmapped(_cut(value), "text_too_long", block_id=block_id))
            value = _cut(value)
        kept[name] = value
    return kept


def sanitise(draft: TemplateDraft) -> tuple[TemplateLayout, list[Unmapped]]:
    """#333's layout from the model's draft, with everything cut reported. Raises
    `NoValidBlockError` when no block is left."""
    found: list[Unmapped] = []
    used: set[str] = set()
    counter = [0]
    by_kind: dict[BlockKind, _Building] = {}
    building: list[_Building] = []
    for block in draft.blocks:
        spec = BLOCKS[block.kind]
        target = by_kind.get(block.kind) if spec.unique else None
        if target is None:
            block_id = _id_of(block, used, counter)
            used.add(block_id)
            target = _Building(
                block_id,
                block.kind,
                block.align if spec.default_align is not None else None,
                _options(block, block_id, found),
            )
            by_kind.setdefault(block.kind, target)
            building.append(target)
        for item in block.items:
            key = _full_key(block.kind, item.key)
            if key is None:
                text = _cut(item.label.strip() or item.key)
                found.append(Unmapped(text, "key_not_allowed", block_id=target.id))
                continue
            if any(i.key == key for i in target.items):
                continue
            label = item.label
            if len(label) > MAX_LABEL:
                found.append(Unmapped(_cut(label), "text_too_long", block_id=target.id))
                label = _cut(label)
            target.items.append(LayoutItem(key=key, label=label, on=item.on))
    kept = [
        LayoutBlock(
            id=b.id,
            kind=b.kind,
            align=b.align,
            items=b.items,
            options=LayoutOptions.model_validate(b.options),
        )
        for b in building
        if b.items or not BLOCKS[b.kind].items
    ]
    if not kept:
        raise NoValidBlockError("no block is left after the checks")
    layout = normalise(TemplateLayout(page=draft.page, blocks=kept))
    for u in draft.unmapped:
        text = u.text.strip()
        if not text:
            continue
        found.append(
            Unmapped(
                _cut(text),
                "no_field",
                page=u.page,
                block_id=u.block_id if u.block_id and _BLOCK_ID.fullmatch(u.block_id) else None,
                cell=u.cell[:MAX_CELL] if u.cell else None,
            )
        )
    return layout, found[:MAX_UNMAPPED]


# ---------------------------------------------------------------- agreement completion

_PARTY = re.compile(r"^(seller|buyer|consignee|notify)\.")
_LINE = re.compile(r"^lines\.\d+\.(\w+)$")
_CONTAINER = re.compile(r"^containers\.\d+\.")
_LINE_ITEM = {
    "description": "line.description",
    "hs_code": "line.hs_code",
    "quantity": "line.quantity",
    "unit": "line.quantity",
    "unit_price": "line.unit_price",
    "amount": "line.amount",
    "packages": "line.packages",
    "package_type": "line.packages",
    "net_weight": "line.net_weight",
    "weight_unit": "line.net_weight",
    "gross_weight": "line.gross_weight",
}
_DIRECT: dict[str, tuple[BlockKind, str | None]] = {
    "doc.number": (BlockKind.META, "doc.number"),
    "doc.date": (BlockKind.META, "doc.date"),
    "incoterm": (BlockKind.TERMS, "terms.incoterm"),
    "incoterm.place": (BlockKind.TERMS, "terms.incoterm"),
    "transport.pol": (BlockKind.ROUTE, "transport.pol"),
    "transport.pod": (BlockKind.ROUTE, "transport.pod"),
    "invoice.currency": (BlockKind.TOTALS, "totals.amount"),
    "invoice.amount": (BlockKind.TOTALS, "totals.amount"),
    "totals.subtotal": (BlockKind.TOTALS, "totals.subtotal"),
    "totals.discount": (BlockKind.TOTALS, "totals.discount"),
    "totals.freight": (BlockKind.TOTALS, "totals.freight"),
    "totals.insurance": (BlockKind.TOTALS, "totals.insurance"),
    "totals.packages": (BlockKind.PACKING, "totals.packages"),
    "totals.net_weight_kg": (BlockKind.PACKING, "totals.net_weight_kg"),
    "totals.gross_weight_kg": (BlockKind.PACKING, "totals.gross_weight_kg"),
    "lc.number": (BlockKind.REFERENCES, "lc.number"),
    "goods.description": (BlockKind.GOODS, None),
}


def _target(field: str) -> tuple[BlockKind, str | None] | None:
    """The block kind and item key that print a shared field (None: no block can)."""
    if field in _DIRECT:
        return _DIRECT[field]
    party = _PARTY.match(field)
    if party:
        return BlockKind.PARTIES, party.group(1)
    line = _LINE.match(field)
    if line and line.group(1) in _LINE_ITEM:
        return BlockKind.LINES, _LINE_ITEM[line.group(1)]
    if _CONTAINER.match(field):
        return BlockKind.PACKING, "containers"
    return None


def _labels(locale: str) -> dict[tuple[BlockKind, str], str]:
    out: dict[tuple[BlockKind, str], str] = {}
    for block in layout_schema().blocks:
        for item in block.items:
            labels = item.default_labels
            out[block.kind, item.key] = (
                labels.get(locale) or labels.get(locale[:2]) or labels.get("en") or item.key
            )
    return out


def _new_id(layout: TemplateLayout) -> str:
    used = {b.id for b in layout.blocks}
    n = 1
    while f"d{n}" in used:
        n += 1
    return f"d{n}"


def _with_item(
    layout: TemplateLayout, kind: BlockKind, key: str | None, label: str
) -> tuple[TemplateLayout, AddedItem | None]:
    blocks = list(layout.blocks)
    found = next((i for i, b in enumerate(blocks) if b.kind is kind), None)
    if found is None:
        at = next(
            (i for i, b in enumerate(blocks) if _KIND_ORDER[b.kind] > _KIND_ORDER[kind]),
            len(blocks),
        )
        blocks.insert(at, LayoutBlock(id=_new_id(layout), kind=kind))
        found = at
    index: int = found
    block = blocks[index]
    added: AddedItem | None = None
    if key is not None:
        items = list(block.items)
        present = next((i for i, it in enumerate(items) if it.key == key), None)
        if present is None:
            items.append(LayoutItem(key=key, label=label, on=True))
        else:
            items[present] = items[present].model_copy(update={"on": True})
        block = block.model_copy(update={"items": items})
        blocks[index] = block
        added = AddedItem(block.id, kind.value, key, label)
    return normalise(layout.model_copy(update={"blocks": blocks})), added


def _problem(exc: UnprocessableError) -> tuple[str, list[str]]:
    details = exc.details or {}
    fields = details.get("fields") if details.get("kind") == "agreement" else None
    return exc.message, [str(f) for f in fields] if isinstance(fields, list) else []


def complete(
    doc_type: ComposeDocType, layout: TemplateLayout, locale: str
) -> tuple[TemplateLayout, list[AddedItem]]:
    """The layout with every item the agreement check needs; raises `TemplateRefusedError`."""
    # Imported here: the template service imports compose rendering, heavy for the reader tests.
    from app.services.document_template_service import resolve_source, validate_source

    labels = _labels(locale)
    added: list[AddedItem] = []
    for _ in range(4):
        try:
            source, _stored = resolve_source(None, layout)
            validate_source(doc_type, source, [], locale)
            return layout, added
        except UnprocessableError as exc:
            message, fields = _problem(exc)
            if doc_type not in AGREEMENT_TYPES or not fields:
                raise TemplateRefusedError(message) from exc
            targets = {_target(f) for f in fields}
            if None in targets:
                raise TemplateRefusedError(message) from exc
            before = layout
            for target in sorted(
                (t for t in targets if t is not None), key=lambda t: (t[0].value, t[1] or "")
            ):
                kind, key = target
                label = labels.get((kind, key), key) if key else ""
                layout, item = _with_item(layout, kind, key, label)
                if item is not None and item not in added:
                    added.append(item)
            if layout == before:
                raise TemplateRefusedError(message) from exc
    raise TemplateRefusedError("the layout still disagrees with the document's shared fields")
