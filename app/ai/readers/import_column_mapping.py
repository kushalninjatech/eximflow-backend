"""Reader: which party/product field does each spreadsheet column hold? (Onboarding imports).

Spreadsheet headers and cells are customer-supplied, untrusted text, so they go through a
quarantined reader (ADR 0016) like any message. The output is a proposal a person confirms.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.import_column_mapping import ImportColumnMapping

MAX_SAMPLE_CHARS = 60


class ImportColumnMappingReader(Reader[ImportColumnMapping]):
    task: ClassVar[str] = "import_column_mapping"
    output_type = ImportColumnMapping


def column_listing(
    columns: Sequence[tuple[int, str, Sequence[str]]], *, ref: str | None = None
) -> UntrustedText:
    """`[index] header | v1 ; v2 ; v3` per line, samples cut short."""
    lines = []
    for index, header, samples in columns:
        values = " ; ".join(s[:MAX_SAMPLE_CHARS] for s in samples[:3])
        lines.append(f"[{index}] {header[:120]} | {values}")
    return UntrustedText(text="\n".join(lines), source="spreadsheet", ref=ref)


def mapping_input(
    kind: str, columns: Sequence[tuple[int, str, Sequence[str]]], *, ref: str | None = None
) -> ReaderInput:
    return ReaderInput(items=[column_listing(columns, ref=ref)], context={"import_kind": kind})
