"""European Union: member-state calendars where the official holiday list differs from the
`holidays` package (#997, after #970 and #978).

The union-wide row in `app/packs/eu/facts.py` (Saturday-Sunday weekend, each member state's
holidays from the package) stays as it is. The launch states' national lists for 2026 and 2027
were read on 2026-12-12 and compared, weekday by weekday, with the package (0.109):

- DE: the nine holidays StVO §30(4) lists without a Land restriction (3 October also by
  Einigungsvertrag art. 2(2)) match the package. Land holidays (Corpus Christi, Reformation Day,
  All Saints' Day, ...) are workspace overrides.
- FR: the eleven jours fériés (service-public.gouv.fr, cas général) match. Alsace-Moselle's Good
  Friday and 26 December are workspace overrides.
- IT: Legge 260/1949 art. 2 as amended (Legge 54/1977, Legge 336/2000, Legge 151/2025 adding
  4 October from 1 January 2026) matches.
- ES: the national días inhábiles of the Secretaría de Estado de Función Pública calendars for 2026
  and 2027 (Ley 39/2015 art. 30.7) match. Regional days are workspace overrides.
- NL: the official list (rijksoverheid.nl) has Liberation Day, 5 May, every year; the package holds
  it only in its "optional" category (public only in the lustrum years 2025 and 2030), so this
  module adds it for 2026 and 2027.

Each row is `to_verify` (TICKET_STANDARD §10); register entries EU-NL-CALENDAR and EU-WORKING-WEEK.
"""

# TODO(verify): NL Liberation Day and Good Friday as non-business days for customs and tax
# deadlines (Algemene termijnenwet art. 3 could not be read from here), #997.

from __future__ import annotations

from datetime import date
from typing import Final

from app.packs.facts import HolidaySource, PackCalendar, PackHoliday, Weekday, to_verify

# rijksoverheid.nl, "Welke dagen zijn officiële feestdagen in Nederland?": lists 2026 and 2027,
# including "Bevrijdingsdag: dinsdag 5 mei 2026" and "Bevrijdingsdag: woensdag 5 mei 2027".
NL_OFFICIAL_HOLIDAYS: Final = (
    "https://www.rijksoverheid.nl/onderwerpen/arbeidsovereenkomst-en-cao/vraag-en-antwoord/"
    "officiele-feestdagen"
)
# ondernemersplein.overheid.nl (KVK, government business portal): the 2026 list, and "Bevrijdingsdag
# (5 mei) is een officiële feestdag, maar uw werknemers zijn niet standaard vrij".
NL_OFFICIAL_HOLIDAYS_BUSINESS: Final = "https://ondernemersplein.overheid.nl/officiele-feestdagen/"
NL_READ: Final = (
    "rijksoverheid.nl and ondernemersplein.overheid.nl, officiële feestdagen 2026 and 2027, "
    "accessed 2026-12-12"
)

MEMBER_STATE_CALENDAR: Final = (
    PackCalendar(
        member_state="NL",
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country=None,  # the member state's own; set by `for_member_state`
        notes=(
            "Public holidays are the Dutch government's official list (officiële feestdagen): "
            "New Year's Day, Good Friday, Easter Sunday and Monday, King's Day, Liberation Day "
            "(5 May), Ascension Day, Whit Sunday and Monday, Christmas Day and Boxing Day. No law "
            "makes them days off; collective agreements decide.",
            "Liberation Day is on the official list every year; the holidays package holds it "
            "only in its optional category outside the lustrum years (2025, 2030). The pack adds "
            "Tuesday 5 May 2026 and Wednesday 5 May 2027.",
        ),
        provenance=to_verify(
            "https://pypi.org/project/holidays/",
            NL_OFFICIAL_HOLIDAYS,
            NL_OFFICIAL_HOLIDAYS_BUSINESS,
            NL_READ,
            what=(
                "Customs broker, Netherlands: confirm Liberation Day (5 May) and Good Friday count "
                "as non-business days for customs and tax deadlines under the Algemene "
                "termijnenwet (art. 3 could not be read from here), and the Saturday-Sunday "
                "weekend."
            ),
        ),
        extra_holidays=(
            PackHoliday(date(2026, 5, 5), "Liberation Day"),
            PackHoliday(date(2027, 5, 5), "Liberation Day"),
        ),
    ),
)
