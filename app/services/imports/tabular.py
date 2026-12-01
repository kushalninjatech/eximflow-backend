"""Read an uploaded .xlsx or .csv into headers + rows of strings, with size and shape limits."""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

XLSX_MAGIC = b"PK\x03\x04"
MAX_CELL_CHARS = 2000


class TabularError(ValueError):
    """A file we won't import. `code` is a key in `copy.IMPORTS`; `params` fill its template."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass(frozen=True, slots=True)
class DataRow:
    number: int  # spreadsheet row number (1-based, header included)
    cells: tuple[str | None, ...]


@dataclass(frozen=True, slots=True)
class Table:
    headers: tuple[str, ...]
    rows: tuple[DataRow, ...]

    def column(self, index: int) -> list[str]:
        return [c for r in self.rows if index < len(r.cells) and (c := r.cells[index])]


def cell_text(value: object) -> str | None:
    """A cell as text: integers without '.0', dates as ISO, blanks as None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        text = str(int(value)) if value.is_integer() else repr(value)
    elif isinstance(value, datetime):
        text = value.date().isoformat() if value.time() == time(0) else value.isoformat()
    elif isinstance(value, date):
        text = value.isoformat()
    elif isinstance(value, Decimal):
        text = format(value, "f")
    else:
        text = str(value)
    text = text.strip()
    return text[:MAX_CELL_CHARS] if text else None


def _shape(raw_rows: list[list[str | None]], *, max_rows: int, max_columns: int) -> Table:
    rows = [r for r in raw_rows]
    header_at = next((i for i, r in enumerate(rows) if any(c for c in r)), None)
    if header_at is None:
        raise TabularError("empty")
    header_cells = rows[header_at]
    width = max((i + 1 for i, c in enumerate(header_cells) if c), default=0)
    if width > max_columns:
        raise TabularError("too_many_columns", limit=max_columns)
    headers = tuple(
        (header_cells[i] if i < len(header_cells) else None) or f"Column {i + 1}"
        for i in range(width)
    )
    data: list[DataRow] = []
    for offset, row in enumerate(rows[header_at + 1 :], start=header_at + 2):
        cells = tuple((row[i] if i < len(row) else None) for i in range(width))
        if not any(cells):
            continue
        data.append(DataRow(offset, cells))
        if len(data) > max_rows:
            raise TabularError("too_many_rows", limit=max_rows)
    if not data:
        raise TabularError("empty")
    return Table(headers, tuple(data))


def _read_xlsx(data: bytes, *, max_rows: int, max_columns: int) -> Table:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise TabularError("unreadable") from exc
    try:
        sheet = workbook.worksheets[0]
        raw: list[list[str | None]] = []
        # +2: the header row, and one more to detect "too many rows".
        for row in sheet.iter_rows(values_only=True):
            raw.append([cell_text(v) for v in row[: max_columns + 1]])
            if len(raw) > max_rows + 50:
                break
    finally:
        workbook.close()
    return _shape(raw, max_rows=max_rows, max_columns=max_columns)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        return text
    return data.decode("cp1252", errors="replace")


def _read_csv(data: bytes, *, max_rows: int, max_columns: int) -> Table:
    text = _decode(data)
    sample = text[:20_000]
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    raw: list[list[str | None]] = []
    try:
        for row in csv.reader(io.StringIO(text), dialect):
            raw.append([cell_text(v) for v in row[: max_columns + 1]])
            if len(raw) > max_rows + 50:
                break
    except csv.Error as exc:
        raise TabularError("unreadable") from exc
    return _shape(raw, max_rows=max_rows, max_columns=max_columns)


def read_table(
    filename: str, data: bytes, *, max_bytes: int, max_rows: int, max_columns: int
) -> Table:
    if len(data) > max_bytes:
        raise TabularError("too_large", limit_mb=max_bytes // (1024 * 1024))
    if not data:
        raise TabularError("empty")
    name = filename.lower()
    if name.endswith(".xlsx"):
        if not data.startswith(XLSX_MAGIC):
            raise TabularError("unreadable")
        return _read_xlsx(data, max_rows=max_rows, max_columns=max_columns)
    if name.endswith((".csv", ".txt", ".tsv")):
        if data.startswith(XLSX_MAGIC):
            raise TabularError("unsupported_type")
        return _read_csv(data, max_rows=max_rows, max_columns=max_columns)
    # .xls (binary), .xlsm (macros) and anything else are refused.
    raise TabularError("unsupported_type")
