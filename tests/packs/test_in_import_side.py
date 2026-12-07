"""India import side (#345): bill-of-entry deadlines and the BCD + SWS + IGST chain computed with
real dates and amounts, register sources for the customs items, and the s.25(6) small-duty waiver
published as a parameter still to verify."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest

from app.packs.facts import FilingDeadline, TransportMode, levy_base
from app.packs.in_.facts import ADVANCE_FILINGS, CUSTOMS_VALUE_RULES
from app.packs.registry import get_pack
from app.services.calendars import filing_due
from scripts import verify_report as vr

IST = "Asia/Kolkata"
ARRIVAL = datetime(2026, 12, 10, 10, 0, tzinfo=ZoneInfo(IST))
OFFICIAL_URL = re.compile(r"https?://([^\s/)]+)")
READ_DATE = re.compile(r"read \d{4}-\d{2}-\d{2}")


def _official(url_host: str) -> bool:
    return url_host.endswith(".gov.in") or url_host.endswith(".nic.in")


def _boe_row(mode: TransportMode, origin: str, *, icd: bool = False) -> FilingDeadline:
    """The row of that mode whose origins contain the origin, else the mode's default row; an
    ICD import takes the ANY row for inland container depots (no selector in core, #345)."""
    (boe,) = [f for f in ADVANCE_FILINGS if f.code == "BILL_OF_ENTRY"]
    if icd:
        (row,) = [
            d
            for d in boe.deadlines
            if d.mode is TransportMode.ANY and d.variant == "inland_container_depot"
        ]
        return row
    rows = [d for d in boe.deadlines if d.mode is mode]
    for row in rows:
        if origin in row.origins:
            return row
    (default,) = [d for d in rows if d.variant == "default"]
    return default


def _due(text: str) -> datetime:
    return datetime.fromisoformat(text)


# ---------------------------------------------------------------------------------------------
# AC1: bill-of-entry deadlines by variant


@pytest.mark.parametrize(
    ("mode", "origin", "icd", "expected"),
    [
        (TransportMode.SEA, "DE", False, "2026-12-09T23:59:59+05:30"),
        (TransportMode.SEA, "BD", False, "2026-12-10T23:59:59+05:30"),
        (TransportMode.SEA, "LK", False, "2026-12-10T23:59:59+05:30"),
        (TransportMode.AIR, "DE", False, "2026-12-10T23:59:59+05:30"),
        (TransportMode.ROAD, "NP", False, "2026-12-10T23:59:59+05:30"),
        (TransportMode.ANY, "DE", True, "2026-12-09T23:59:59+05:30"),
    ],
)
def test_ac1_boe_deadlines_by_variant(
    mode: TransportMode, origin: str, icd: bool, expected: str
) -> None:
    row = _boe_row(mode, origin, icd=icd)
    due = filing_due(row, ARRIVAL, IST)
    assert due == _due(expected)
    assert due.isoformat() == expected
    assert due.utcoffset() == _due(expected).utcoffset()


def test_ac1_rows_picked_are_the_expected_variants() -> None:
    assert _boe_row(TransportMode.SEA, "DE").variant == "default"
    assert _boe_row(TransportMode.SEA, "BD").variant == "neighbouring_origin"
    assert _boe_row(TransportMode.ANY, "DE", icd=True).variant == "inland_container_depot"


# ---------------------------------------------------------------------------------------------
# AC2: CBIC's example, 10 % BCD + 28 % IGST = 42.08 % of the assessable value


def test_ac2_duty_computation_cbic_example() -> None:
    (rule,) = CUSTOMS_VALUE_RULES
    tariff = {"BCD": Decimal("10"), "IGST": Decimal("28")}
    value = Decimal("100000.0000")
    amounts: dict[str, Decimal] = {}
    bases: dict[str, Decimal] = {}
    for levy in rule.levies:
        if levy.code == "SWS":
            assert levy.rate == Decimal("10")
        rate = levy.rate if levy.rate is not None else tariff[levy.code]
        base = levy_base(
            levy, customs_value=value, earlier=amounts, origin="DE", export_country="DE"
        )
        bases[levy.code] = base
        amounts[levy.code] = (base * rate / Decimal(100)).quantize(Decimal("0.0001"))
    assert bases == {
        "BCD": Decimal("100000.0000"),
        "SWS": Decimal("10000.0000"),
        "IGST": Decimal("111000.0000"),
    }
    assert amounts == {
        "BCD": Decimal("10000.0000"),
        "SWS": Decimal("1000.0000"),
        "IGST": Decimal("31080.0000"),
    }
    total = sum(amounts.values(), Decimal(0))
    assert total == Decimal("42080.0000")
    assert total * Decimal(100) / value == Decimal("42.08")


# ---------------------------------------------------------------------------------------------
# AC3: every customs register item names an official source with its read date, or "not found on"

REGISTER_IDS = (
    "IN-SB-NUMBER",
    "IN-PORT-CODES",
    "IN-SCHEME-CODES",
    "IN-SB-TYPES",
    "IN-ITCHS-SCHEDULE-2",
    "IN-CUSTOMS-RECORD-RETENTION",
    "IN-WORKING-WEEK",
    "IN-COURIER-EXPORT-CAP",
)


def _has_official_source(source: str) -> bool:
    hosts = OFFICIAL_URL.findall(source)
    return any(_official(h.lower()) for h in hosts) and READ_DATE.search(source) is not None


@pytest.mark.parametrize("item_id", REGISTER_IDS)
def test_ac3_register_sources_present(item_id: str) -> None:
    items = {i.id: i for i in vr.load_register().items}
    assert item_id in items
    source = items[item_id].source
    assert _has_official_source(source) or "not found on" in source, item_id


def test_ac3_new_courier_item_is_anchored() -> None:
    _, result, _ = vr.build()
    assert result.marked_in.get("IN-COURIER-EXPORT-CAP")


# ---------------------------------------------------------------------------------------------
# AC4: the small-duty waiver (Customs Act s.25(6)) as a parameter, still to verify


def test_ac4_duty_waiver_parameter_to_verify() -> None:
    params = {p.key: p for p in get_pack("IN").parameters}
    assert "customs_duty_waiver_max" in params
    waiver = params["customs_duty_waiver_max"]
    assert waiver.value == "100"
    assert waiver.unit == "INR"
    assert waiver.verify
    assert any(_official((urlparse(s).hostname or "").lower()) for s in waiver.sources)
    # The parameters published before stay (append, not replace).
    assert len(params) >= 2
    items = {i.id: i for i in vr.load_register().items}
    assert "IN-CUSTOMS-DUTY-WAIVER" in items
    anchors = {a.data for a in items["IN-CUSTOMS-DUTY-WAIVER"].anchors if a.data}
    assert "pack:IN:parameter:customs_duty_waiver_max" in anchors
    _, result, _ = vr.build()
    assert "pack data `pack:IN:parameter:customs_duty_waiver_max`" in result.marked_in.get(
        "IN-CUSTOMS-DUTY-WAIVER", []
    )


def test_ac4_nothing_added_is_verified() -> None:
    from app.packs.facts import FactStatus
    from app.packs.in_.facts import CALENDAR, RETENTION

    (records,) = [r for r in RETENTION if r.code == "CUSTOMS_RECORDS"]
    assert records.provenance.status is FactStatus.TO_VERIFY
    assert all(c.provenance.status is FactStatus.TO_VERIFY for c in CALENDAR)
    assert "taxclue" not in " ".join(records.provenance.sources)
