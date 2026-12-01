"""The shipped reference CSVs: they parse, cross-reference, and hold the entries we rely on."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from app.core.reference_constants import UnitKind
from app.models.reference import REFERENCE_TABLES
from app.seed.reference import (
    DATA_DIR,
    DATASETS,
    CountryRow,
    CurrencyRow,
    Dataset,
    PortRow,
    SeedDataError,
    SeedRow,
    UnitRow,
    read_all,
    read_rows,
)

DATA = read_all()


def _by_key[T: SeedRow](table: str, kind: type[T]) -> dict[str, T]:
    return {str(r.key()[0]): r for r in DATA[table] if isinstance(r, kind)}


def test_every_reference_table_has_a_file_in_fk_order() -> None:
    assert tuple(ds.table for ds in DATASETS) == REFERENCE_TABLES


def test_data_stays_lean() -> None:
    size = sum(p.stat().st_size for p in DATA_DIR.glob("*.csv"))
    assert size < 5 * 1024 * 1024


@pytest.mark.parametrize(
    ("table", "minimum"),
    [
        ("currencies", 150),
        ("countries", 245),
        ("ports", 5000),
        ("incoterms", 11),
        ("units", 50),
        ("package_types", 300),
        ("container_types", 20),
        ("imdg_classes", 25),
        ("hs_sections", 21),
        ("hs_chapters", 96),
        ("hs_headings", 1200),
        ("tariff_lines", 30),
    ],
)
def test_row_counts(table: str, minimum: int) -> None:
    assert len(DATA[table]) >= minimum


@pytest.mark.parametrize(
    ("code", "name", "country"),
    [
        ("INNSA", "Nhava Sheva", "IN"),
        ("DEHAM", "Hamburg", "DE"),
        ("USSAV", "Savannah", "US"),
        ("INMUN", "Mundra", "IN"),
        ("NLRTM", "Rotterdam", "NL"),
        ("AEJEA", "Jebel Ali", "AE"),
    ],
)
def test_known_ports(code: str, name: str, country: str) -> None:
    port = _by_key("ports", PortRow)[code]
    assert name in port.name
    assert port.country_code == country
    assert port.latitude is not None
    assert port.to_record()["is_seaport"] is True


def test_known_currencies() -> None:
    currencies = _by_key("currencies", CurrencyRow)
    assert {c: currencies[c].minor_units for c in ("USD", "EUR", "INR", "JPY", "KWD")} == {
        "USD": 2,
        "EUR": 2,
        "INR": 2,
        "JPY": 0,
        "KWD": 3,
    }


def test_known_countries() -> None:
    countries = _by_key("countries", CountryRow)
    assert countries["IN"].default_currency == "INR"
    assert countries["DE"].eu_member is True
    assert countries["GB"].eu_member is False
    assert countries["BG"].default_currency == "EUR"  # euro since 2026-01-01
    assert sum(c.eu_member for c in countries.values()) == 27


def test_each_unit_kind_with_factors_has_exactly_one_base() -> None:
    units = list(_by_key("units", UnitRow).values())
    for kind in UnitKind:
        bases = [u.code for u in units if u.kind is kind and u.is_base]
        assert len(bases) == (0 if kind is UnitKind.PACKAGING else 1), kind


@pytest.mark.parametrize(
    ("code", "factor"),
    [
        ("LBR", "0.45359237"),
        ("TNE", "1000"),
        ("FOT", "0.3048"),
        ("GLL", "0.003785411784"),
        ("DZN", "12"),
    ],
)
def test_unit_factors_are_exact(code: str, factor: str) -> None:
    assert _by_key("units", UnitRow)[code].factor_to_base == Decimal(factor)


def _write(tmp_path: Path, name: str, body: str) -> Dataset:
    (tmp_path / name).write_text(body, encoding="utf-8")
    return next(ds for ds in DATASETS if ds.filename == name)


def test_read_rows_names_the_bad_line(tmp_path: Path) -> None:
    ds = _write(
        tmp_path, "currencies.csv", "code,numeric,name,minor_units\nUSD,840,Dollar,2\nus,,x,2\n"
    )
    with pytest.raises(SeedDataError, match=r"currencies\.csv line 3"):
        read_rows(ds, tmp_path)


def test_read_rows_rejects_duplicates(tmp_path: Path) -> None:
    ds = _write(
        tmp_path, "currencies.csv", "code,numeric,name,minor_units\nUSD,840,A,2\nUSD,840,B,2\n"
    )
    with pytest.raises(SeedDataError, match="duplicate key"):
        read_rows(ds, tmp_path)


@pytest.mark.parametrize("body", ["USD,840,A,2,extra\n", "USD,840\n"])
def test_read_rows_rejects_wrong_column_count(tmp_path: Path, body: str) -> None:
    ds = _write(tmp_path, "currencies.csv", "code,numeric,name,minor_units\n" + body)
    with pytest.raises(SeedDataError, match="wrong number of columns"):
        read_rows(ds, tmp_path)


def test_read_all_checks_cross_file_references(tmp_path: Path) -> None:
    for ds in DATASETS:
        (tmp_path / ds.filename).write_bytes((DATA_DIR / ds.filename).read_bytes())
    path = tmp_path / "currencies.csv"
    lines = [ln for ln in path.read_text().splitlines() if not ln.startswith("INR,")]
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(SeedDataError, match=r"countries.default_currency .*INR"):
        read_all(tmp_path)


def test_tariff_lines_are_accepted_by_their_pack_and_paraphrased() -> None:
    from app.packs.registry import get_pack
    from app.seed.reference import TariffLineRow

    rows = [r for r in DATA["tariff_lines"] if isinstance(r, TariffLineRow)]
    assert rows
    for row in rows:
        assert get_pack(row.country).validate_tariff_code(row.code).ok
        assert row.to_record()["hs6"] == row.code[:6]
        assert len(row.description) <= 80


def test_a_tariff_code_the_pack_refuses_fails_the_file(tmp_path: Path) -> None:
    from app.models.reference import TariffLine
    from app.seed.reference import TariffLineRow

    bad = tmp_path / "tariff_lines.csv"
    bad.write_text(
        "country,code,schedule,description,unit,edition\nIN,291411,ITC-HS,Acetone,KGM,test\n",
        encoding="utf-8",
    )
    with pytest.raises(SeedDataError, match="IN pack refuses"):
        read_rows(Dataset("tariff_lines.csv", TariffLine, TariffLineRow), tmp_path)
