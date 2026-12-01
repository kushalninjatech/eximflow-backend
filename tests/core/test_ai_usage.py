"""Pure AI usage arithmetic (ADR 0214): meters, quantities, periods in the workspace's time zone,
overage, allowance state and idempotency keys."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.ai_features import AIFeature
from app.core.ai_usage import (
    METERS,
    AllowanceBehaviour,
    AllowanceStatus,
    Meter,
    allowance_status,
    candidate_periods,
    features_paused_by,
    format_period,
    is_paused,
    key_meter,
    meters_pausing,
    minutes_from_seconds,
    normalize_quantity,
    opaque,
    overage_for,
    parse_period,
    percent_used,
    period_bounds,
    period_of,
    shift_period,
    usage_key,
    zone,
)

D = Decimal


def test_nine_meters_each_with_a_unit_and_a_step() -> None:
    assert len(Meter) == 9
    assert set(METERS) == set(Meter)
    assert METERS[Meter.VOICE_MINUTES].quantum == D("0.1")
    assert all(s.quantum == 1 for m, s in METERS.items() if m is not Meter.VOICE_MINUTES)


def test_wired_meters_are_the_ones_this_wave_emits() -> None:
    wired = {m for m, s in METERS.items() if s.emitted}
    assert wired == {
        Meter.DOCUMENT_PAGES_READ,
        Meter.MESSAGES_ANALYSED,
        Meter.AUTONOMOUS_ACTIONS,
        Meter.ASSISTANT_QUESTIONS,
        Meter.TRACKED_CONTAINERS,
    }


def test_every_existing_feature_a_meter_pauses_is_a_real_feature_key() -> None:
    keys = {f.value for f in AIFeature}
    for meter in (Meter.DOCUMENT_PAGES_READ, Meter.MESSAGES_ANALYSED, Meter.ASSISTANT_QUESTIONS):
        assert set(METERS[meter].pauses) <= keys
    assert meters_pausing("document_reading") == (Meter.DOCUMENT_PAGES_READ,)
    assert meters_pausing("memory") == ()
    assert features_paused_by([Meter.AUTONOMOUS_ACTIONS]) == frozenset()
    assert "purser" in features_paused_by([Meter.ASSISTANT_QUESTIONS])


# ---------------------------------------------------------------- quantities


@pytest.mark.parametrize(
    ("meter", "value", "expected"),
    [
        (Meter.DOCUMENT_PAGES_READ, 3, D("3.0000")),
        (Meter.DOCUMENT_PAGES_READ, D("12"), D("12.0000")),
        (Meter.VOICE_MINUTES, D("2.3"), D("2.3000")),
        (Meter.VOICE_MINUTES, 4, D("4.0000")),
    ],
)
def test_quantities_are_exact_decimals(
    meter: Meter, value: Decimal | int, expected: Decimal
) -> None:
    got = normalize_quantity(meter, value)
    assert got == expected
    assert got.as_tuple().exponent == -4


@pytest.mark.parametrize(
    ("meter", "value"),
    [
        (Meter.DOCUMENT_PAGES_READ, 0),
        (Meter.DOCUMENT_PAGES_READ, -1),
        (Meter.DOCUMENT_PAGES_READ, D("1.5")),
        (Meter.VOICE_MINUTES, D("0.05")),
        (Meter.MESSAGES_ANALYSED, D("NaN")),
        (Meter.MESSAGES_ANALYSED, D("Infinity")),
        (Meter.MESSAGES_ANALYSED, D("1e20")),
    ],
)
def test_bad_quantities_are_refused(meter: Meter, value: Decimal | int) -> None:
    with pytest.raises(ValueError, match=r"usage quantity|steps of"):
        normalize_quantity(meter, value)


@pytest.mark.parametrize("value", [1.0, True, "3"])
def test_floats_bools_and_strings_are_not_quantities(value: object) -> None:
    with pytest.raises(TypeError):
        normalize_quantity(Meter.DOCUMENT_PAGES_READ, value)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("seconds", "minutes"),
    [(1, D("0.1")), (6, D("0.1")), (7, D("0.2")), (60, D("1.0")), (61, D("1.1")), (90, D("1.5"))],
)
def test_voice_minutes_round_up_to_a_tenth(seconds: int, minutes: Decimal) -> None:
    assert minutes_from_seconds(seconds) == minutes
    normalize_quantity(Meter.VOICE_MINUTES, minutes_from_seconds(seconds))


def test_a_zero_duration_is_refused() -> None:
    with pytest.raises(ValueError, match="positive"):
        minutes_from_seconds(0)


# ---------------------------------------------------------------- overage and allowance state


@pytest.mark.parametrize(
    ("before", "qty", "included", "over"),
    [
        ("0", "3", None, "0"),
        ("0", "3", "10", "0"),
        ("8", "3", "10", "1"),
        ("10", "3", "10", "3"),
        ("15", "3", "10", "3"),
        ("7", "3", "10", "0"),
        ("0", "3", "0", "3"),
    ],
)
def test_overage_is_the_part_beyond_the_allowance(
    before: str, qty: str, included: str | None, over: str
) -> None:
    assert overage_for(D(before), D(qty), D(included) if included else None) == D(over)


@given(
    before=st.decimals(min_value=0, max_value=10_000, places=0),
    qty=st.decimals(min_value=1, max_value=500, places=0),
    included=st.one_of(st.none(), st.decimals(min_value=0, max_value=10_000, places=0)),
)
def test_overage_never_exceeds_the_quantity_or_goes_negative(
    before: Decimal, qty: Decimal, included: Decimal | None
) -> None:
    over = overage_for(before, qty, included)
    assert D(0) <= over <= qty
    if included is not None and before + qty <= included:
        assert over == 0


def test_summed_overage_equals_usage_beyond_the_allowance() -> None:
    """Recording one item at a time, the overage adds up to max(0, total - included)."""
    included, used, total_over = D(10), D(0), D(0)
    for qty in (D(4), D(4), D(4), D(4)):
        total_over += overage_for(used, qty, included)
        used += qty
    assert total_over == used - included == D(6)


@pytest.mark.parametrize(
    ("used", "included", "status"),
    [
        ("5", None, AllowanceStatus.NO_ALLOWANCE),
        ("0", "10", AllowanceStatus.WITHIN),
        ("7.9999", "10", AllowanceStatus.WITHIN),
        ("8", "10", AllowanceStatus.WARNING),
        ("9.9", "10", AllowanceStatus.WARNING),
        ("10", "10", AllowanceStatus.EXHAUSTED),
        ("0", "0", AllowanceStatus.EXHAUSTED),
    ],
)
def test_allowance_status(used: str, included: str | None, status: AllowanceStatus) -> None:
    assert allowance_status(D(used), D(included) if included else None) is status


def test_only_a_pause_allowance_that_is_used_up_pauses() -> None:
    pause, cont = AllowanceBehaviour.PAUSE, AllowanceBehaviour.CONTINUE
    assert is_paused(D(10), D(10), pause)
    assert is_paused(D(0), D(0), pause)
    assert not is_paused(D(9), D(10), pause)
    assert not is_paused(D(50), D(10), cont)
    assert not is_paused(D(50), None, pause)


def test_percent_used_rounds_down() -> None:
    assert percent_used(D("9.99"), D(10)) == 99
    assert percent_used(D(10), D(10)) == 100
    assert percent_used(D(25), D(10)) == 250
    assert percent_used(D(1), None) is None
    assert percent_used(D(0), D(0)) == 100


# ---------------------------------------------------------------- periods and time zones


@pytest.mark.parametrize(
    ("at", "tz", "period"),
    [
        # 31 Jan 20:00 UTC is already 1 Feb 01:30 in India.
        (datetime(2027, 1, 31, 20, 0, tzinfo=UTC), "Asia/Kolkata", date(2027, 2, 1)),
        (datetime(2027, 1, 31, 20, 0, tzinfo=UTC), "UTC", date(2027, 1, 1)),
        # 1 Feb 03:00 UTC is still 31 Jan in California.
        (datetime(2027, 2, 1, 3, 0, tzinfo=UTC), "America/Los_Angeles", date(2027, 1, 1)),
        (datetime(2027, 2, 1, 3, 0, tzinfo=UTC), "Europe/Berlin", date(2027, 2, 1)),
        # The year turns over in Auckland 13 hours early.
        (datetime(2026, 12, 31, 11, 0, tzinfo=UTC), "Pacific/Auckland", date(2027, 1, 1)),
        (datetime(2026, 12, 31, 11, 0, tzinfo=UTC), "Pacific/Pago_Pago", date(2026, 12, 1)),
        # An unknown zone counts in UTC.
        (datetime(2027, 1, 31, 23, 59, tzinfo=UTC), "Mars/Olympus", date(2027, 1, 1)),
        (datetime(2027, 1, 31, 23, 59, tzinfo=UTC), None, date(2027, 1, 1)),
    ],
)
def test_period_is_the_local_calendar_month(at: datetime, tz: str | None, period: date) -> None:
    assert period_of(at, tz) == period
    start, end = period_bounds(period, tz)
    assert start <= at < end


def test_naive_times_are_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        period_of(datetime(2027, 1, 1), "UTC")  # noqa: DTZ001


def test_period_bounds_follow_local_midnight_and_dst() -> None:
    start, end = period_bounds(date(2027, 3, 1), "Europe/Berlin")
    assert start == datetime(2027, 2, 28, 23, 0, tzinfo=UTC)  # CET, UTC+1
    assert end == datetime(2027, 3, 31, 22, 0, tzinfo=UTC)  # CEST from 28 Mar, UTC+2
    start, end = period_bounds(date(2027, 2, 1), "Asia/Kolkata")
    assert start == datetime(2027, 1, 31, 18, 30, tzinfo=UTC)
    assert end - start == timedelta(days=28)


@given(
    at=st.datetimes(
        min_value=datetime(2020, 1, 1),  # noqa: DTZ001
        max_value=datetime(2035, 12, 31),  # noqa: DTZ001
        timezones=st.just(UTC),
    ),
    tz=st.sampled_from(
        ["UTC", "Asia/Kolkata", "America/Los_Angeles", "Pacific/Kiritimati", "Etc/GMT+12"]
    ),
)
def test_every_instant_falls_in_exactly_its_period(at: datetime, tz: str) -> None:
    period = period_of(at, tz)
    start, end = period_bounds(period, tz)
    assert start <= at < end
    assert period in candidate_periods(at)
    # The previous and next periods tile the line without gaps.
    assert period_bounds(shift_period(period, -1), tz)[1] == start
    assert period_bounds(shift_period(period, 1), tz)[0] == end


@pytest.mark.parametrize(
    ("period", "months", "expected"),
    [
        (date(2027, 1, 1), -1, date(2026, 12, 1)),
        (date(2027, 12, 1), 1, date(2028, 1, 1)),
        (date(2027, 5, 1), 0, date(2027, 5, 1)),
        (date(2027, 5, 1), -17, date(2025, 12, 1)),
    ],
)
def test_shift_period(period: date, months: int, expected: date) -> None:
    assert shift_period(period, months) == expected


def test_periods_parse_and_format() -> None:
    assert parse_period("2027-01") == date(2027, 1, 1)
    assert format_period(date(2027, 1, 1)) == "2027-01"
    for bad in ("2027-13", "2027-1", "27-01", "1999-01", "2027-01-01", ""):
        with pytest.raises(ValueError, match="looks like"):
            parse_period(bad)


def test_zone_falls_back_to_utc() -> None:
    assert str(zone("Asia/Kolkata")) == "Asia/Kolkata"
    assert str(zone("../etc/passwd")) == "UTC"
    assert str(zone("")) == "UTC"


# ---------------------------------------------------------------- idempotency keys


def test_keys_are_built_from_ids_and_start_with_their_meter() -> None:
    run = uuid.UUID("01890000-0000-7000-8000-000000000001")
    key = usage_key(Meter.DOCUMENT_PAGES_READ, "extraction_run", run)
    assert key == f"document_pages_read:extraction_run:{run}"
    assert key_meter(key) is Meter.DOCUMENT_PAGES_READ
    month = usage_key(Meter.TRACKED_CONTAINERS, run, date(2027, 2, 1))
    assert month.endswith(":2027-02")
    assert usage_key(Meter.ASSISTANT_QUESTIONS, 7).endswith(":7")
    assert key_meter("nope:1") is None
    assert key_meter("document_pages_read") is None
    assert key_meter("document_pages_read:") is None


@pytest.mark.parametrize("part", ["has space", "a/b", "ä", "", "x" * 65, "Dear Sir, pay now"])
def test_free_text_never_goes_into_a_key(part: str) -> None:
    with pytest.raises(ValueError, match="unsafe"):
        usage_key(Meter.MESSAGES_ANALYSED, part)


def test_key_needs_parts_and_has_a_length_cap() -> None:
    with pytest.raises(ValueError, match="at least one part"):
        usage_key(Meter.MESSAGES_ANALYSED)
    with pytest.raises(TypeError):
        usage_key(Meter.MESSAGES_ANALYSED, True)
    with pytest.raises(ValueError, match="too long"):
        usage_key(Meter.MESSAGES_ANALYSED, *(["x" * 60] * 4))


def test_opaque_tokens_are_stable_and_hide_the_value() -> None:
    assert opaque("MSCU1234565") == opaque(" mscu1234565 ")
    assert "MSCU" not in opaque("MSCU1234565")
    assert len(opaque("MSCU1234565")) == 24
