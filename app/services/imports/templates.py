"""Import templates rendered from the kind specs (ADR 0106): XLSX, CSV and the field list.

The data sheet (the first sheet, the one imports read) has the headers and one example row; the
XLSX "Notes" sheet says what each column takes. Output is deterministic (fixed workbook and ZIP entry
times), so the same build always serves the same bytes.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core import copy
from app.core.integration_constants import ImportField, ImportKind, ImportTemplateFormat
from app.services.imports.kinds import KindSpec, label, note, spec_for

XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_MEDIA = "text/csv; charset=utf-8"
# openpyxl stores naive datetimes; a fixed moment keeps the file byte-stable.
FIXED_TIME = datetime(2026, 1, 1)  # noqa: DTZ001 - workbook metadata, not a business time
HEADER_FILL = PatternFill("solid", fgColor="FFE8EEF7")
EXAMPLE_FONT = Font(italic=True, color="FF6B7280")


@dataclass(frozen=True, slots=True)
class TemplateColumn:
    field: ImportField
    header: str
    required: bool
    note: str
    example: str


@dataclass(frozen=True, slots=True)
class RenderedTemplate:
    filename: str
    media_type: str
    data: bytes


def columns(kind: ImportKind) -> list[TemplateColumn]:
    spec = spec_for(kind)
    return [
        TemplateColumn(f.field, label(f.field), f.required, note(kind, f.field), f.example)
        for f in spec.fields
    ]


def _filename(kind: ImportKind, fmt: ImportTemplateFormat) -> str:
    return f"eximflow-{kind.value}-template.{fmt.value}"


def render_csv(kind: ImportKind) -> RenderedTemplate:
    cols = columns(kind)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([c.header for c in cols])
    writer.writerow([c.example for c in cols])
    # A byte-order mark so spreadsheet apps open it as UTF-8.
    data = b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")
    return RenderedTemplate(_filename(kind, ImportTemplateFormat.CSV), CSV_MEDIA, data)


def render_xlsx(kind: ImportKind) -> RenderedTemplate:
    spec: KindSpec = spec_for(kind)
    cols = columns(kind)
    wb = Workbook()
    data_sheet = wb.active
    assert data_sheet is not None
    data_sheet.title = kind.value.capitalize()
    data_sheet.append([c.header for c in cols])
    data_sheet.append([c.example for c in cols])
    for index, col in enumerate(cols, start=1):
        head = data_sheet.cell(row=1, column=index)
        head.font = Font(bold=col.required)
        head.fill = HEADER_FILL
        data_sheet.cell(row=2, column=index).font = EXAMPLE_FONT
        width = max(len(col.header), len(col.example), 10) + 2
        data_sheet.column_dimensions[get_column_letter(index)].width = min(width, 40)
    data_sheet.freeze_panes = "A2"

    t = copy.IMPORT_TEMPLATES
    notes = wb.create_sheet(t["notes_sheet"])
    notes.append([copy.IMPORT_TEMPLATE_INTROS.get(kind.value, t["intro"])])
    notes.append([])
    notes.append([t["column"], t["required"], t["what_to_enter"], t["example"]])
    for cell in notes[3]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
    for col in cols:
        notes.append([col.header, t["yes"] if col.required else t["no"], col.note, col.example])
    for letter, width in zip("ABCD", (22, 10, 80, 32), strict=True):
        notes.column_dimensions[letter].width = width
    for row in notes.iter_rows(min_row=4):
        row[2].alignment = Alignment(wrap_text=True, vertical="top")
    notes.freeze_panes = "A4"

    wb.properties.creator = "EximFlow"
    wb.properties.title = f"EximFlow {spec.kind.value} import template"
    wb.properties.created = FIXED_TIME
    wb.properties.modified = FIXED_TIME
    out = io.BytesIO()
    wb.save(out)
    data = _fixed_zip_times(out.getvalue())
    return RenderedTemplate(_filename(kind, ImportTemplateFormat.XLSX), XLSX_MEDIA, data)


CORE_PROPS = "docProps/core.xml"
_MODIFIED = re.compile(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)")
_FIXED_W3CDTF = FIXED_TIME.strftime("%Y-%m-%dT%H:%M:%SZ").encode()


def _fixed_zip_times(data: bytes) -> bytes:
    """The XLSX with every ZIP entry stamped FIXED_TIME. openpyxl stamps entries with the current
    time, and `save_workbook` overwrites `properties.modified` with it too (docProps/core.xml), so
    two renders a second apart would otherwise serve different bytes."""
    stamp = (
        FIXED_TIME.year,
        FIXED_TIME.month,
        FIXED_TIME.day,
        FIXED_TIME.hour,
        FIXED_TIME.minute,
        FIXED_TIME.second,
    )
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            entry = zipfile.ZipInfo(info.filename, date_time=stamp)
            entry.compress_type = info.compress_type
            entry.external_attr = info.external_attr
            body = src.read(info.filename)
            if info.filename == CORE_PROPS:
                body = _MODIFIED.sub(rb"\g<1>" + _FIXED_W3CDTF + rb"\g<2>", body)
            dst.writestr(entry, body)
    return out.getvalue()


def render(kind: ImportKind, fmt: ImportTemplateFormat) -> RenderedTemplate:
    if fmt is ImportTemplateFormat.CSV:
        return render_csv(kind)
    if fmt is ImportTemplateFormat.XLSX:
        return render_xlsx(kind)
    raise ValueError(f"{fmt.value} is not a file format")
