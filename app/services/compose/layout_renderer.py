"""Template source from a designer layout (#333): the allow-list, the checks and the renderer.

A layout is blocks (letterhead, parties, lines...), each printing some values of the template view
(`context.build_view`) under labels the person chose. `normalise` checks one against the allow-list
below and fills in defaults; `render_source` writes the Jinja2 source the sandbox then renders like
any hand-written template. Everything a person typed (labels, headings, texts) is escaped for the
page and for the template language, so a label can neither inject HTML nor a `{{ }}` expression.

Item keys are view paths (`line.description` is a column of `lines`, `totals.amount` the invoice
total). The short keys the first designer saved (`description`) are accepted and stored as the
full ones. The allow-list is hand-kept: `tests/services/compose/test_layout_renderer.py` renders
every key against synthetic data, so a key the view drops fails there.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Final

from app.core import copy
from app.core.copy.template_layouts import TEMPLATE_LAYOUTS
from app.core.exceptions import UnprocessableError
from app.schemas.template_layout import (
    LAYOUT_VERSION,
    BlockAlign,
    BlockKind,
    LayoutBlock,
    LayoutBlockSpecRead,
    LayoutItem,
    LayoutItemSpecRead,
    LayoutOptions,
    TemplateLayout,
    TemplateLayoutSchemaRead,
)
from app.services.compose import labels as catalog

_ = copy  # the shared copy package stays importable from here for callers that format errors


@dataclass(frozen=True, slots=True)
class ItemSpec:
    key: str
    legacy: str
    # The default label: (catalog section, key), or English wording the catalogs don't hold yet.
    label: tuple[str, str] | str


@dataclass(frozen=True, slots=True)
class BlockSpec:
    kind: BlockKind
    unique: bool = True
    default_align: BlockAlign | None = None
    items: tuple[ItemSpec, ...] = ()
    options: tuple[str, ...] = ()


def _i(key: str, legacy: str, label: tuple[str, str] | str) -> ItemSpec:
    return ItemSpec(key, legacy, label)


_START, _END, _CENTER = BlockAlign.START, BlockAlign.END, BlockAlign.CENTER

BLOCKS: Final[dict[BlockKind, BlockSpec]] = {
    spec.kind: spec
    for spec in (
        BlockSpec(BlockKind.LETTERHEAD, default_align=_START),
        BlockSpec(BlockKind.TITLE, default_align=_START, options=("text",)),
        BlockSpec(
            BlockKind.META,
            items=(
                _i("doc.number", "number", ("common", "number")),
                _i("doc.date", "date", ("common", "date")),
            ),
        ),
        BlockSpec(
            BlockKind.PARTIES,
            items=(
                _i("seller", "seller", ("parties", "seller")),
                _i("buyer", "buyer", ("parties", "buyer")),
                _i("consignee", "consignee", ("parties", "consignee")),
                _i("notify", "notify", ("parties", "notify")),
            ),
            options=("columns",),
        ),
        BlockSpec(
            BlockKind.REFERENCES,
            items=(
                _i("refs.shipment", "shipment", ("refs", "shipment")),
                _i("refs.sales_order", "order", "Order"),
                _i("refs.pi_number", "pi", ("refs", "proforma_invoice")),
                _i("refs.customer_po", "buyer_po", ("refs", "buyers_order")),
                _i("lc.number", "lc", ("refs", "credit_no")),
            ),
        ),
        BlockSpec(
            BlockKind.ROUTE,
            items=(
                _i("transport.pol", "pol", ("transport", "pol")),
                _i("transport.pod", "pod", ("transport", "pod")),
                _i("transport.vessel", "vessel", ("transport", "vessel_voyage")),
            ),
        ),
        BlockSpec(BlockKind.GOODS, options=("heading",)),
        BlockSpec(
            BlockKind.LINES,
            items=(
                _i("line.description", "description", ("goods", "description")),
                _i("line.hs_code", "hs_code", ("goods", "hs_code")),
                _i("line.marks", "marks", ("goods", "marks")),
                _i("line.sku", "sku", "Item code"),
                _i("line.origin", "origin_country", ("goods", "origin")),
                _i("line.quantity", "quantity", ("goods", "quantity")),
                _i("line.packages", "packages_count", ("goods", "packages")),
                _i("line.net_weight", "net_weight", ("goods", "net")),
                _i("line.gross_weight", "gross_weight", ("goods", "gross")),
                _i("line.volume", "volume", "Volume"),
                _i("line.unit_price", "unit_price", ("goods", "unit_price")),
                _i("line.amount", "amount", ("goods", "amount")),
            ),
        ),
        BlockSpec(
            BlockKind.TOTALS,
            items=(
                _i("totals.subtotal", "goods", ("totals", "subtotal")),
                _i("totals.discount", "discount", ("totals", "discount")),
                _i("totals.freight", "freight", ("totals", "freight")),
                _i("totals.insurance", "insurance", ("totals", "insurance")),
                _i("totals.amount", "total", "Total"),
            ),
        ),
        BlockSpec(
            BlockKind.PACKING,
            items=(
                _i("totals.packages", "packages", ("totals", "total_packages")),
                _i("totals.net_weight_kg", "net", ("totals", "net_weight_kg")),
                _i("totals.gross_weight_kg", "gross", ("totals", "gross_weight_kg")),
                _i("containers", "containers", ("pl", "containers_heading")),
            ),
        ),
        BlockSpec(
            BlockKind.TERMS,
            items=(
                _i("terms.incoterm", "incoterm", ("terms", "delivery_terms")),
                _i("terms.payment_terms", "payment", ("terms", "payment_terms")),
            ),
        ),
        BlockSpec(BlockKind.DECLARATION, options=("heading", "text")),
        BlockSpec(BlockKind.NOTE, unique=False, options=("heading", "text")),
        BlockSpec(BlockKind.SIGNATURE, default_align=_END, options=("heading", "stamp")),
        BlockSpec(BlockKind.FOOTER, default_align=_CENTER, options=("text",)),
    )
}

PAGE_SIZES: Final = ("A4", "Letter")
MARGIN_RANGE: Final = (5, 40)


def _fail(reason_key: str, **values: object) -> UnprocessableError:
    reason = TEMPLATE_LAYOUTS[reason_key].format(**values)
    return UnprocessableError(
        TEMPLATE_LAYOUTS["layout_invalid"].format(reason=reason),
        details={"code": "layout_invalid", "reason": reason_key},
    )


def normalise(layout: TemplateLayout) -> TemplateLayout:
    """The layout checked against the allow-list, with defaults filled in and short keys made full.
    Raises 422 `layout_key_unknown` (naming the key) or `layout_invalid`."""
    seen_ids: set[str] = set()
    seen_kinds: set[BlockKind] = set()
    blocks: list[LayoutBlock] = []
    for block in layout.blocks:
        spec = BLOCKS[block.kind]
        if block.id in seen_ids:
            raise _fail("reason_duplicate_block", id=block.id)
        seen_ids.add(block.id)
        if spec.unique and block.kind in seen_kinds:
            raise _fail("reason_duplicate_kind", kind=block.kind.value)
        seen_kinds.add(block.kind)
        if block.align is not None and spec.default_align is None:
            raise _fail("reason_no_align", kind=block.kind.value)
        if block.items and not spec.items:
            raise _fail("reason_no_items", kind=block.kind.value)
        given = block.options.model_dump(exclude_none=True)
        for option in given:
            if option not in spec.options:
                raise _fail("reason_no_option", kind=block.kind.value, option=option)
        by_key = {s.key: s for s in spec.items}
        by_legacy = {s.legacy: s for s in spec.items}
        items: list[LayoutItem] = []
        for item in block.items:
            found = by_key.get(item.key) or by_legacy.get(item.key)
            if found is None:
                raise UnprocessableError(
                    TEMPLATE_LAYOUTS["layout_key_unknown"].format(
                        key=item.key, kind=block.kind.value
                    ),
                    details={
                        "code": "layout_key_unknown",
                        "key": item.key,
                        "block": block.id,
                        "kind": block.kind.value,
                    },
                )
            if any(i.key == found.key for i in items):
                raise _fail("reason_duplicate_item", kind=block.kind.value, key=found.key)
            items.append(LayoutItem(key=found.key, label=item.label, on=item.on))
        blocks.append(
            LayoutBlock(
                id=block.id,
                kind=block.kind,
                align=block.align or spec.default_align,
                items=items,
                options=LayoutOptions.model_validate(given),
            )
        )
    return TemplateLayout(version=LAYOUT_VERSION, page=layout.page, blocks=blocks)


# ---------------------------------------------------------------- the layout-schema read


def _default_label(spec: ItemSpec, language: str) -> str:
    if isinstance(spec.label, str):
        return spec.label
    section, key = spec.label
    value = catalog.labels(language)[section][key]
    return str(value)


def layout_schema() -> TemplateLayoutSchemaRead:
    """Every block kind with its allowed keys and their default labels, per catalog language."""
    languages = list(catalog.available_languages())
    return TemplateLayoutSchemaRead(
        version=LAYOUT_VERSION,
        languages=languages,
        page_sizes=list(PAGE_SIZES),
        margins_mm_min=MARGIN_RANGE[0],
        margins_mm_max=MARGIN_RANGE[1],
        blocks=[
            LayoutBlockSpecRead(
                kind=spec.kind,
                unique=spec.unique,
                default_align=spec.default_align,
                aligns=list(BlockAlign) if spec.default_align is not None else [],
                items=[
                    LayoutItemSpecRead(
                        key=i.key,
                        legacy_key=i.legacy,
                        default_labels={lang: _default_label(i, lang) for lang in languages},
                    )
                    for i in spec.items
                ],
                options=list(spec.options),
            )
            for spec in BLOCKS.values()
        ],
    )


# ---------------------------------------------------------------- the source


def _text(value: str | None) -> str:
    """Typed text made safe for the page and for the template language (no `{{`, no `{%`)."""
    return escape(value or "", quote=True).replace("{", "&#123;").replace("}", "&#125;")


def _paragraphs(value: str | None) -> list[str]:
    parts = _text(value).replace("\r\n", "\n").split("\n\n")
    return [p.replace("\n", "<br>") for p in parts if p.strip()]


def _out(expr: str) -> str:
    return "{{ " + expr + " }}"


def _stmt(statement: str) -> str:
    return "{% " + statement + " %}"


def _field(key: str, path: str) -> str:
    """A value the agreement check reads back: `data-field` names it, the element holds exactly it."""
    return f'<span class="f" data-field="{key}">{_out(path)}</span>'


def _row_field(list_name: str, key: str, path: str) -> str:
    """The same for a value printed once per row (`lines.0.description`)."""
    return (
        f'<span class="f" data-field="{list_name}.{_out("loop.index0")}.{key}">{_out(path)}</span>'
    )


def _lines_of(key: str, path: str) -> str:
    return (
        f'<span class="f" data-field="{key}">'
        + _stmt(f"for l in {path}")
        + _out("l")
        + _stmt("if not loop.last")
        + "<br>"
        + _stmt("endif")
        + _stmt("endfor")
        + "</span>"
    )


def _plain_lines(path: str) -> str:
    return (
        _stmt(f"for l in {path}")
        + _out("l")
        + _stmt("if not loop.last")
        + "<br>"
        + _stmt("endif")
        + _stmt("endfor")
    )


def _pair(label: str, path: str, value: str | None = None) -> str:
    """A label and a value that prints only when there is one."""
    shown = value if value is not None else _field(path, path)
    return (
        _stmt(f"if {path}")
        + f'<span class="kv"><b>{_text(label)}</b>{shown}</span>'
        + _stmt("endif")
    )


def _shown(block: LayoutBlock) -> list[LayoutItem]:
    return [i for i in block.items if i.on]


def _align(block: LayoutBlock) -> str:
    return f" a-{block.align.value}" if block.align and block.align is not BlockAlign.START else ""


_NUMERIC = frozenset(
    {
        "line.quantity",
        "line.packages",
        "line.net_weight",
        "line.gross_weight",
        "line.volume",
        "line.unit_price",
        "line.amount",
    }
)


def _line_cell(key: str) -> str:
    def f(name: str, path: str | None = None) -> str:
        return _row_field("lines", name, path or f"line.{name}")

    name = key.removeprefix("line.")
    if name == "quantity":
        return f"{f('quantity')} {f('unit')}"
    if name == "packages":
        return f"{f('packages')} {f('package_type')}"
    if name in ("net_weight", "gross_weight"):
        return f"{f(name)} {f('weight_unit')}"
    if name == "volume":
        return f"{f('volume')} {f('volume_unit')}"
    return f(name)


def _party(key: str) -> str:
    if key == "seller":
        return f"{_field('seller.name', 'seller.name')}<br>{_plain_lines('seller.address')}"
    if key == "buyer":
        return (
            f"{_field('buyer.name', 'buyer.name')}<br>{_lines_of('buyer.address', 'buyer.address')}"
        )
    if key == "consignee":
        return _lines_of("consignee.text", "consignee.lines")
    return _stmt("if notify.text") + _lines_of("notify.text", "notify.lines") + _stmt("endif")


def _reference(item: LayoutItem) -> str:
    if item.key == "lc.number":
        return (
            _stmt("if lc")
            + f'<span class="kv"><b>{_text(item.label)}</b>{_field("lc.number", "lc.number")}</span>'
            + _stmt("endif")
        )
    return _pair(item.label, item.key, _out(item.key))


def _route(item: LayoutItem) -> str:
    if item.key == "transport.vessel":
        return _pair(
            item.label,
            "transport.vessel",
            _out("transport.vessel") + " " + _out("transport.voyage"),
        )
    name = item.key.removeprefix("transport.")
    value = _field(item.key, item.key) + " " + _out(f"transport.{name}_name")
    return _pair(item.label, item.key, value)


def _term(item: LayoutItem) -> str:
    if item.key == "terms.incoterm":
        place = (
            _stmt("if terms.incoterm_place")
            + " "
            + _field("incoterm.place", "terms.incoterm_place")
            + _stmt("endif")
        )
        return _pair(item.label, "terms.incoterm", _field("incoterm", "terms.incoterm") + place)
    return _pair(item.label, "terms.payment_terms", _out("terms.payment_terms"))


def _total(item: LayoutItem) -> str:
    grand = item.key == "totals.amount"
    if grand:
        value = (
            _field("invoice.currency", "terms.currency") + " " + _field("invoice.amount", item.key)
        )
    else:
        value = _out("terms.currency") + " " + _field(item.key, item.key)
    row = f'<tr{' class="grand"' if grand else ""}><th>{_text(item.label)}</th><td class="n">{value}</td></tr>'
    return row if grand else _stmt(f"if {item.key}") + row + _stmt("endif")


def _packing(item: LayoutItem) -> str:
    label = f"<b>{_text(item.label)}</b>"
    if item.key == "totals.packages":
        return f'<span class="kv">{label}{_field("totals.packages", "totals.packages")}</span>'
    if item.key == "containers":
        cells = " ".join(
            _row_field("containers", name, f"c.{name}") for name in ("number", "size_type", "seals")
        )
        return (
            _stmt("if containers")
            + f'<span class="kv">{label}'
            + _stmt("for c in containers")
            + cells
            + _stmt("if not loop.last")
            + ", "
            + _stmt("endif")
            + _stmt("endfor")
            + "</span>"
            + _stmt("endif")
        )
    return _pair(item.label, item.key)


def _block_html(b: LayoutBlock) -> str:
    at = f' data-block="{b.id}"'
    o = b.options
    match b.kind:
        case BlockKind.LETTERHEAD:
            return (
                f'<header class="letterhead{_align(b)}"{at}>'
                + _stmt("if letterhead.image")
                + f'<img class="lh-image" src="{_out("letterhead.image")}" alt="">'
                + _stmt("else")
                + _stmt("if letterhead.logo")
                + f'<img class="lh-logo" src="{_out("letterhead.logo")}" alt="">'
                + _stmt("endif")
                + _stmt("for l in letterhead.lines")
                + f'<div class="lh">{_out("l")}</div>'
                + _stmt("endfor")
                + _stmt("endif")
                + "</header>"
            )
        case BlockKind.TITLE:
            title = _text(o.text.strip()) if o.text and o.text.strip() else _out("doc.type")
            return f'<h1 class="title{_align(b)}"{at}>{title}</h1>'
        case BlockKind.META:
            cells = "".join(
                f'<span class="kv"><b>{_text(i.label)}</b>{_field(i.key, i.key)}</span>'
                for i in _shown(b)
            )
            return f'<p class="meta row"{at}>{cells}</p>'
        case BlockKind.PARTIES:
            cells = "".join(
                f"<div><h3>{_text(i.label)}</h3><p>{_party(i.key)}</p></div>" for i in _shown(b)
            )
            return f'<section class="parties c{o.columns or 2}"{at}>{cells}</section>'
        case BlockKind.REFERENCES:
            return f'<p class="references row"{at}>{"".join(_reference(i) for i in _shown(b))}</p>'
        case BlockKind.ROUTE:
            return f'<p class="route row"{at}>{"".join(_route(i) for i in _shown(b))}</p>'
        case BlockKind.TERMS:
            return f'<p class="terms row"{at}>{"".join(_term(i) for i in _shown(b))}</p>'
        case BlockKind.GOODS:
            heading = f"<h3>{_text(o.heading)}</h3>" if o.heading and o.heading.strip() else ""
            return (
                _stmt("if goods.description")
                + f'<section class="goods"{at}>{heading}<p>{_field("goods.description", "goods.description")}</p></section>'
                + _stmt("endif")
            )
        case BlockKind.LINES:
            cols = _shown(b)
            head = "".join(
                f"<th{' class="n"' if c.key in _NUMERIC else ''}>{_text(c.label)}</th>"
                for c in cols
            )
            row = "".join(
                f"<td{' class="n"' if c.key in _NUMERIC else ''}>{_line_cell(c.key)}</td>"
                for c in cols
            )
            return (
                f'<table class="lines"{at}><thead><tr>{head}</tr></thead><tbody>'
                + _stmt("for line in lines")
                + f"<tr>{row}</tr>"
                + _stmt("endfor")
                + "</tbody></table>"
            )
        case BlockKind.TOTALS:
            return f'<table class="totals"{at}><tbody>{"".join(_total(i) for i in _shown(b))}</tbody></table>'
        case BlockKind.PACKING:
            return f'<p class="packing row"{at}>{"".join(_packing(i) for i in _shown(b))}</p>'
        case BlockKind.DECLARATION | BlockKind.NOTE:
            css = "decl" if b.kind is BlockKind.DECLARATION else "note"
            heading = f"<h3>{_text(o.heading)}</h3>" if o.heading and o.heading.strip() else ""
            if o.text is None and b.kind is BlockKind.DECLARATION:
                # No wording of its own: the declarations the document type prints in its language.
                body = _stmt("for d in declarations") + f"<p>{_out('d.text')}</p>" + _stmt("endfor")
            else:
                body = "".join(f"<p>{p}</p>" for p in _paragraphs(o.text))
            return f'<section class="{css}"{at}>{heading}{body}</section>'
        case BlockKind.SIGNATURE:
            if o.heading is None:
                heading = _out("t.signature.for_company") + " "
            else:
                heading = f"{_text(o.heading)} " if o.heading.strip() else ""
            mark = '<div class="stamp"></div>' if o.stamp else "<br>"
            who = (
                _stmt("if signatory")
                + _out("signatory.name")
                + _stmt("if signatory.designation")
                + ", "
                + _out("signatory.designation")
                + _stmt("endif")
                + _stmt("endif")
            )
            return f'<footer class="sign{_align(b)}"{at}>{heading}{_out("seller.name")}{mark}{who}</footer>'
        case BlockKind.FOOTER:
            return (
                f'<footer class="foot{_align(b)}"{at}>{"<br>".join(_paragraphs(o.text))}</footer>'
            )


_STYLE: Final = (
    "body{font-family:'DejaVu Sans',Helvetica,Arial,sans-serif;font-size:9pt;color:#111}"
    "h1{font-size:15pt;margin:0 0 4mm}h3{font-size:8pt;text-transform:uppercase;color:#555;margin:0 0 1mm}"
    "table{width:100%;border-collapse:collapse}th,td{text-align:start;vertical-align:top;padding:1.2mm 1.5mm}"
    ".a-center{text-align:center}.a-end{text-align:end}"
    ".letterhead{border-bottom:1pt solid #333;padding-bottom:3mm;margin-bottom:4mm}"
    ".letterhead img{max-height:18mm;max-width:60mm}.lh-image{max-width:100%;max-height:40mm}"
    ".row{display:flex;flex-wrap:wrap;gap:1mm 6mm;margin:2mm 0}"
    ".kv b{font-weight:600;font-size:8pt;text-transform:uppercase;color:#555;margin-inline-end:2mm}"
    ".parties{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4mm;margin-bottom:4mm}"
    ".parties.c4{grid-template-columns:repeat(4,minmax(0,1fr))}.parties p{margin:0}"
    ".goods{margin:3mm 0}.goods p{margin:0}"
    "table.lines th,table.lines td{border:.4pt solid #999}table.lines th{background:#eee;font-size:8pt}"
    "th.n,td.n{text-align:end}"
    "table.totals{width:auto;min-width:45%;margin:3mm 0 0;margin-inline-start:auto}"
    "table.totals th{font-weight:400;color:#555}table.totals tr.grand th,table.totals tr.grand td{font-weight:600}"
    ".decl,.note{margin:4mm 0}.decl p,.note p{margin:1mm 0 0}"
    ".sign{margin-top:10mm}.stamp{width:34mm;height:16mm;margin:2mm 0;border:.4pt dashed #999}"
    ".foot{margin-top:6mm;padding-top:2mm;border-top:.4pt solid #999;font-size:8pt;color:#555}"
)


def render_source(layout: TemplateLayout) -> str:
    """The Jinja2 source of a layout that `normalise` accepted: one HTML document, blocks in order."""
    page = layout.page
    head = f"<style>@page{{size:{page.size};margin:{page.margins_mm}mm}}{_STYLE}</style>"
    return "\n".join(
        [
            "<!DOCTYPE html>",
            f'<html lang="{_out("lang")}"'
            + _stmt('if doc.dir == "rtl"')
            + ' dir="rtl"'
            + _stmt("endif")
            + ">",
            f'<head><meta charset="utf-8"><title>{_out("doc.type")} {_out("doc.number")}</title>{head}</head>',
            "<body>",
            *(_block_html(b) for b in layout.blocks),
            "</body>",
            "</html>",
        ]
    )
