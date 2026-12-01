"""Import templates rendered from the kind specs (ADR 0106): XLSX, CSV and the field list.

The data sheet (the first sheet, the one imports read) has the headers and one example row; the
XLSX "Notes" sheet says what each column takes. Output is deterministic (fixed workbook times), so
the same build always serves the same bytes.
"""

from __future__ import annotations

import csv
import io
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
ZIP_TIME = (2026, 1, 1, 0, 0, 0)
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
    return RenderedTemplate(
        _filename(kind, ImportTemplateFormat.XLSX), XLSX_MEDIA, _fixed_zip_times(out.getvalue())
    )


def _fixed_zip_times(data: bytes) -> bytes:
    """openpyxl stamps each zip entry with the current second; rewrite them with one fixed time
    so two renders straddling a second are still the same bytes."""
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=ZIP_TIME)
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = info.external_attr
            target.writestr(fixed, source.read(info.filename))
    return out.getvalue()


def render(kind: ImportKind, fmt: ImportTemplateFormat) -> RenderedTemplate:
    if fmt is ImportTemplateFormat.CSV:
        return render_csv(kind)
    if fmt is ImportTemplateFormat.XLSX:
        return render_xlsx(kind)
    raise ValueError(f"{fmt.value} is not a file format")
