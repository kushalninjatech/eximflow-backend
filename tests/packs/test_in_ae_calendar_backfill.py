"""India and UAE calendars match the official holiday lists for 2026 and 2027 (#978).

The tables are copied from the official lists (read 2026-12-11), not from the code. Only weekdays
matter for business-day maths; weekend holidays are left out of the tables.
"""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import urlparse

import pytest

from app.packs.facts import FactStatus, PackCalendar
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for

# India: Central Government administrative offices in Delhi/New Delhi.
# 2026: DoPT O.M. F.No.12/2/2023-JCA of 3 July 2025, Annexure-I
# (https://roup.esic.gov.in/attachments/circularfile/DOPR_Office_Memorandum_English_1764568540.pdf),
# with 14 April added by DoPT O.M. F.No.12/4/2020-JCA of 9 April 2026
# (https://www.icmr.gov.in/icmrobject/uploads/Circular/1775813407_drbmambedkarjayanti2026.pdf) and
# Id-ul-Zuha moved from 27 to 28 May (PIB, 22 May 2026,
# https://www.pib.gov.in/PressReleasePage.aspx?PRID=2264022).
IN_2026 = (
    (date(2026, 1, 26), "Republic Day"),
    (date(2026, 3, 4), "Holi"),
    (date(2026, 3, 26), "Ram Navami"),
    (date(2026, 3, 31), "Mahavir Jayanti"),
    (date(2026, 4, 3), "Good Friday"),
    (date(2026, 4, 14), "Birthday of Dr. B.R. Ambedkar"),  # O.M. of 9 April 2026
    (date(2026, 5, 1), "Budha Purnima"),
    (date(2026, 5, 28), "Id-ul-Zuha (Bakrid)"),  # PIB, 22 May 2026
    (date(2026, 6, 26), "Muharram"),
    (date(2026, 8, 26), "Milad-un-Nabi or Id-e-Milad (Birthday of Prophet Mohammad)"),
    (date(2026, 9, 4), "Janmashtami (Vaishnva)"),
    (date(2026, 10, 2), "Mahatma Gandhi's Birthday"),
    (date(2026, 10, 20), "Dussehra"),
    (date(2026, 11, 24), "Guru Nanak's Birthday"),
    (date(2026, 12, 25), "Christmas Day"),
)
# 2027: DoPT O.M. F.No.12/2/2023-JCA of 16 July 2026, Annexure-I
# (https://utilities.cept.gov.in/dop/pdfbind.ashx?id=15435, Department of Posts copy).
IN_2027 = (
    (date(2027, 1, 26), "Republic Day"),
    (date(2027, 3, 10), "Id-ul-Fitr"),
    (date(2027, 3, 23), "Holi"),
    (date(2027, 3, 26), "Good Friday"),
    (date(2027, 4, 15), "Ram Navami"),
    (date(2027, 4, 19), "Mahavir Jayanti"),
    (date(2027, 5, 17), "Id-ul-Zuha (Bakrid)"),
    (date(2027, 5, 20), "Budha Purnima"),
    (date(2027, 6, 16), "Muharram"),
    (date(2027, 8, 25), "Janmashtami (Vaishnav)"),
    (date(2027, 10, 29), "Diwali (Deepavali)"),
)

# UAE: Cabinet Resolution No. 27 of 2024 (u.ae public holidays), dated by the federal government's
# 2026 announcements (FAHR). 2027 is absent: no official list is published yet (items still to
# verify, register AE-WORKING-WEEK).
AE_2026 = (
    # https://www.fahr.gov.ae/en/news/fahr-announces-new-year-2026-holiday-for-the-federal-government/
    (date(2026, 1, 1), "New Year"),
    # FAHR Circular No. 2 of 2026: Eid Al Fitr 19-22 March (22 March is a Sunday)
    (date(2026, 3, 19), "Eid Al Fitr"),
    (date(2026, 3, 20), "Eid Al Fitr"),
    # FAHR, 12 May 2026: Arafat Day and Eid Al Adha 25-29 May for federal offices; the
    # resolution's four days (Arafat Day + three Eid days) are taken as 26-29 May, still to
    # verify (register AE-WORKING-WEEK)
    (date(2026, 5, 26), "Arafat Day"),
    (date(2026, 5, 27), "Eid Al Adha"),
    (date(2026, 5, 28), "Eid Al Adha"),
    (date(2026, 5, 29), "Eid Al Adha"),
    # Hijri New Year: python-holidays' date; no official announcement was read (to verify)
    (date(2026, 6, 15), "Hijri New Year"),
    # FAHR Circular No. 11 of 2026
    (date(2026, 8, 28), "Prophet Mohammed's Birthday"),
    # u.ae: "National Day - 2 and 3 December (2 days)"; FAHR's 4 Dec is federal offices only
    (date(2026, 12, 2), "National Day"),
    (date(2026, 12, 3), "National Day"),
)

OFFICIAL = {
    ("IN", 2026): IN_2026,
    ("IN", 2027): IN_2027,
    ("AE", 2026): AE_2026,
}


def _weekday_holidays(country: str, year: int) -> set[date]:
    cal = calendar_for(country, date(year, 1, 1))
    day, end, found = date(year, 1, 1), date(year, 12, 31), set()
    while day <= end:
        if day.weekday() < 5 and not cal.is_business_day(day):
            found.add(day)
        day += timedelta(days=1)
    return found


def _fact(country: str) -> PackCalendar:
    fact = get_pack(country).calendar_on(date(2026, 1, 1))
    assert fact is not None
    return fact


@pytest.mark.parametrize("year", [2026, 2027])
def test_ac1_in_weekday_holidays_match_the_official_list(year: int) -> None:
    table = OFFICIAL[("IN", year)]
    assert all(d.weekday() < 5 and d.year == year for d, _ in table)
    assert _weekday_holidays("IN", year) == {d for d, _ in table}


def test_ac1_in_moved_and_dropped_days_are_business_days() -> None:
    cal26 = calendar_for("IN", date(2026, 1, 1))
    assert cal26.is_business_day(date(2026, 5, 27))  # Bakrid moved to the 28th
    assert cal26.holiday_name(date(2026, 5, 28)) == "Id-ul-Zuha (Bakrid)"
    cal27 = calendar_for("IN", date(2027, 1, 1))
    assert cal27.is_business_day(date(2027, 3, 22))  # Holi is on the 23rd in 2027
    assert cal27.is_business_day(date(2027, 4, 14))  # not on the 2027 list
    assert cal27.holiday_name(date(2027, 3, 23)) == "Holi"
    assert cal27.holiday_name(date(2027, 4, 19)) == "Mahavir Jayanti"
    # Example from the ticket: one business day after Friday 19 Mar 2027 is Monday 22 Mar
    assert cal27.add_business_days(date(2027, 3, 19), 1) == date(2027, 3, 22)
    assert cal27.add_business_days(date(2027, 3, 22), 1) == date(2027, 3, 24)


@pytest.mark.parametrize("year", [2026])
def test_ac2_ae_weekday_holidays_match_the_official_list(year: int) -> None:
    table = OFFICIAL[("AE", year)]
    assert all(d.weekday() < 5 and d.year == year for d, _ in table)
    assert _weekday_holidays("AE", year) == {d for d, _ in table}
    cal = calendar_for("AE", date(year, 1, 1))
    assert cal.is_business_day(date(2026, 5, 25))  # federal offices only
    assert cal.is_business_day(date(2026, 12, 4))  # federal offices only


def test_ac2_ae_2027_has_no_pack_dates_until_an_official_list() -> None:
    fact = _fact("AE")
    assert not any(h.day.year == 2027 for h in fact.extra_holidays)
    assert not any(d.year == 2027 for d in fact.extra_working_days)
    assert any("2027" in n and "no official list" in n for n in fact.notes)


@pytest.mark.parametrize("country", ["IN", "AE"])
def test_ac3_extras_are_named_cited_and_unverified(country: str) -> None:
    fact = _fact(country)
    official = {d: name for (c, _), table in OFFICIAL.items() if c == country for d, name in table}
    for h in fact.extra_holidays:
        assert h.day.year in (2026, 2027)
        assert h.name == official[h.day]  # the official English name
    for d in fact.extra_working_days:
        assert d.year in (2026, 2027)
        assert d.weekday() < 5  # never a weekend day
        assert d not in official
    for year in (2026, 2027):
        assert calendar_for(country, date(year, 6, 1)).holidays_known
    assert fact.status is FactStatus.TO_VERIFY
    assert fact.provenance.status is FactStatus.TO_VERIFY
    hosts = {urlparse(s).hostname or "" for s in fact.provenance.sources}
    assert any(h.endswith((".gov.in", ".gov.ae")) for h in hosts)


def test_ac3_in_has_the_expected_differences() -> None:
    fact = _fact("IN")
    assert {h.day for h in fact.extra_holidays} >= {
        date(2026, 5, 28),
        date(2027, 3, 23),
        date(2027, 4, 19),
    }
    assert set(fact.extra_working_days) >= {
        date(2026, 5, 27),
        date(2027, 3, 22),
        date(2027, 4, 14),
    }
    assert any("Delhi/New Delhi" in n for n in fact.notes)
