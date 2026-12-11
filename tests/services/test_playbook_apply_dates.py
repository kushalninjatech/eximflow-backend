"""Playbook due dates and anchor dates (TSK-04, ADR 0390): pure functions, no database."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from zoneinfo import ZoneInfo

from app.core.record_constants import PlaybookAnchor
from app.models.shipment import Booking, Milestone, Shipment
from app.services.playbook_apply_service import anchor_dates, dedupe_key, resolve_due

KOLKATA = ZoneInfo("Asia/Kolkata")
BERLIN = ZoneInfo("Europe/Berlin")
UTC_ZONE = ZoneInfo("UTC")


def at(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_ac2_ten_ist_on_the_local_day_before() -> None:
    # 05:00Z is 10:30 IST on 10 Dec; the day before at 10:00 IST is 04:30Z on 9 Dec.
    assert resolve_due(at(2026, 12, 10, 5), -1, 10, KOLKATA) == at(2026, 12, 9, 4, 30)


def test_the_local_day_not_the_utc_day_counts() -> None:
    # 20:00Z on 10 Dec is already 11 Dec in Kolkata (01:30): +0 days at 09:00 IST is 11 Dec 03:30Z.
    assert resolve_due(at(2026, 12, 10, 20), 0, 9, KOLKATA) == at(2026, 12, 11, 3, 30)


def test_a_dst_crossing_offset_keeps_the_local_hour() -> None:
    # 28 Mar 2026 is CET (UTC+1); 5 days later, 2 Apr, is CEST (UTC+2): 10:00 local both times.
    assert resolve_due(at(2026, 3, 28, 12), 0, 10, BERLIN) == at(2026, 3, 28, 9)
    assert resolve_due(at(2026, 3, 28, 12), 5, 10, BERLIN) == at(2026, 4, 2, 8)


def test_no_anchor_no_date_and_a_naive_anchor_is_utc() -> None:
    assert resolve_due(None, -1, 10, UTC_ZONE) is None
    naive = datetime(2026, 12, 10, 5)  # noqa: DTZ001
    assert resolve_due(naive, 2, 7, UTC_ZONE) == at(2026, 12, 12, 7)


def _shipment(**kw: Any) -> Shipment:
    return cast(Shipment, SimpleNamespace(**{"etd": None, "eta": None, **kw}))


def _booking(**kw: Any) -> Booking:
    values: dict[str, Any] = dict.fromkeys(
        ("confirmed_at", "si_cutoff", "vgm_cutoff", "cy_cutoff", "etd", "eta")
    )
    return cast(Booking, SimpleNamespace(**{**values, **kw}))


def test_anchors_come_from_the_current_booking() -> None:
    booking = _booking(
        confirmed_at=at(2026, 12, 1),
        si_cutoff=at(2026, 12, 5),
        vgm_cutoff=at(2026, 12, 6),
        cy_cutoff=at(2026, 12, 7),
        etd=at(2026, 12, 8),
        eta=at(2026, 12, 28),
    )
    delivered = cast(Milestone, SimpleNamespace(actual_at=at(2027, 1, 2)))
    got = anchor_dates(_shipment(etd=at(2026, 12, 9)), booking, delivered)
    assert got == {
        PlaybookAnchor.BOOKING_CONFIRMED: at(2026, 12, 1),
        PlaybookAnchor.SI_CUTOFF: at(2026, 12, 5),
        PlaybookAnchor.VGM_CUTOFF: at(2026, 12, 6),
        PlaybookAnchor.CY_CUTOFF: at(2026, 12, 7),
        PlaybookAnchor.ETD: at(2026, 12, 8),
        PlaybookAnchor.ETA: at(2026, 12, 28),
        PlaybookAnchor.DELIVERED: at(2027, 1, 2),
    }


def test_etd_and_eta_fall_back_to_the_shipment() -> None:
    shipment = _shipment(etd=at(2026, 12, 9), eta=at(2026, 12, 30))
    for booking in (None, _booking()):
        got = anchor_dates(shipment, booking, None)
        assert got[PlaybookAnchor.ETD] == at(2026, 12, 9)
        assert got[PlaybookAnchor.ETA] == at(2026, 12, 30)
        assert got[PlaybookAnchor.SI_CUTOFF] is None
        assert got[PlaybookAnchor.DELIVERED] is None


def test_a_delivered_milestone_without_an_actual_time_is_unknown() -> None:
    delivered = cast(Milestone, SimpleNamespace(actual_at=None))
    assert anchor_dates(_shipment(), None, delivered)[PlaybookAnchor.DELIVERED] is None


def test_the_dedupe_key_names_playbook_and_step() -> None:
    import uuid

    p, s = uuid.uuid4(), uuid.uuid4()
    assert dedupe_key(p, s) == f"playbook:{p}:{s}"
