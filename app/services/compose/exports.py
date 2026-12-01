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
from app.services.compose.context import ComposeContext, build_view

_LINE_COLUMNS: dict[ComposeDocType, list[tuple[str, str]]] = {
    ComposeDocType.CI: [
        ("#", "no"),
        ("Description", "description"),
        ("HS code", "hs_code"),
        ("Quantity", "quantity"),
        ("Unit", "unit"),
        ("Unit price", "unit_price"),
        ("Amount", "amount"),
    ],
    ComposeDocType.PL: [
        ("#", "no"),
        ("Description", "description"),
        ("HS code", "hs_code"),
        ("Quantity", "quantity"),
        ("Unit", "unit"),
        ("Packages", "packages"),
        ("Type", "package_type"),
        ("Net", "net_weight"),
        ("Gross", "gross_weight"),
        ("Weight unit", "weight_unit"),
    ],
}
_TITLES = {ComposeDocType.CI: "COMMERCIAL INVOICE", ComposeDocType.PL: "PACKING LIST"}


def _header_rows(view: dict[str, Any]) -> list[tuple[str, str]]:
    rows = [
        ("Number", view["doc"]["number"]),
        ("Date", view["doc"]["date"]),
        ("Seller", "\n".join(view["seller"]["block"])),
        ("Buyer", "\n".join([view["buyer"]["name"], *view["buyer"]["address"]])),
        ("Consignee", view["consignee"]["text"]),
        ("Notify party", view["notify"]["text"]),
        (
            "Delivery terms",
            f"{view['terms']['incoterm']} {view['terms']['incoterm_place']}".strip(),
        ),
        ("Port of loading", view["transport"]["pol"]),
        ("Port of discharge", view["transport"]["pod"]),
        ("Currency", view["terms"]["currency"]),
    ]
    if view["lc"]:
        rows.append(("Documentary credit", view["lc"]["number"]))
    return [(k, v) for k, v in rows if v]


def _total_rows(doc_type: ComposeDocType, view: dict[str, Any]) -> list[tuple[str, str]]:
    t = view["totals"]
    if doc_type is ComposeDocType.CI:
        rows = [(f"Total {view['terms']['currency']}", t["amount"])]
    else:
        rows = [
            ("Total packages", t["packages"]),
            ("Total net weight (kg)", t["net_weight_kg"]),
            ("Total gross weight (kg)", t["gross_weight_kg"]),
        ]
    return [(k, v) for k, v in rows if v]


def _check(doc_type: ComposeDocType) -> None:
    if doc_type not in _LINE_COLUMNS:
        raise ValueError(f"no office export for {doc_type.value}")


def to_docx(ctx: ComposeContext) -> bytes:
    _check(ctx.doc_type)
    view = build_view(ctx)
    doc = docx.Document()
    doc.add_heading(_TITLES[ctx.doc_type], level=1)
    header = doc.add_table(rows=0, cols=2)
    for label, value in _header_rows(view):
        cells = header.add_row().cells
        cells[0].text = label
        cells[1].text = value
    columns = _LINE_COLUMNS[ctx.doc_type]
    table = doc.add_table(rows=1, cols=len(columns))
    for cell, (label, _) in zip(table.rows[0].cells, columns, strict=True):
        cell.text = label
    for line in view["lines"]:
        cells = table.add_row().cells
        for cell, (_, key) in zip(cells, columns, strict=True):
            cell.text = str(line[key])
    totals = doc.add_table(rows=0, cols=2)
    for label, value in _total_rows(ctx.doc_type, view):
        cells = totals.add_row().cells
        cells[0].text = label
        cells[1].text = value
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def to_xlsx(ctx: ComposeContext) -> bytes:
    _check(ctx.doc_type)
    view = build_view(ctx)
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = ctx.doc_type.value
    ws.append([_TITLES[ctx.doc_type]])
    for label, value in _header_rows(view):
        ws.append([label, value])
    ws.append([])
    columns = _LINE_COLUMNS[ctx.doc_type]
    ws.append([label for label, _ in columns])
    for line in view["lines"]:
        # Text cells: the exact printed value, never a float the spreadsheet could re-round.
        ws.append([str(line[key]) for _, key in columns])
    ws.append([])
    for label, value in _total_rows(ctx.doc_type, view):
        ws.append([label, value])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
