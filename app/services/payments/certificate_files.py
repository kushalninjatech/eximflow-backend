"""Reading an uploaded certificate file into headers and rows of text (ADR 0104): DGFT JSON (read
with exact decimals), CSV or XLSX. The country pack's reader then decides what the columns mean.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal

from app.services.imports.tabular import XLSX_MAGIC, TabularError, cell_text, read_table

MAX_COLUMNS = 60
ACCEPTED = (".json", ".xlsx", ".csv", ".txt", ".tsv")


class CertificateFileError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class CertificateFile:
    format: str  # json, csv or xlsx
    headers: tuple[str, ...]
    rows: tuple[tuple[int, tuple[str | None, ...]], ...]


def _json_text(value: object) -> str | None:
    if value is None or isinstance(value, dict | list):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f")
    return cell_text(value)


def _records(payload: object) -> list[dict[str, object]]:
    """The certificate objects of a JSON document: a list of them, one of them, or an envelope
    whose list value holds them."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                return list(value)
        return [payload]
    return []


def _read_json(data: bytes, *, max_rows: int) -> CertificateFile:
    try:
        payload = json.loads(data.decode("utf-8-sig"), parse_float=Decimal)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CertificateFileError("unreadable", "the JSON is not valid") from exc
    records = _records(payload)
    if not records:
        raise CertificateFileError("empty", "no certificates in the JSON")
    if len(records) > max_rows:
        raise CertificateFileError("too_many_rows", f"more than {max_rows} certificates")
    headers: list[str] = []
    for record in records:
        for key in record:
            if key not in headers and len(headers) < MAX_COLUMNS:
                headers.append(key)
    rows = tuple(
        (n, tuple(_json_text(record.get(h)) for h in headers))
        for n, record in enumerate(records, start=1)
    )
    return CertificateFile("json", tuple(headers), rows)


def read_certificate_file(
    filename: str, data: bytes, *, max_bytes: int, max_rows: int
) -> CertificateFile:
    if not data:
        raise CertificateFileError("empty", "the file is empty")
    if len(data) > max_bytes:
        raise CertificateFileError("too_large", f"larger than {max_bytes // (1024 * 1024)} MB")
    if data.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] in (b"{", b"["):
        return _read_json(data, max_rows=max_rows)
    name = filename.lower().rsplit("/", 1)[-1]
    is_xlsx = data.startswith(XLSX_MAGIC)
    if "." in name and not name.endswith(ACCEPTED):
        raise CertificateFileError("unsupported_type", "upload JSON, CSV or XLSX")
    if not is_xlsx and b"\x00" in data[:4096]:
        raise CertificateFileError("unreadable", "this isn't a text or XLSX file")
    if not name.endswith((".xlsx", ".csv", ".txt", ".tsv")):
        name = "upload.xlsx" if is_xlsx else "upload.csv"
    try:
        table = read_table(
            name, data, max_bytes=max_bytes, max_rows=max_rows, max_columns=MAX_COLUMNS
        )
    except TabularError as exc:
        raise CertificateFileError(exc.code, exc.code.replace("_", " ")) from exc
    return CertificateFile(
        "xlsx" if is_xlsx else "csv",
        table.headers,
        tuple((row.number, row.cells) for row in table.rows),
    )
