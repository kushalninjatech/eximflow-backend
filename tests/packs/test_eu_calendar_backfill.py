"""EU launch states' calendars include the official national holidays for 2026 and 2027 (#997).

The tables are copied from the official lists (read 2026-12-12), not from the code. Only weekdays
matter for business-day maths; weekend holidays are left out. The tests check the official days
are included (the package may hold more), and that the pack adds a date only where the package
lacks it.
"""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import urlparse

import pytest

from app.packs.eu.calendar import MEMBER_STATE_CALENDAR
from app.packs.facts import FactStatus
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for

# DE: StVO §30(4), the holidays listed without a Land restriction
# (https://www.gesetze-im-internet.de/stvo_2013/__30.html); 3 October also Einigungsvertrag art. 2(2)
# (https://www.gesetze-im-internet.de/einigvtr/art_2.html).
DE_2026 = (
    (date(2026, 1, 1), "Neujahr"),
    (date(2026, 4, 3), "Karfreitag"),
    (date(2026, 4, 6), "Ostermontag"),
    (date(2026, 5, 1), "Tag der Arbeit"),
    (date(2026, 5, 14), "Christi Himmelfahrt"),
    (date(2026, 5, 25), "Pfingstmontag"),
    (date(2026, 12, 25), "1. Weihnachtstag"),
)
DE_2027 = (
    (date(2027, 1, 1), "Neujahr"),
    (date(2027, 3, 26), "Karfreitag"),
    (date(2027, 3, 29), "Ostermontag"),
    (date(2027, 5, 6), "Christi Himmelfahrt"),
    (date(2027, 5, 17), "Pfingstmontag"),
)
# NL: rijksoverheid.nl, officiële feestdagen 2026 and 2027
# (https://www.rijksoverheid.nl/onderwerpen/arbeidsovereenkomst-en-cao/vraag-en-antwoord/officiele-feestdagen).
NL_2026 = (
    (date(2026, 1, 1), "Nieuwjaarsdag"),
    (date(2026, 4, 3), "Goede Vrijdag"),
    (date(2026, 4, 6), "Tweede paasdag"),
    (date(2026, 4, 27), "Koningsdag"),
    (date(2026, 5, 5), "Bevrijdingsdag"),
    (date(2026, 5, 14), "Hemelvaartsdag"),
    (date(2026, 5, 25), "Tweede pinksterdag"),
    (date(2026, 12, 25), "Eerste kerstdag"),
)
NL_2027 = (
    (date(2027, 1, 1), "Nieuwjaarsdag"),
    (date(2027, 3, 26), "Goede Vrijdag"),
    (date(2027, 3, 29), "Tweede paasdag"),
    (date(2027, 4, 27), "Koningsdag"),
    (date(2027, 5, 5), "Bevrijdingsdag"),
    (date(2027, 5, 6), "Hemelvaartsdag"),
    (date(2027, 5, 17), "Tweede pinksterdag"),
)
# FR: service-public.gouv.fr, jours fériés, cas général
# (https://www.service-public.gouv.fr/particuliers/vosdroits/F2405).
FR_2026 = (
    (date(2026, 1, 1), "Jour de l'An"),
    (date(2026, 4, 6), "Lundi de Pâques"),
    (date(2026, 5, 1), "Journée internationale des travailleurs"),
    (date(2026, 5, 8), "Victoire 1945"),
    (date(2026, 5, 14), "Ascension"),
    (date(2026, 5, 25), "Lundi de Pentecôte"),
    (date(2026, 7, 14), "Fête nationale"),
    (date(2026, 11, 11), "Armistice 1918"),
    (date(2026, 12, 25), "Noël"),
)
FR_2027 = (
    (date(2027, 1, 1), "Jour de l'An"),
    (date(2027, 3, 29), "Lundi de Pâques"),
    (date(2027, 5, 6), "Ascension"),
    (date(2027, 5, 17), "Lundi de Pentecôte"),
    (date(2027, 7, 14), "Fête nationale"),
    (date(2027, 11, 1), "Toussaint"),
    (date(2027, 11, 11), "Armistice 1918"),
)
# IT: Legge 260/1949 art. 2 as amended (normattiva.it): Legge 54/1977, DPR 792/1985 (Epiphany),
# Legge 336/2000 (2 June), Legge 151/2025 (4 October, in force 1 January 2026).
IT_2026 = (
    (date(2026, 1, 1), "Capodanno"),
    (date(2026, 1, 6), "Epifania"),
    (date(2026, 4, 6), "Lunedì dopo Pasqua"),
    (date(2026, 5, 1), "Festa del lavoro"),
    (date(2026, 6, 2), "Festa della Repubblica"),
    (date(2026, 12, 8), "Immacolata Concezione"),
    (date(2026, 12, 25), "Natale"),
)
IT_2027 = (
    (date(2027, 1, 1), "Capodanno"),
    (date(2027, 1, 6), "Epifania"),
    (date(2027, 3, 29), "Lunedì dopo Pasqua"),
    (date(2027, 6, 2), "Festa della Repubblica"),
    (date(2027, 10, 4), "San Francesco d'Assisi"),
    (date(2027, 11, 1), "Ognissanti"),
    (date(2027, 12, 8), "Immacolata Concezione"),
)
# ES: días inhábiles "en todo el territorio nacional", Secretaría de Estado de Función Pública:
# 2026 BOE-A-2025-23702 (https://www.boe.es/buscar/doc.php?id=BOE-A-2025-23702),
# 2027 BOE-A-2026-23826 (https://www.boe.es/buscar/doc.php?id=BOE-A-2026-23826).
ES_2026 = (
    (date(2026, 1, 1), "Año Nuevo"),
    (date(2026, 1, 6), "Epifanía del Señor"),
    (date(2026, 4, 3), "Viernes Santo"),
    (date(2026, 5, 1), "Fiesta del Trabajo"),
    (date(2026, 10, 12), "Fiesta Nacional de España"),
    (date(2026, 12, 8), "Inmaculada Concepción"),
    (date(2026, 12, 25), "Natividad del Señor"),
)
ES_2027 = (
    (date(2027, 1, 1), "Año Nuevo"),
    (date(2027, 1, 6), "Epifanía del Señor"),
    (date(2027, 3, 26), "Viernes Santo"),
    (date(2027, 10, 12), "Fiesta Nacional de España"),
    (date(2027, 11, 1), "Todos los Santos"),
    (date(2027, 12, 6), "Día de la Constitución"),
    (date(2027, 12, 8), "Inmaculada Concepción"),
)

OFFICIAL = {
    ("DE", 2026): DE_2026,
    ("DE", 2027): DE_2027,
    ("NL", 2026): NL_2026,
    ("NL", 2027): NL_2027,
    ("FR", 2026): FR_2026,
    ("FR", 2027): FR_2027,
    ("IT", 2026): IT_2026,
    ("IT", 2027): IT_2027,
    ("ES", 2026): ES_2026,
    ("ES", 2027): ES_2027,
}
STATES = ("DE", "NL", "FR", "IT", "ES")
CASES = sorted(OFFICIAL)


def _weekday_holidays(country: str, year: int) -> set[date]:
    cal = calendar_for(country, date(year, 1, 1))
    day, end, found = date(year, 1, 1), date(year, 12, 31), set()
    while day <= end:
        if day.weekday() < 5 and not cal.is_business_day(day):
            found.add(day)
        day += timedelta(days=1)
    return found


@pytest.mark.parametrize(("country", "year"), CASES)
def test_ac1_official_weekday_holidays_are_non_business_days(country: str, year: int) -> None:
    table = OFFICIAL[(country, year)]
    assert all(d.weekday() < 5 and d.year == year for d, _ in table)
    assert {d for d, _ in table} <= _weekday_holidays(country, year)
    assert calendar_for(country, date(year, 6, 1)).holidays_known


def test_ac1_nl_liberation_day_every_year() -> None:
    for day in (date(2026, 5, 5), date(2027, 5, 5)):
        cal = calendar_for("NL", day)
        assert not cal.is_business_day(day)
        assert cal.holiday_name(day) == "Liberation Day"
    # Example: one business day after Monday 4 May 2026 is Wednesday 6 May
    nl = calendar_for("NL", date(2026, 5, 4))
    assert nl.add_business_days(date(2026, 5, 4), 1) == date(2026, 5, 6)


def test_ac1_regional_and_abolished_days_stay_business_days() -> None:
    assert calendar_for("ES", date(2026, 4, 2)).is_business_day(date(2026, 4, 2))  # regional
    assert calendar_for("IT", date(2026, 11, 4)).is_business_day(date(2026, 11, 4))  # L. 54/1977
    assert calendar_for("DE", date(2026, 6, 4)).is_business_day(date(2026, 6, 4))  # Land only
    assert calendar_for("DE", date(2026, 5, 5)).is_business_day(date(2026, 5, 5))  # NL only


def test_ac2_only_nl_has_its_own_calendar_row() -> None:
    assert {c.member_state for c in MEMBER_STATE_CALENDAR} == {"NL"}
    union = get_pack("EU").calendar[0]
    assert union.member_state is None
    assert not union.extra_holidays
    assert not union.extra_working_days
    for state in STATES:
        fact = get_pack(state).calendar_on(date(2026, 6, 1))
        assert fact is not None
        assert fact.holiday_country == state
        assert fact.member_state == (state if state == "NL" else None)


def test_ac3_nl_extras_are_named_cited_unverified_and_in_the_note() -> None:
    fact = get_pack("NL").calendar_on(date(2026, 6, 1))
    assert fact is not None
    official = {d: name for (c, _), table in OFFICIAL.items() if c == "NL" for d, name in table}
    assert {h.day for h in fact.extra_holidays} == {date(2026, 5, 5), date(2027, 5, 5)}
    for h in fact.extra_holidays:
        assert official[h.day] == "Bevrijdingsdag"
        assert h.name == "Liberation Day"
    assert fact.extra_working_days == ()
    assert fact.status is FactStatus.TO_VERIFY
    hosts = {urlparse(s).hostname or "" for s in fact.provenance.sources}
    assert "www.rijksoverheid.nl" in hosts
    # The note names every date the package lacks or holds only in a non-public category.
    notes = " ".join(fact.notes)
    for text in ("5 May 2026", "5 May 2027", "optional"):
        assert text in notes
