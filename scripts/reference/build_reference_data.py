"""Rebuild the generated reference CSVs in app/seed/reference/ from downloaded open sources.

Sources, licences and the selection rules are documented in docs/reference/DATA_SOURCES.md.
Download the inputs into one directory (names below), then:

    uv run python scripts/reference/build_reference_data.py <source_dir>

Inputs in <source_dir>:
  countryInfo.txt         GeoNames country info (CC BY 4.0)
  country-codes.csv       datasets/country-codes (only the UN M49 region / sub-region columns)
  codes-all.csv           datasets/currency-codes (ISO 4217 list one, via SIX)
  code-list.csv           datasets/un-locode (UN/LOCODE, UNECE)
  cities1000.txt          GeoNames cities1000 (CC BY 4.0), to fill missing port coordinates
  PackagingTypeCode-2.1.gc  OASIS UBL 2.1 genericode of UN/ECE Rec 21

Hand-authored files (incoterms, units, container types, IMDG classes, HS descriptions) are not
generated here; edit them directly.
"""

from __future__ import annotations

import csv
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "app" / "seed" / "reference"

EU_MEMBERS = frozenset(
    [
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
        "HU",
    ]
)
# GeoNames keeps two codes that ISO 3166 withdrew; XK (Kosovo) stays: UN/LOCODE and trade use it.
DROP_COUNTRIES = frozenset({"AN", "CS"})
# M49 has no row for these; values follow the UN Statistics Division grouping of their neighbours.
REGION_FALLBACK = {
    "TW": ("Asia", "Eastern Asia"),
    "XK": ("Europe", "Southern Europe"),
    "AQ": ("Antarctica", None),
}

# Key ports kept whatever their UN/LOCODE status (e.g. Jebel Ali is listed with status QQ).
FORCE_INCLUDE = frozenset({"AEJEA"})
# GeoNames lags behind currency changes: Bulgaria adopted the euro on 2026-01-01.
CURRENCY_OVERRIDES = {"BG": "EUR"}
# GeoNames has no calling code for Kosovo; ITU assigned +383.
PHONE_OVERRIDES = {"XK": "383"}

# UN/LOCODE status codes that mean the entry was approved or verified (Rec 16 annex).
APPROVED_STATUS = frozenset({"AA", "AC", "AF", "AI", "AS", "AQ"})

# Approximate coordinates for key ports where neither UN/LOCODE nor a GeoNames town match gives
# one. Maintained by EximFlow; two decimals (~1 km) is enough for the map view.
COORD_OVERRIDES: dict[str, tuple[str, str]] = {
    "INNSA": ("18.95", "72.95"),
    "INMUN": ("22.74", "69.70"),
    "USSAV": ("32.08", "-81.09"),
    "AEJEA": ("25.01", "55.06"),
}


def _norm(name: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_.lower()).strip()


def _write(name: str, header: list[str], rows: list[list[str]]) -> None:
    path = OUT / name
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    print(f"{name}: {len(rows)} rows")


# --------------------------------------------------------------------------- currencies


def build_currencies(src: Path) -> set[str]:
    seen: dict[str, list[str]] = {}
    with (src / "codes-all.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            code = r["AlphabeticCode"].strip()
            if not code or r["WithdrawalDate"].strip() or code in seen:
                continue
            minor = r["MinorUnit"].strip()
            numeric = r["NumericCode"].strip().split(".")[0].zfill(3)
            seen[code] = [code, numeric, r["Currency"].strip(), minor if minor.isdigit() else ""]
    rows = sorted(seen.values())
    _write("currencies.csv", ["code", "numeric", "name", "minor_units"], rows)
    return set(seen)


# --------------------------------------------------------------------------- countries


def build_countries(src: Path, currencies: set[str]) -> set[str]:
    regions: dict[str, tuple[str | None, str | None]] = {}
    with (src / "country-codes.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            iso2 = r["ISO3166-1-Alpha-2"].strip()
            if iso2:
                regions[iso2] = (
                    r["Region Name"].strip() or None,
                    r["Sub-region Name"].strip() or None,
                )
    regions.update(REGION_FALLBACK)

    rows: list[list[str]] = []
    with (src / "countryInfo.txt").open(encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            c = line.rstrip("\n").split("\t")
            iso2, iso3, numeric, name, currency, phone = c[0], c[1], c[2], c[4], c[10], c[12]
            if iso2 in DROP_COUNTRIES:
                continue
            region, subregion = regions.get(iso2, (None, None))
            currency = CURRENCY_OVERRIDES.get(iso2, currency)
            phone = PHONE_OVERRIDES.get(iso2, phone)
            prefix = phone.split(" and ")[0].strip().lstrip("+")
            rows.append(
                [
                    iso2,
                    iso3,
                    numeric.zfill(3) if numeric.strip("0") else "",
                    name,
                    region or "",
                    subregion or "",
                    currency if currency in currencies else "",
                    "true" if iso2 in EU_MEMBERS else "false",
                    f"+{prefix}" if prefix else "",
                ]
            )
    rows.sort()
    header = ["iso2", "iso3", "numeric", "name", "region", "subregion", "default_currency"]
    _write("countries.csv", [*header, "eu_member", "phone_prefix"], rows)
    return {r[0] for r in rows}


# --------------------------------------------------------------------------- ports


def _towns(src: Path) -> dict[tuple[str, str], list[tuple[float, float]]]:
    """(country, normalised main name) -> coordinates of every GeoNames town with that name.

    Only names that resolve to exactly one town are used: tested against ports that do have
    UN/LOCODE coordinates, unique main-name matches land within 50 km in ~97% of cases, while
    ambiguous names and alternate names are much worse.
    """
    towns: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    with (src / "cities1000.txt").open(encoding="utf-8") as f:
        for line in f:
            c = line.rstrip("\n").split("\t")
            for n in {_norm(c[1]), _norm(c[2])} - {""}:
                towns[(c[8], n)].append((float(c[4]), float(c[5])))
    return towns


_COORD = re.compile(r"^(\d{2})(\d{2})([NS]) (\d{3})(\d{2})([EW])$")


def parse_unlocode_coordinates(raw: str) -> tuple[str, str] | None:
    """'5331N 00956E' -> ('53.51667', '9.93333'). Degrees + minutes, as UN/LOCODE publishes."""
    m = _COORD.match(raw.strip())
    if not m:
        return None
    lat = int(m[1]) + int(m[2]) / 60
    lon = int(m[4]) + int(m[5]) / 60
    if lat > 90 or lon > 180 or int(m[2]) >= 60 or int(m[5]) >= 60:
        return None
    lat = -lat if m[3] == "S" else lat
    lon = -lon if m[6] == "W" else lon
    return f"{lat:.5f}", f"{lon:.5f}"


def _name_candidates(name: str) -> list[str]:
    inner = re.findall(r"\(([^)]*)\)", name)
    outer = re.sub(r"\([^)]*\)", " ", name)
    parts = [outer, *inner, *re.split(r"[/,]", outer)]
    return [n for n in (_norm(p) for p in parts) if n]


def build_ports(src: Path, countries: set[str]) -> None:
    towns = _towns(src)
    chosen: dict[str, dict[str, str]] = {}
    with (src / "code-list.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["Change"].strip() == "X" or r["Country"] not in countries:
                continue
            fn = r["Function"].ljust(8, "-")
            status = r["Status"].strip()
            sea, icd, air = fn[0] == "1", fn[5] == "6", fn[3] == "4"
            coords = parse_unlocode_coordinates(r["Coordinates"])
            approved = status in APPROVED_STATUS
            code = r["Country"] + r["Location"]
            keep = (
                (sea and approved)
                or (icd and approved)
                or (air and status == "AI" and coords is not None)
                or code in FORCE_INCLUDE
            )
            if not keep:
                continue
            prev = chosen.get(code)
            if prev and (prev["latitude"] or not coords):
                continue  # keep the first entry, unless this duplicate brings coordinates
            chosen[code] = {
                "unlocode": code,
                "name": r["Name"].strip(),
                "name_ascii": r["NameWoDiacritics"].strip() or r["Name"].strip(),
                "country_code": r["Country"],
                "subdivision": sub
                if re.fullmatch(r"[A-Z0-9]{1,3}", sub := r["Subdivision"].strip())
                else "",
                "function_code": fn[:8],
                "iata_code": r["IATA"].strip(),
                "status": status,
                "latitude": coords[0] if coords else "",
                "longitude": coords[1] if coords else "",
                "coordinates_source": "unlocode" if coords else "",
            }

    filled = 0
    for code, p in chosen.items():
        if code in COORD_OVERRIDES:
            p["latitude"], p["longitude"] = COORD_OVERRIDES[code]
            p["coordinates_source"] = "eximflow"
            continue
        if p["latitude"]:
            continue
        matches = [
            towns[key]
            for key in ((p["country_code"], n) for n in _name_candidates(p["name"]))
            if key in towns
        ]
        if matches and len(matches[0]) == 1:
            lat, lon = matches[0][0]
            p["latitude"], p["longitude"] = f"{lat:.5f}", f"{lon:.5f}"
            p["coordinates_source"] = "geonames"
            filled += 1

    header = list(next(iter(chosen.values())).keys())
    rows = [[p[h] for h in header] for _, p in sorted(chosen.items())]
    print(f"ports: {filled} coordinates filled from GeoNames towns")
    _write("ports.csv", header, rows)


# --------------------------------------------------------------------------- package types


def build_package_types(src: Path) -> None:
    root = ET.parse(src / "PackagingTypeCode-2.1.gc").getroot()  # noqa: S314 - trusted file
    rows: list[list[str]] = []
    for row in root.iter("Row"):
        values = {
            v.get("ColumnRef"): (v.findtext("SimpleValue") or "").strip() for v in row.iter("Value")
        }
        rows.append([values["code"], values["name"], values.get("numeric", "") or ""])
    rows.sort()
    _write("package_types.csv", ["code", "name", "numeric_code"], rows)


def main(source_dir: str) -> None:
    src = Path(source_dir)
    currencies = build_currencies(src)
    countries = build_countries(src, currencies)
    build_ports(src, countries)
    build_package_types(src)


if __name__ == "__main__":
    main(sys.argv[1])
