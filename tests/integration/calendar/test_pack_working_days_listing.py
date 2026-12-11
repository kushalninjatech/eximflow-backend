"""The workspace holiday list agrees with business-day maths on pack working days (#978).

A synthetic US calendar fact stands in for the pack (as tests/services/calendars/
test_pack_supplied_holidays.py does), so the test does not depend on any pack's research.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest

from app.packs.facts import HolidaySource, PackCalendar, PackHoliday, Weekday, to_verify
from app.services.calendars import business_days
from tests.integration.conftest import Workspace

URL = "/api/v1/calendar/holidays"
DAYS = "/api/v1/calendar/business-days"
JULY_5 = "2027-07-05"  # Monday: the package's Independence Day (observed)
PACK_ONLY = "2027-03-10"  # Wednesday: no package holiday


@pytest.fixture
def pack_calendar(monkeypatch: pytest.MonkeyPatch) -> PackCalendar:
    fact = PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="US",
        provenance=to_verify("https://example.test/gazette", what="synthetic"),
        extra_holidays=(PackHoliday(date(2027, 3, 10), "Pack Day"),),
        extra_working_days=(date(2027, 7, 5),),
    )

    class _Pack:
        def calendar_on(self, on: date) -> PackCalendar:
            return fact

    monkeypatch.setattr(business_days, "get_pack", lambda code: _Pack())
    return fact


async def _list(client: httpx.AsyncClient, ws: Workspace) -> list[dict[str, Any]]:
    r = await client.get(URL, params={"country": "US", "year": 2027}, headers=ws.headers())
    assert r.status_code == 200, r.text
    items: list[dict[str, Any]] = r.json()["items"]
    return items


async def _after(client: httpx.AsyncClient, ws: Workspace, start: str) -> str:
    r = await client.get(
        DAYS, params={"country": "US", "from": start, "days": 1}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    out: str = r.json()["date"]
    return out


async def test_ac4_pack_working_day_not_listed_as_holiday(
    client: httpx.AsyncClient, ws: Workspace, pack_calendar: PackCalendar
) -> None:
    items = await _list(client, ws)
    days = {(i["day"], i["source"]): i for i in items}
    # the package holiday the pack makes a working day is not listed, and the maths agree
    assert not [i for i in items if i["day"] == JULY_5]
    assert await _after(client, ws, "2027-07-02") == JULY_5
    # a pack-only holiday is listed as "library", and the maths skip it
    pack_day = days[(PACK_ONLY, "library")]
    assert (pack_day["name"], pack_day["kind"], pack_day["override_id"]) == ("Pack Day", None, None)
    assert await _after(client, ws, "2027-03-09") == "2027-03-11"
    # other package holidays are still listed
    assert days[("2027-12-24", "library")]["name"].startswith("Christmas")
    # a workspace override on the working day lists it anyway, as the workspace's
    r = await client.post(
        URL,
        json={"country": "US", "day": JULY_5, "kind": "add", "reason": "Port closed"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    july = [i for i in await _list(client, ws) if i["day"] == JULY_5]
    assert [(i["source"], i["kind"], i["name"]) for i in july] == [
        ("workspace", "add", "Port closed")
    ]
    assert await _after(client, ws, "2027-07-02") == "2027-07-06"
    listed = await client.get(URL, params={"country": "US", "year": 2027}, headers=ws.headers())
    (override,) = [o for o in listed.json()["overrides"] if o["day"] == JULY_5]
    assert override["effective"] is True


async def test_ac5_lists_stay_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, pack_calendar: PackCalendar
) -> None:
    r = await client.post(
        URL,
        json={"country": "US", "day": JULY_5, "kind": "add", "reason": "Other's closure"},
        headers=other_ws.headers(),
    )
    assert r.status_code == 201, r.text
    assert [i["source"] for i in await _list(client, other_ws) if i["day"] == JULY_5] == [
        "workspace"
    ]
    # workspace A sees neither B's override nor the package holiday on the pack working day
    mine = await client.get(URL, params={"country": "US", "year": 2027}, headers=ws.headers())
    assert mine.status_code == 200, mine.text
    assert not [i for i in mine.json()["items"] if i["day"] == JULY_5]
    assert not [o for o in mine.json()["overrides"] if o["day"] == JULY_5]
    assert await _after(client, ws, "2027-07-02") == JULY_5
    assert await _after(client, other_ws, "2027-07-02") == "2027-07-06"
