"""The time zone a port keeps its clocks in (ADR 0280).

`ports.time_zone` is filled by the reference seed from the UN/LOCODE coordinates. A port without
coordinates has none, and callers fall back to one zone for the whole country, which is only
approximate for countries that span several zones. Pure: no DB, no clock.
"""

from __future__ import annotations

from functools import lru_cache

from timezonefinder import TimezoneFinder

from app.core.delivery import COUNTRY_TIME_ZONES
from app.models.reference import Port

_FALLBACK_ZONE = "UTC"

# Generated from the IANA zone.tab (country -> its zones); update when tzdata adds zones.
_COUNTRY_ZONES: dict[str, frozenset[str]] = {
    "AD": frozenset({"Europe/Andorra"}),
    "AE": frozenset({"Asia/Dubai"}),
    "AF": frozenset({"Asia/Kabul"}),
    "AG": frozenset({"America/Antigua"}),
    "AI": frozenset({"America/Anguilla"}),
    "AL": frozenset({"Europe/Tirane"}),
    "AM": frozenset({"Asia/Yerevan"}),
    "AO": frozenset({"Africa/Luanda"}),
    "AQ": frozenset(
        {
            "Antarctica/Casey",
            "Antarctica/Davis",
            "Antarctica/DumontDUrville",
            "Antarctica/Mawson",
            "Antarctica/McMurdo",
            "Antarctica/Palmer",
            "Antarctica/Rothera",
            "Antarctica/Syowa",
            "Antarctica/Troll",
            "Antarctica/Vostok",
        }
    ),
    "AR": frozenset(
        {
            "America/Argentina/Buenos_Aires",
            "America/Argentina/Catamarca",
            "America/Argentina/Cordoba",
            "America/Argentina/Jujuy",
            "America/Argentina/La_Rioja",
            "America/Argentina/Mendoza",
            "America/Argentina/Rio_Gallegos",
            "America/Argentina/Salta",
            "America/Argentina/San_Juan",
            "America/Argentina/San_Luis",
            "America/Argentina/Tucuman",
            "America/Argentina/Ushuaia",
        }
    ),
    "AS": frozenset({"Pacific/Pago_Pago"}),
    "AT": frozenset({"Europe/Vienna"}),
    "AU": frozenset(
        {
            "Antarctica/Macquarie",
            "Australia/Adelaide",
            "Australia/Brisbane",
            "Australia/Broken_Hill",
            "Australia/Darwin",
            "Australia/Eucla",
            "Australia/Hobart",
            "Australia/Lindeman",
            "Australia/Lord_Howe",
            "Australia/Melbourne",
            "Australia/Perth",
            "Australia/Sydney",
        }
    ),
    "AW": frozenset({"America/Aruba"}),
    "AX": frozenset({"Europe/Mariehamn"}),
    "AZ": frozenset({"Asia/Baku"}),
    "BA": frozenset({"Europe/Sarajevo"}),
    "BB": frozenset({"America/Barbados"}),
    "BD": frozenset({"Asia/Dhaka"}),
    "BE": frozenset({"Europe/Brussels"}),
    "BF": frozenset({"Africa/Ouagadougou"}),
    "BG": frozenset({"Europe/Sofia"}),
    "BH": frozenset({"Asia/Bahrain"}),
    "BI": frozenset({"Africa/Bujumbura"}),
    "BJ": frozenset({"Africa/Porto-Novo"}),
    "BL": frozenset({"America/St_Barthelemy"}),
    "BM": frozenset({"Atlantic/Bermuda"}),
    "BN": frozenset({"Asia/Brunei"}),
    "BO": frozenset({"America/La_Paz"}),
    "BQ": frozenset({"America/Kralendijk"}),
    "BR": frozenset(
        {
            "America/Araguaina",
            "America/Bahia",
            "America/Belem",
            "America/Boa_Vista",
            "America/Campo_Grande",
            "America/Cuiaba",
            "America/Eirunepe",
            "America/Fortaleza",
            "America/Maceio",
            "America/Manaus",
            "America/Noronha",
            "America/Porto_Velho",
            "America/Recife",
            "America/Rio_Branco",
            "America/Santarem",
            "America/Sao_Paulo",
        }
    ),
    "BS": frozenset({"America/Nassau"}),
    "BT": frozenset({"Asia/Thimphu"}),
    "BW": frozenset({"Africa/Gaborone"}),
    "BY": frozenset({"Europe/Minsk"}),
    "BZ": frozenset({"America/Belize"}),
    "CA": frozenset(
        {
            "America/Atikokan",
            "America/Blanc-Sablon",
            "America/Cambridge_Bay",
            "America/Creston",
            "America/Dawson",
            "America/Dawson_Creek",
            "America/Edmonton",
            "America/Fort_Nelson",
            "America/Glace_Bay",
            "America/Goose_Bay",
            "America/Halifax",
            "America/Inuvik",
            "America/Iqaluit",
            "America/Moncton",
            "America/Rankin_Inlet",
            "America/Regina",
            "America/Resolute",
            "America/St_Johns",
            "America/Swift_Current",
            "America/Toronto",
            "America/Vancouver",
            "America/Whitehorse",
            "America/Winnipeg",
        }
    ),
    "CC": frozenset({"Indian/Cocos"}),
    "CD": frozenset({"Africa/Kinshasa", "Africa/Lubumbashi"}),
    "CF": frozenset({"Africa/Bangui"}),
    "CG": frozenset({"Africa/Brazzaville"}),
    "CH": frozenset({"Europe/Zurich"}),
    "CI": frozenset({"Africa/Abidjan"}),
    "CK": frozenset({"Pacific/Rarotonga"}),
    "CL": frozenset(
        {"America/Coyhaique", "America/Punta_Arenas", "America/Santiago", "Pacific/Easter"}
    ),
    "CM": frozenset({"Africa/Douala"}),
    "CN": frozenset({"Asia/Shanghai", "Asia/Urumqi"}),
    "CO": frozenset({"America/Bogota"}),
    "CR": frozenset({"America/Costa_Rica"}),
    "CU": frozenset({"America/Havana"}),
    "CV": frozenset({"Atlantic/Cape_Verde"}),
    "CW": frozenset({"America/Curacao"}),
    "CX": frozenset({"Indian/Christmas"}),
    "CY": frozenset({"Asia/Famagusta", "Asia/Nicosia"}),
    "CZ": frozenset({"Europe/Prague"}),
    "DE": frozenset({"Europe/Berlin", "Europe/Busingen"}),
    "DJ": frozenset({"Africa/Djibouti"}),
    "DK": frozenset({"Europe/Copenhagen"}),
    "DM": frozenset({"America/Dominica"}),
    "DO": frozenset({"America/Santo_Domingo"}),
    "DZ": frozenset({"Africa/Algiers"}),
    "EC": frozenset({"America/Guayaquil", "Pacific/Galapagos"}),
    "EE": frozenset({"Europe/Tallinn"}),
    "EG": frozenset({"Africa/Cairo"}),
    "EH": frozenset({"Africa/El_Aaiun"}),
    "ER": frozenset({"Africa/Asmara"}),
    "ES": frozenset({"Africa/Ceuta", "Atlantic/Canary", "Europe/Madrid"}),
    "ET": frozenset({"Africa/Addis_Ababa"}),
    "FI": frozenset({"Europe/Helsinki"}),
    "FJ": frozenset({"Pacific/Fiji"}),
    "FK": frozenset({"Atlantic/Stanley"}),
    "FM": frozenset({"Pacific/Chuuk", "Pacific/Kosrae", "Pacific/Pohnpei"}),
    "FO": frozenset({"Atlantic/Faroe"}),
    "FR": frozenset({"Europe/Paris"}),
    "GA": frozenset({"Africa/Libreville"}),
    "GB": frozenset({"Europe/London"}),
    "GD": frozenset({"America/Grenada"}),
    "GE": frozenset({"Asia/Tbilisi"}),
    "GF": frozenset({"America/Cayenne"}),
    "GG": frozenset({"Europe/Guernsey"}),
    "GH": frozenset({"Africa/Accra"}),
    "GI": frozenset({"Europe/Gibraltar"}),
    "GL": frozenset(
        {"America/Danmarkshavn", "America/Nuuk", "America/Scoresbysund", "America/Thule"}
    ),
    "GM": frozenset({"Africa/Banjul"}),
    "GN": frozenset({"Africa/Conakry"}),
    "GP": frozenset({"America/Guadeloupe"}),
    "GQ": frozenset({"Africa/Malabo"}),
    "GR": frozenset({"Europe/Athens"}),
    "GS": frozenset({"Atlantic/South_Georgia"}),
    "GT": frozenset({"America/Guatemala"}),
    "GU": frozenset({"Pacific/Guam"}),
    "GW": frozenset({"Africa/Bissau"}),
    "GY": frozenset({"America/Guyana"}),
    "HK": frozenset({"Asia/Hong_Kong"}),
    "HN": frozenset({"America/Tegucigalpa"}),
    "HR": frozenset({"Europe/Zagreb"}),
    "HT": frozenset({"America/Port-au-Prince"}),
    "HU": frozenset({"Europe/Budapest"}),
    "ID": frozenset({"Asia/Jakarta", "Asia/Jayapura", "Asia/Makassar", "Asia/Pontianak"}),
    "IE": frozenset({"Europe/Dublin"}),
    "IL": frozenset({"Asia/Jerusalem"}),
    "IM": frozenset({"Europe/Isle_of_Man"}),
    "IN": frozenset({"Asia/Kolkata"}),
    "IO": frozenset({"Indian/Chagos"}),
    "IQ": frozenset({"Asia/Baghdad"}),
    "IR": frozenset({"Asia/Tehran"}),
    "IS": frozenset({"Atlantic/Reykjavik"}),
    "IT": frozenset({"Europe/Rome"}),
    "JE": frozenset({"Europe/Jersey"}),
    "JM": frozenset({"America/Jamaica"}),
    "JO": frozenset({"Asia/Amman"}),
    "JP": frozenset({"Asia/Tokyo"}),
    "KE": frozenset({"Africa/Nairobi"}),
    "KG": frozenset({"Asia/Bishkek"}),
    "KH": frozenset({"Asia/Phnom_Penh"}),
    "KI": frozenset({"Pacific/Kanton", "Pacific/Kiritimati", "Pacific/Tarawa"}),
    "KM": frozenset({"Indian/Comoro"}),
    "KN": frozenset({"America/St_Kitts"}),
    "KP": frozenset({"Asia/Pyongyang"}),
    "KR": frozenset({"Asia/Seoul"}),
    "KW": frozenset({"Asia/Kuwait"}),
    "KY": frozenset({"America/Cayman"}),
    "KZ": frozenset(
        {
            "Asia/Almaty",
            "Asia/Aqtau",
            "Asia/Aqtobe",
            "Asia/Atyrau",
            "Asia/Oral",
            "Asia/Qostanay",
            "Asia/Qyzylorda",
        }
    ),
    "LA": frozenset({"Asia/Vientiane"}),
    "LB": frozenset({"Asia/Beirut"}),
    "LC": frozenset({"America/St_Lucia"}),
    "LI": frozenset({"Europe/Vaduz"}),
    "LK": frozenset({"Asia/Colombo"}),
    "LR": frozenset({"Africa/Monrovia"}),
    "LS": frozenset({"Africa/Maseru"}),
    "LT": frozenset({"Europe/Vilnius"}),
    "LU": frozenset({"Europe/Luxembourg"}),
    "LV": frozenset({"Europe/Riga"}),
    "LY": frozenset({"Africa/Tripoli"}),
    "MA": frozenset({"Africa/Casablanca"}),
    "MC": frozenset({"Europe/Monaco"}),
    "MD": frozenset({"Europe/Chisinau"}),
    "ME": frozenset({"Europe/Podgorica"}),
    "MF": frozenset({"America/Marigot"}),
    "MG": frozenset({"Indian/Antananarivo"}),
    "MH": frozenset({"Pacific/Kwajalein", "Pacific/Majuro"}),
    "MK": frozenset({"Europe/Skopje"}),
    "ML": frozenset({"Africa/Bamako"}),
    "MM": frozenset({"Asia/Yangon"}),
    "MN": frozenset({"Asia/Hovd", "Asia/Ulaanbaatar"}),
    "MO": frozenset({"Asia/Macau"}),
    "MP": frozenset({"Pacific/Saipan"}),
    "MQ": frozenset({"America/Martinique"}),
    "MR": frozenset({"Africa/Nouakchott"}),
    "MS": frozenset({"America/Montserrat"}),
    "MT": frozenset({"Europe/Malta"}),
    "MU": frozenset({"Indian/Mauritius"}),
    "MV": frozenset({"Indian/Maldives"}),
    "MW": frozenset({"Africa/Blantyre"}),
    "MX": frozenset(
        {
            "America/Bahia_Banderas",
            "America/Cancun",
            "America/Chihuahua",
            "America/Ciudad_Juarez",
            "America/Hermosillo",
            "America/Matamoros",
            "America/Mazatlan",
            "America/Merida",
            "America/Mexico_City",
            "America/Monterrey",
            "America/Ojinaga",
            "America/Tijuana",
        }
    ),
    "MY": frozenset({"Asia/Kuala_Lumpur", "Asia/Kuching"}),
    "MZ": frozenset({"Africa/Maputo"}),
    "NA": frozenset({"Africa/Windhoek"}),
    "NC": frozenset({"Pacific/Noumea"}),
    "NE": frozenset({"Africa/Niamey"}),
    "NF": frozenset({"Pacific/Norfolk"}),
    "NG": frozenset({"Africa/Lagos"}),
    "NI": frozenset({"America/Managua"}),
    "NL": frozenset({"Europe/Amsterdam"}),
    "NO": frozenset({"Europe/Oslo"}),
    "NP": frozenset({"Asia/Kathmandu"}),
    "NR": frozenset({"Pacific/Nauru"}),
    "NU": frozenset({"Pacific/Niue"}),
    "NZ": frozenset({"Pacific/Auckland", "Pacific/Chatham"}),
    "OM": frozenset({"Asia/Muscat"}),
    "PA": frozenset({"America/Panama"}),
    "PE": frozenset({"America/Lima"}),
    "PF": frozenset({"Pacific/Gambier", "Pacific/Marquesas", "Pacific/Tahiti"}),
    "PG": frozenset({"Pacific/Bougainville", "Pacific/Port_Moresby"}),
    "PH": frozenset({"Asia/Manila"}),
    "PK": frozenset({"Asia/Karachi"}),
    "PL": frozenset({"Europe/Warsaw"}),
    "PM": frozenset({"America/Miquelon"}),
    "PN": frozenset({"Pacific/Pitcairn"}),
    "PR": frozenset({"America/Puerto_Rico"}),
    "PS": frozenset({"Asia/Gaza", "Asia/Hebron"}),
    "PT": frozenset({"Atlantic/Azores", "Atlantic/Madeira", "Europe/Lisbon"}),
    "PW": frozenset({"Pacific/Palau"}),
    "PY": frozenset({"America/Asuncion"}),
    "QA": frozenset({"Asia/Qatar"}),
    "RE": frozenset({"Indian/Reunion"}),
    "RO": frozenset({"Europe/Bucharest"}),
    "RS": frozenset({"Europe/Belgrade"}),
    "RU": frozenset(
        {
            "Asia/Anadyr",
            "Asia/Barnaul",
            "Asia/Chita",
            "Asia/Irkutsk",
            "Asia/Kamchatka",
            "Asia/Khandyga",
            "Asia/Krasnoyarsk",
            "Asia/Magadan",
            "Asia/Novokuznetsk",
            "Asia/Novosibirsk",
            "Asia/Omsk",
            "Asia/Sakhalin",
            "Asia/Srednekolymsk",
            "Asia/Tomsk",
            "Asia/Ust-Nera",
            "Asia/Vladivostok",
            "Asia/Yakutsk",
            "Asia/Yekaterinburg",
            "Europe/Astrakhan",
            "Europe/Kaliningrad",
            "Europe/Kirov",
            "Europe/Moscow",
            "Europe/Samara",
            "Europe/Saratov",
            "Europe/Ulyanovsk",
            "Europe/Volgograd",
        }
    ),
    "RW": frozenset({"Africa/Kigali"}),
    "SA": frozenset({"Asia/Riyadh"}),
    "SB": frozenset({"Pacific/Guadalcanal"}),
    "SC": frozenset({"Indian/Mahe"}),
    "SD": frozenset({"Africa/Khartoum"}),
    "SE": frozenset({"Europe/Stockholm"}),
    "SG": frozenset({"Asia/Singapore"}),
    "SH": frozenset({"Atlantic/St_Helena"}),
    "SI": frozenset({"Europe/Ljubljana"}),
    "SJ": frozenset({"Arctic/Longyearbyen"}),
    "SK": frozenset({"Europe/Bratislava"}),
    "SL": frozenset({"Africa/Freetown"}),
    "SM": frozenset({"Europe/San_Marino"}),
    "SN": frozenset({"Africa/Dakar"}),
    "SO": frozenset({"Africa/Mogadishu"}),
    "SR": frozenset({"America/Paramaribo"}),
    "SS": frozenset({"Africa/Juba"}),
    "ST": frozenset({"Africa/Sao_Tome"}),
    "SV": frozenset({"America/El_Salvador"}),
    "SX": frozenset({"America/Lower_Princes"}),
    "SY": frozenset({"Asia/Damascus"}),
    "SZ": frozenset({"Africa/Mbabane"}),
    "TC": frozenset({"America/Grand_Turk"}),
    "TD": frozenset({"Africa/Ndjamena"}),
    "TF": frozenset({"Indian/Kerguelen"}),
    "TG": frozenset({"Africa/Lome"}),
    "TH": frozenset({"Asia/Bangkok"}),
    "TJ": frozenset({"Asia/Dushanbe"}),
    "TK": frozenset({"Pacific/Fakaofo"}),
    "TL": frozenset({"Asia/Dili"}),
    "TM": frozenset({"Asia/Ashgabat"}),
    "TN": frozenset({"Africa/Tunis"}),
    "TO": frozenset({"Pacific/Tongatapu"}),
    "TR": frozenset({"Europe/Istanbul"}),
    "TT": frozenset({"America/Port_of_Spain"}),
    "TV": frozenset({"Pacific/Funafuti"}),
    "TW": frozenset({"Asia/Taipei"}),
    "TZ": frozenset({"Africa/Dar_es_Salaam"}),
    "UA": frozenset({"Europe/Kyiv", "Europe/Simferopol"}),
    "UG": frozenset({"Africa/Kampala"}),
    "UM": frozenset({"Pacific/Midway", "Pacific/Wake"}),
    "US": frozenset(
        {
            "America/Adak",
            "America/Anchorage",
            "America/Boise",
            "America/Chicago",
            "America/Denver",
            "America/Detroit",
            "America/Indiana/Indianapolis",
            "America/Indiana/Knox",
            "America/Indiana/Marengo",
            "America/Indiana/Petersburg",
            "America/Indiana/Tell_City",
            "America/Indiana/Vevay",
            "America/Indiana/Vincennes",
            "America/Indiana/Winamac",
            "America/Juneau",
            "America/Kentucky/Louisville",
            "America/Kentucky/Monticello",
            "America/Los_Angeles",
            "America/Menominee",
            "America/Metlakatla",
            "America/New_York",
            "America/Nome",
            "America/North_Dakota/Beulah",
            "America/North_Dakota/Center",
            "America/North_Dakota/New_Salem",
            "America/Phoenix",
            "America/Sitka",
            "America/Yakutat",
            "Pacific/Honolulu",
        }
    ),
    "UY": frozenset({"America/Montevideo"}),
    "UZ": frozenset({"Asia/Samarkand", "Asia/Tashkent"}),
    "VA": frozenset({"Europe/Vatican"}),
    "VC": frozenset({"America/St_Vincent"}),
    "VE": frozenset({"America/Caracas"}),
    "VG": frozenset({"America/Tortola"}),
    "VI": frozenset({"America/St_Thomas"}),
    "VN": frozenset({"Asia/Ho_Chi_Minh"}),
    "VU": frozenset({"Pacific/Efate"}),
    "WF": frozenset({"Pacific/Wallis"}),
    "WS": frozenset({"Pacific/Apia"}),
    "YE": frozenset({"Asia/Aden"}),
    "YT": frozenset({"Indian/Mayotte"}),
    "ZA": frozenset({"Africa/Johannesburg"}),
    "ZM": frozenset({"Africa/Lusaka"}),
    "ZW": frozenset({"Africa/Harare"}),
}


@lru_cache(maxsize=1)
def _finder() -> TimezoneFinder:
    # Loading the polygon index takes a moment; do it once per process, and only when needed.
    return TimezoneFinder()


# Degrees to step outwards from a point that lands in the sea, up to about 330 km.
_PROBE_STEPS = (0.05, 0.1, 0.2, 0.4, 0.7, 1.0, 1.5, 2.0, 3.0)
_PROBE_DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _in_country(zone: str, country_code: str) -> bool:
    """A zone is acceptable for a country the table does not know, or when it lists the zone."""
    zones = _COUNTRY_ZONES.get(country_code)
    return zones is None or zone in zones


def _country_zone(latitude: float, longitude: float, country_code: str) -> str:
    zones = _COUNTRY_ZONES.get(country_code)
    if zones and len(zones) == 1:
        return next(iter(zones))
    return (
        COUNTRY_TIME_ZONES.get(country_code)
        or _finder().timezone_at(lat=latitude, lng=longitude)
        or _FALLBACK_ZONE
    )


def coordinates_time_zone(latitude: float, longitude: float, country_code: str) -> str:
    """The IANA zone at a point, always one the port's country uses. UN/LOCODE coordinates are
    approximate: a port can sit a little off the coast (only an `Etc/GMT±n` ocean zone there) or
    even in another country. A land hit counts only if it belongs to the country; else the nearest
    such land zone within about 330 km; else the country's own zone (approximate)."""
    country_code = country_code.upper()
    finder = _finder()
    zone = finder.timezone_at_land(lat=latitude, lng=longitude)
    if zone and _in_country(zone, country_code):
        return zone
    for step in _PROBE_STEPS:
        for dlat, dlng in _PROBE_DIRECTIONS:
            lat = max(-90.0, min(90.0, latitude + dlat * step))
            lng = (longitude + dlng * step + 180.0) % 360.0 - 180.0
            probe = finder.timezone_at_land(lat=lat, lng=lng)
            if probe and _in_country(probe, country_code):
                return probe
    return _country_zone(latitude, longitude, country_code)


def port_time_zone(port: Port) -> tuple[str, bool]:
    """`(zone, exact)`. `exact` is False when the zone is the country's, not the port's own. Never
    derives from coordinates: that happens once, in the seed, so no process loads the zone index."""
    if port.time_zone:
        return port.time_zone, True
    return COUNTRY_TIME_ZONES.get(port.country_code.upper(), _FALLBACK_ZONE), False
