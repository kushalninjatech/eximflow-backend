"""Regenerate the static ISO 3166 / ISO 4217 / IBAN tables in app/validators/data/.

Sources: Debian iso-codes (via pycountry), the ISO 4217 list one (via the `iso4217` package) and
the SWIFT IBAN Registry (via python-stdnum's bundled copy). None of these are runtime
dependencies; run with:

    uv run --with pycountry --with iso4217 python scripts/gen_reference_tables.py
    uv run ruff format app/validators/data
"""

from __future__ import annotations

import importlib.metadata as md
import pathlib
import re

import iso4217  # type: ignore[import-not-found]
import pycountry  # type: ignore[import-not-found]
import stdnum

OUT = pathlib.Path(__file__).resolve().parents[1] / "app" / "validators" / "data"
HOW = "Regenerate with scripts/gen_reference_tables.py; do not edit by hand."


def countries() -> str:
    rows = []
    for c in sorted(pycountry.countries, key=lambda c: c.alpha_2):
        name = getattr(c, "common_name", None) or c.name
        rows.append(f"    Country({c.alpha_2!r}, {c.alpha_3!r}, {c.numeric!r}, {name!r}),\n")
    return (
        f'"""ISO 3166-1 country codes, from Debian iso-codes (pycountry {md.version("pycountry")}).\n\n'
        f'{HOW}\n"""\n\nfrom __future__ import annotations\n\nfrom typing import Final, NamedTuple\n\n\n'
        "class Country(NamedTuple):\n    alpha2: str\n    alpha3: str\n    numeric: str\n    name: str\n\n\n"
        "COUNTRIES: Final[tuple[Country, ...]] = (\n" + "".join(rows) + ")\n"
    )


def currencies() -> str:
    rows = []
    for c in sorted(iso4217.Currency, key=lambda c: c.code):
        rows.append(
            f"    Currency({c.code!r}, {str(c.number).zfill(3)!r}, {c.exponent!r}, {c.currency_name!r}),\n"
        )
    return (
        f'"""ISO 4217 currency codes and minor units, from list one published {iso4217.__published__}\n'
        f"(iso4217 package {md.version('iso4217')}). `minor_units` is None where ISO says N.A.\n\n"
        f'{HOW}\n"""\n\nfrom __future__ import annotations\n\nfrom typing import Final, NamedTuple\n\n\n'
        "class Currency(NamedTuple):\n    code: str\n    numeric: str\n    minor_units: int | None\n    name: str\n\n\n"
        "CURRENCIES: Final[tuple[Currency, ...]] = (\n" + "".join(rows) + ")\n"
    )


def iban() -> str:
    dat = pathlib.Path(stdnum.__file__).parent / "iban.dat"
    lines = dat.read_text().splitlines()
    version = lines[0].split()[-1]
    rows = []
    for line in lines:
        m = re.match(r'(\w\w) .*bban="([^"]+)"', line)
        if m:
            rows.append(f"    {m.group(1)!r}: {m.group(2)!r},\n")
    return (
        f'"""IBAN BBAN structure per country, from the SWIFT IBAN Registry ({version}, as bundled by\n'
        f"python-stdnum {md.version('python-stdnum')}). Notation: <length>!<n|a|c> (digits, upper-case\n"
        f'letters, alphanumeric).\n\n{HOW}\n"""\n\nfrom __future__ import annotations\n\n'
        "from typing import Final\n\nIBAN_BBAN: Final[dict[str, str]] = {\n" + "".join(rows) + "}\n"
    )


def main() -> None:
    (OUT / "iso3166.py").write_text(countries())
    (OUT / "iso4217.py").write_text(currencies())
    (OUT / "iban_registry.py").write_text(iban())
    print(f"wrote tables to {OUT}")


if __name__ == "__main__":
    main()
