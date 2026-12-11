"""A Word or Excel sample as text blocks for `template_from_sample` (#662, ADR 0712). Pure.

`.docx`: the body in order, paragraphs grouped into one block per run of paragraphs and one block
per table (cells joined with ` | `, one line per row). `.xlsx`: the first sheet's used range as
`A1: value` lines; a merged range gives only its top-left cell's value (the others are empty).
The text is the model's untrusted data; nothing here is stored.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

MAX_TEXT_CHARS: Final = 60_000  # the reader's own cap per block (`app/ai/readers/base.py`)
MAX_ROWS: Final = 500
MAX_COLUMNS: Final = 60


@dataclass(frozen=True, slots=True)
class SampleBlock:
    ref: str  # "para1", "table2", "sheet"
    text: str


class SampleUnreadableError(ValueError):
    """The file is not a readable `.docx` / `.xlsx`."""


class SampleTooLongError(ValueError):
    """More text than one sample may send."""


def _check_size(blocks: list[SampleBlock]) -> list[SampleBlock]:
    if sum(len(b.text) for b in blocks) > MAX_TEXT_CHARS:
        raise SampleTooLongError("the sample has more text than can be read at once")
    return blocks


def docx_blocks(data: bytes) -> list[SampleBlock]:
    try:
        return _check_size(_docx_blocks(data))
    except SampleTooLongError:
        raise
    except Exception as exc:  # a broken third-party file may fail anywhere inside the parser
        raise SampleUnreadableError("not a readable Word file") from exc


def _docx_blocks(data: bytes) -> list[SampleBlock]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    blocks: list[SampleBlock] = []
    paragraphs: list[str] = []
    counts = {"para": 0, "table": 0}

    def flush() -> None:
        if paragraphs:
            counts["para"] += 1
            blocks.append(SampleBlock(f"para{counts['para']}", "\n".join(paragraphs)))
            paragraphs.clear()

    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if text:
                paragraphs.append(text)
        elif isinstance(item, Table):
            flush()
            rows: list[str] = []
            for row in item.rows:
                cells: list[str] = []
                for cell in row.cells:
                    value = " ".join(cell.text.split())
                    # A merged cell repeats in every grid position it spans: print it once.
                    if not cells or cells[-1] != value:
                        cells.append(value)
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                counts["table"] += 1
                blocks.append(SampleBlock(f"table{counts['table']}", "\n".join(rows)))
    flush()
    return blocks


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == datetime.min.time() else str(value)
    if isinstance(value, date):
        return value.isoformat()
    return " ".join(str(value).split())


def xlsx_blocks(data: bytes) -> list[SampleBlock]:
    try:
        lines = _xlsx_lines(data)
    except Exception as exc:  # a broken third-party file may fail anywhere inside the parser
        raise SampleUnreadableError("not a readable Excel file") from exc
    return _check_size([SampleBlock("sheet", "\n".join(lines))] if lines else [])


def _xlsx_lines(data: bytes) -> list[str]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    lines: list[str] = []
    try:
        if not workbook.worksheets:
            return []
        sheet = workbook.worksheets[0]
        for r, row in enumerate(
            sheet.iter_rows(min_row=1, min_col=1, max_row=MAX_ROWS, values_only=True), start=1
        ):
            for c, value in enumerate(row[:MAX_COLUMNS], start=1):
                text = _cell_text(value)
                if text:
                    lines.append(f"{get_column_letter(c)}{r}: {text}")
    finally:
        workbook.close()
    return lines
