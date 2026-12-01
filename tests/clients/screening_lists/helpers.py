"""Synthetic fixtures for the list adapters (ADR 0234): recorded files under `fixtures/` and the
Australian XLSX, built here from rows in DFAT's column layout. Every name is invented."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import Workbook

from app.clients.screening_lists.au_dfat import AustraliaConsolidatedList
from app.clients.screening_lists.base import FetchedList, ScreeningListSource
from app.clients.screening_lists.ca_sema import CanadaAutonomousSanctionsList
from app.clients.screening_lists.ch_seco import SwissSanctionsList
from app.clients.screening_lists.eu_fsf import EuFinancialSanctionsFiles
from app.clients.screening_lists.uk_sanctions_list import UkSanctionsList
from app.clients.screening_lists.un_sc import UnSecurityCouncilList
from app.clients.screening_lists.us_csl import UsConsolidatedScreeningList
from app.core.screening_constants import ScreeningListCode

FIXTURES = Path(__file__).parent / "fixtures"
FETCHED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
LAST_MODIFIED = datetime(2026, 12, 1, 6, 40, 11, tzinfo=UTC)

AU_HEADER = (
    "Reference",
    "Name of Individual or Entity",
    "Type",
    "Name Type",
    "Alias Strength",
    "Date of Birth",
    "Place of Birth",
    "Citizenship",
    "Address",
    "Additional Information",
    "Listing Information",
    "IMO Number",
    "Committees",
    "Control Date",
    "Instrument of Designation",
    "Targeted Financial Sanction",
    "Travel Ban",
    "Arms Embargo",
    "Maritime Restriction",
)
type Row = tuple[object, ...]


def _xl(year: int, month: int, day: int) -> datetime:
    """Excel cells hold naive dates."""
    return datetime(year, month, day)  # noqa: DTZ001


AU_ROWS: tuple[Row, ...] = (
    (8001, "Zorvanthe Petrotrade LLC", "Entity", "Primary Name", None, None, None, None,
     "1 Example Street, Exampleville", "Synthetic entry for tests.", "Listed 2022",
     None, "Autonomous (Synthetic)", _xl(2026, 11, 20), "Synthetic Instrument 2022",
     True, False, False, False),
    ("8001a", "Zorvan Petro Trading", "Entity", "Alias", "Strong", None, None, None, None,
     None, None, None, "Autonomous (Synthetic)", _xl(2026, 11, 20), None, True, False,
     False, False),
    ("8001b", "ZPT", "Entity", "Alias", "Weak", None, None, None, None, None, None, None,
     "Autonomous (Synthetic)", _xl(2026, 11, 20), None, True, False, False, False),
    ("8001c", "Зорванте Петротрейд", "Entity", "Original Script", None, None, None, None, None,
     None, None, None, "Autonomous (Synthetic)", _xl(2026, 11, 20), None, True, False,
     False, False),
    (8002, "Ivanor Petrask SERGEYEV", "Individual", "Primary Name", None,
     _xl(1970, 1, 1), "Exampleville", "Examplestan", None, None, None, None,
     "1267 (Synthetic)", _xl(2026, 11, 27), None, True, True, False, False),
    ("8002a", "Ivanor Sergeev", "Individual", "Alias", "Strong", 1971, None, None, None, None,
     None, None, "1267 (Synthetic)", _xl(2026, 11, 27), None, True, True, False, False),
    (8003, "SYNTHETIC STAR", "Vessel", "Primary Name", None, None, None, None, None, None,
     None, "9999999", "Autonomous (Vessels)", _xl(2025, 6, 1), None, False, False, False,
     True),
    (None, None, None, None, None, None, None, None, None, None, None, None, None, None, None,
     None, None, None, None),
)  # fmt: skip


def au_xlsx(rows: Sequence[Row] = AU_ROWS, *, header: Sequence[str] = AU_HEADER) -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Consolidated List"
    sheet.append(list(header))
    for row in rows:
        sheet.append(list(row))
    out = io.BytesIO()
    book.save(out)
    return _with_modified(out.getvalue(), "2026-11-26T23:56:16Z")


def _with_modified(xlsx: bytes, stamp: str) -> bytes:
    """openpyxl stamps the save time into docProps/core.xml; pin it like DFAT's file."""
    src, out = zipfile.ZipFile(io.BytesIO(xlsx)), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/core.xml":
                data = re.sub(
                    rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)",
                    rb"\g<1>" + stamp.encode() + rb"\g<2>",
                    data,
                )
            dst.writestr(item, data)
    return out.getvalue()


def fixture_bytes(code: ScreeningListCode) -> bytes:
    if code is ScreeningListCode.AU_DFAT:
        return au_xlsx()
    name = {
        ScreeningListCode.US_CSL: "us_csl.json",
        ScreeningListCode.UK_SL: "uk_sl.xml",
        ScreeningListCode.UN_SC: "un_sc.xml",
        ScreeningListCode.EU_FSF: "eu_fsf.xml",
        ScreeningListCode.CA_SEMA: "ca_sema.xml",
        ScreeningListCode.CH_SECO: "ch_seco.xml",
    }[code]
    return (FIXTURES / name).read_bytes()


def fetched(content: bytes, *, last_modified: datetime | None = LAST_MODIFIED) -> FetchedList:
    return FetchedList(
        content=content,
        url="https://example.invalid/list",
        fetched_at=FETCHED_AT,
        last_modified=last_modified,
    )


def source(code: ScreeningListCode) -> ScreeningListSource:
    kw = {"timeout_s": 5.0, "max_bytes": 1024 * 1024}
    match code:
        case ScreeningListCode.US_CSL:
            return UsConsolidatedScreeningList(**kw)
        case ScreeningListCode.UK_SL:
            return UkSanctionsList(**kw)
        case ScreeningListCode.UN_SC:
            return UnSecurityCouncilList(**kw)
        case ScreeningListCode.EU_FSF:
            return EuFinancialSanctionsFiles(token="synthetic-token", **kw)
        case ScreeningListCode.CA_SEMA:
            return CanadaAutonomousSanctionsList(**kw)
        case ScreeningListCode.AU_DFAT:
            return AustraliaConsolidatedList(**kw)
        case ScreeningListCode.CH_SECO:
            return SwissSanctionsList(**kw)
    raise AssertionError(code)


REAL_LISTS = tuple(c for c in ScreeningListCode if c is not ScreeningListCode.FAKE)
