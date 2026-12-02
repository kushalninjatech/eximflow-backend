"""Word (python-docx 1.2.0) and Excel (openpyxl 3.1.5) exports of invoices and packing lists.

Built from the stored data context through the same view as the HTML, so every value is printed
exactly as on the PDF. Excel cells hold the printed text, so a spreadsheet can never show a
re-rounded amount or a float.
"""

from __future__ import annotations

import io
from typing import Any

import docx
from openpyxl import Workbook

from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose.context import ComposeContext, build_view

# (label key, view key) per column; labels come from the document language's catalog.
_LINE_COLUMNS: dict[ComposeDocType, list[tuple[str, str]]] = {
    ComposeDocType.CI: [
        ("#", "no"),
        ("goods.description", "description"),
        ("goods.hs_code", "hs_code"),
        ("goods.quantity", "quantity"),
        ("goods.unit", "unit"),
        ("goods.unit_price", "unit_price"),
        ("goods.amount", "amount"),
    ],
    ComposeDocType.PL: [
        ("#", "no"),
        ("goods.description", "description"),
        ("goods.hs_code", "hs_code"),
        ("goods.quantity", "quantity"),
        ("goods.unit", "unit"),
        ("goods.packages", "packages"),
        ("goods.type", "package_type"),
        ("goods.net", "net_weight"),
        ("goods.gross", "gross_weight"),
        ("goods.weight_unit", "weight_unit"),
    ],
}
_TITLES = {ComposeDocType.CI: "ci.heading", ComposeDocType.PL: "pl.heading"}


def _label(language: str, key: str, **values: object) -> str:
    return key if key == "#" else catalog.text(language, key, **values)


def _header_rows(view: dict[str, Any], language: str) -> list[tuple[str, str]]:
    def t(key: str) -> str:
        return _label(language, key)

    rows = [
        (t("common.number"), view["doc"]["number"]),
        (t("common.date"), view["doc"]["date"]),
        (t("parties.seller"), "\n".join(view["seller"]["block"])),
        (t("parties.buyer"), "\n".join([view["buyer"]["name"], *view["buyer"]["address"]])),
        (t("parties.consignee"), view["consignee"]["text"]),
        (t("parties.notify"), view["notify"]["text"]),
        (
            t("terms.delivery_terms"),
            f"{view['terms']['incoterm']} {view['terms']['incoterm_place']}".strip(),
        ),
        (t("transport.pol"), view["transport"]["pol"]),
        (t("transport.pod"), view["transport"]["pod"]),
        (t("terms.currency"), view["terms"]["currency"]),
    ]
    if view["lc"]:
        rows.append((t("refs.documentary_credit"), view["lc"]["number"]))
    return [(k, v) for k, v in rows if v]


def _total_rows(
    doc_type: ComposeDocType, view: dict[str, Any], language: str
) -> list[tuple[str, str]]:
    t = view["totals"]
    if doc_type is ComposeDocType.CI:
        rows = [
            (
                _label(language, "totals.total_currency", currency=view["terms"]["currency"]),
                t["amount"],
            )
        ]
    else:
        rows = [
            (_label(language, "totals.total_packages"), t["packages"]),
            (_label(language, "totals.total_net_weight_kg"), t["net_weight_kg"]),
            (_label(language, "totals.total_gross_weight_kg"), t["gross_weight_kg"]),
        ]
    return [(k, v) for k, v in rows if v]


def _check(doc_type: ComposeDocType) -> None:
    if doc_type not in _LINE_COLUMNS:
        raise ValueError(f"no office export for {doc_type.value}")


def to_docx(ctx: ComposeContext, language: str = catalog.DEFAULT_LANGUAGE) -> bytes:
    _check(ctx.doc_type)
    view = build_view(ctx, language=language)
    doc = docx.Document()
    doc.add_heading(_label(language, _TITLES[ctx.doc_type]), level=1)
    header = doc.add_table(rows=0, cols=2)
    for label, value in _header_rows(view, language):
        cells = header.add_row().cells
        cells[0].text = label
        cells[1].text = value
    columns = _LINE_COLUMNS[ctx.doc_type]
    table = doc.add_table(rows=1, cols=len(columns))
    for cell, (label, _) in zip(table.rows[0].cells, columns, strict=True):
        cell.text = _label(language, label)
    for line in view["lines"]:
        cells = table.add_row().cells
        for cell, (_, key) in zip(cells, columns, strict=True):
            cell.text = str(line[key])
    totals = doc.add_table(rows=0, cols=2)
    for label, value in _total_rows(ctx.doc_type, view, language):
        cells = totals.add_row().cells
        cells[0].text = label
        cells[1].text = value
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def to_xlsx(ctx: ComposeContext, language: str = catalog.DEFAULT_LANGUAGE) -> bytes:
    _check(ctx.doc_type)
    view = build_view(ctx, language=language)
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = ctx.doc_type.value
    ws.append([_label(language, _TITLES[ctx.doc_type])])
    for label, value in _header_rows(view, language):
        ws.append([label, value])
    ws.append([])
    columns = _LINE_COLUMNS[ctx.doc_type]
    ws.append([_label(language, label) for label, _ in columns])
    for line in view["lines"]:
        # Text cells: the exact printed value, never a float the spreadsheet could re-round.
        ws.append([str(line[key]) for _, key in columns])
    ws.append([])
    for label, value in _total_rows(ctx.doc_type, view, language):
        ws.append([label, value])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
