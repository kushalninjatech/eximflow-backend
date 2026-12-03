"""Import templates (ADR 0106 §6): rendered from the kind specs, readable by our own importer, and
mapped completely without AI."""

from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook

from app.core import copy
from app.core.integration_constants import ImportKind, ImportTemplateFormat
from app.schemas.imports import ImportTemplate
from app.services.import_service import ImportService
from app.services.imports.kinds import label, spec_for
from app.services.imports.mapping import deterministic_proposal
from app.services.imports.tabular import read_table
from app.services.imports.templates import (
    CSV_MEDIA,
    XLSX_MEDIA,
    columns,
    render,
    render_csv,
    render_xlsx,
)

KINDS = list(ImportKind)


def _read(filename: str, data: bytes):  # type: ignore[no-untyped-def]
    return read_table(filename, data, max_bytes=5 * 1024 * 1024, max_rows=10, max_columns=60)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("fmt", [ImportTemplateFormat.XLSX, ImportTemplateFormat.CSV])
def test_template_reads_back_as_headers_and_the_example_row(
    kind: ImportKind, fmt: ImportTemplateFormat
) -> None:
    rendered = render(kind, fmt)
    assert rendered.filename == f"eximflow-{kind.value}-template.{fmt.value}"
    table = _read(rendered.filename, rendered.data)
    spec = spec_for(kind)
    assert list(table.headers) == [label(f.field) for f in spec.fields]
    assert len(table.rows) == 1
    assert table.rows[0].number == 2
    assert [c or "" for c in table.rows[0].cells] == [f.example for f in spec.fields]


@pytest.mark.parametrize("kind", KINDS)
def test_a_template_maps_every_column_without_ai(kind: ImportKind) -> None:
    rendered = render_xlsx(kind)
    table = _read(rendered.filename, rendered.data)
    samples = {i: table.column(i) for i in range(len(table.headers))}
    proposal = deterministic_proposal(table.headers, samples, kind)
    assert [p.field for p in proposal] == [f.field for f in spec_for(kind).fields]
    assert not any(p.needs_ai for p in proposal)


def test_xlsx_has_a_notes_sheet_with_what_to_enter() -> None:
    rendered = render_xlsx(ImportKind.PARTIES)
    assert rendered.media_type == XLSX_MEDIA
    wb = load_workbook(io.BytesIO(rendered.data), read_only=True)
    assert wb.sheetnames == ["Parties", copy.IMPORT_TEMPLATES["notes_sheet"]]
    notes = list(wb[copy.IMPORT_TEMPLATES["notes_sheet"]].iter_rows(values_only=True))
    assert notes[0][0] == copy.IMPORT_TEMPLATES["intro"]
    assert notes[2][:4] == ("Column", "Required", "What to enter", "Example")
    by_header = {row[0]: row for row in notes[3:]}
    assert by_header["Company name"][1] == "Yes"
    assert by_header["Country"][1] == "Yes"
    assert by_header["Short name"][1] is None
    assert by_header["Tax ID"][2] == copy.IMPORT_FIELD_NOTES["parties"]["tax_id"]
    assert len(by_header) == len(spec_for(ImportKind.PARTIES).fields)
    wb.close()


def test_required_headers_are_bold() -> None:
    wb = load_workbook(io.BytesIO(render_xlsx(ImportKind.PRODUCTS).data))
    sheet = wb.worksheets[0]
    bold = {c.value for c in sheet[1] if c.font.bold}
    assert bold == {"SKU", "Product name"}


@pytest.mark.parametrize("kind", KINDS)
def test_templates_are_byte_stable(kind: ImportKind) -> None:
    assert render_xlsx(kind).data == render_xlsx(kind).data
    assert render_csv(kind).data == render_csv(kind).data


def test_xlsx_bytes_do_not_depend_on_the_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # The XLSX is a ZIP whose entries carry a modification time; renders seconds apart (here 10 s,
    # across ZIP's 2-second resolution) must still serve the same bytes.
    import time

    monkeypatch.setattr(time, "time", lambda: 1_767_225_600.0)
    first = render_xlsx(ImportKind.CONTACTS).data
    monkeypatch.setattr(time, "time", lambda: 1_767_225_610.0)
    second = render_xlsx(ImportKind.CONTACTS).data
    assert first == second


def test_csv_is_utf8_with_a_bom_and_quotes_commas() -> None:
    rendered = render_csv(ImportKind.PRODUCTS)
    assert rendered.media_type == CSV_MEDIA
    assert rendered.data.startswith(b"\xef\xbb\xbf")
    text = rendered.data.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("SKU,Product name,Description")
    assert '"Machine cleaned, 99% purity"' in text


def test_json_is_not_a_file_format() -> None:
    with pytest.raises(ValueError, match="not a file format"):
        render(ImportKind.PARTIES, ImportTemplateFormat.JSON)


def test_the_json_template_lists_the_columns() -> None:
    result = ImportService.render_template(ImportKind.CONTACTS, ImportTemplateFormat.JSON)
    assert isinstance(result, ImportTemplate)
    assert [f.field for f in result.fields] == [c.field for c in columns(ImportKind.CONTACTS)]
    assert result.mapping_required == ["contact_name"]
    assert result.mapping_one_of == [["legal_name", "tax_id"]]
    assert result.ai_mapping is False
    contact = next(f for f in result.fields if f.field == "contact_name")
    assert (contact.header, contact.required) == ("Contact person", True)
    parties = ImportService.render_template(ImportKind.PARTIES, ImportTemplateFormat.JSON)
    assert isinstance(parties, ImportTemplate)
    assert parties.ai_mapping is True
    assert parties.mapping_one_of == []


def test_file_formats_come_back_rendered() -> None:
    result = ImportService.render_template(ImportKind.PRODUCTS, ImportTemplateFormat.CSV)
    assert not isinstance(result, ImportTemplate)
    assert result.filename.endswith(".csv")


def test_xlsx_core_properties_do_not_depend_on_the_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # openpyxl's save_workbook stamps `properties.modified` with datetime.now(); the template must
    # still serve the same bytes on either side of a second boundary.
    import datetime as real
    import zipfile

    import openpyxl.writer.excel as excel

    class Clock(real.datetime):
        at = real.datetime(2026, 3, 1, 12, 0, 0, tzinfo=real.UTC)

        @classmethod
        def now(cls, tz: real.tzinfo | None = None) -> Clock:  # type: ignore[override]
            return cls.fromtimestamp(cls.at.timestamp(), tz)

    fake = type("FakeDatetimeModule", (), {"datetime": Clock, "timezone": real.timezone})
    monkeypatch.setattr(excel, "datetime", fake)
    first = render_xlsx(ImportKind.CONTACTS).data
    Clock.at = Clock.at + real.timedelta(seconds=1)
    second = render_xlsx(ImportKind.CONTACTS).data
    assert first == second
    with zipfile.ZipFile(io.BytesIO(first)) as z:
        assert b">2026-01-01T00:00:00Z</dcterms:modified>" in z.read("docProps/core.xml")
