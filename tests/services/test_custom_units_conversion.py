"""#47: a workspace's own units merged into the reference facts, exactly (ADR 0255, 0082)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.common import UnitCode
from app.services.product_units import UnitConverter, UnitFacts, with_custom_units

D = Decimal
REF = {
    "KGM": UnitFacts("KGM", "weight", D(1)),
    "GRM": UnitFacts("GRM", "weight", D("0.001")),
    "TNE": UnitFacts("TNE", "weight", D(1000)),
    "SET": UnitFacts("SET", "count", None),
}
FIFTY = D(50)
T1 = datetime(2026, 1, 1, tzinfo=UTC)
T2 = datetime(2026, 2, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Row:
    code: str
    name: str = ""
    unit_kind: str | None = "weight"
    base_code: str | None = "KGM"
    factor_to_base: Decimal | None = FIFTY
    archived_at: datetime | None = None


def test_custom_unit_converts_exactly() -> None:
    facts = with_custom_units(REF, [Row("BAG50")])
    assert facts["BAG50"] == UnitFacts("BAG50", "weight", D(50))
    converter = UnitConverter("KGM", {}, facts)
    assert converter.convert(D(12), "BAG50", "KGM") == D(600)
    assert converter.convert(D(12), "BAG50", "GRM") == D(600000)
    assert converter.convert(D(12), "BAG50", "TNE") == D("0.6")
    assert converter.convert(D("0.5"), "BAG50", "KGM") == D("25")


def test_custom_unit_on_a_scaled_base() -> None:
    facts = with_custom_units(REF, [Row("PALLET", factor_to_base=D(2)), Row("T2", base_code="TNE")])
    assert facts["T2"].factor_to_base == D(50000)
    assert facts["PALLET"].factor_to_base == D(2)


def test_base_without_fixed_factor() -> None:
    facts = with_custom_units(REF, [Row("BAG25", unit_kind="count", base_code="SET")])
    assert facts["BAG25"] == UnitFacts("BAG25", "count", None)
    # Only a product's typed conversion can convert it.
    assert UnitConverter("KGM", {}, facts).factor("BAG25") is None
    assert UnitConverter("KGM", {"BAG25": D(25)}, facts).factor("BAG25") == D(25)


def test_no_custom_rows_is_identity() -> None:
    assert with_custom_units(REF, []) == REF
    assert with_custom_units(REF, [Row("BAG50", archived_at=T1)], live_only=True) == REF


def test_standard_code_wins() -> None:
    facts = with_custom_units(REF, [Row("KGM", factor_to_base=D(7))])
    assert facts == REF


def test_row_with_unknown_base_is_skipped() -> None:
    assert with_custom_units(REF, [Row("BAGX", base_code="ZZZ")]) == REF


def test_live_wins_over_archived() -> None:
    archived = Row("BAG50", factor_to_base=D(40), archived_at=T1)
    live = Row("BAG50", factor_to_base=D(50))
    assert with_custom_units(REF, [archived, live])["BAG50"].factor_to_base == D(50)
    assert with_custom_units(REF, [live, archived])["BAG50"].factor_to_base == D(50)


def test_latest_archived_wins_among_archived() -> None:
    old = Row("BAG50", factor_to_base=D(40), archived_at=T1)
    new = Row("BAG50", factor_to_base=D(45), archived_at=T2)
    assert with_custom_units(REF, [old, new])["BAG50"].factor_to_base == D(45)
    assert with_custom_units(REF, [new, old])["BAG50"].factor_to_base == D(45)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("BAG50", "BAG50"),
        ("bag50", "BAG50"),
        ("DRUM-200", "DRUM-200"),
        ("BAG_25", "BAG_25"),
        ("KGM", "KGM"),
        ("C62", "C62"),
    ],
)
def test_unit_code_pattern(raw: str, expected: str) -> None:
    assert TypeAdapter(UnitCode).validate_python(raw) == expected


@pytest.mark.parametrize("raw", ["KILOGRAMS", "-AB", "A", "BAG 50", "", "_AB"])
def test_unit_code_pattern_refuses(raw: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(UnitCode).validate_python(raw)


def test_keep_lets_an_archived_unit_in_use_stay_valid() -> None:
    from app.services.product_units import check_conversions

    ref = {**REF, "XBG": UnitFacts("XBG", "packaging", None)}
    archived = Row("BAG25", unit_kind="packaging", base_code="XBG", archived_at=T1)
    # Keeping an archived unit the product already uses (no fixed factor, typed 25): valid.
    kept = with_custom_units(ref, [archived], live_only=True, keep={"BAG25"})
    out, issues = check_conversions("KGM", [("BAG25", D(25))], kept)
    assert issues == []
    assert out == {"BAG25": D(25)}
    # Adding it newly: unit_unknown.
    fresh = with_custom_units(ref, [archived], live_only=True)
    _, issues = check_conversions("KGM", [("BAG25", D(25))], fresh)
    assert [(i.unit, i.code) for i in issues] == [("BAG25", "unit_unknown")]


def test_units_read_names_come_from_the_live_row() -> None:
    from types import SimpleNamespace

    from app.services.product_catalog_service import ProductCatalogService

    kgm = SimpleNamespace(code="KGM", name="Kilogram", kind="weight", factor_to_base=D(1))

    def entry(name: str, archived_at: datetime | None) -> SimpleNamespace:
        return SimpleNamespace(
            code="BAG50",
            name=name,
            unit_kind="weight",
            base_code="KGM",
            factor_to_base=D(50),
            archived_at=archived_at,
        )

    product = SimpleNamespace(id=uuid4(), unit="KGM", version=3)
    rows = [SimpleNamespace(unit="BAG50", factor=D(50))]
    for custom in (
        [entry("Old bag", T1), entry("New bag", None)],
        [entry("New bag", None), entry("Old bag", T1)],
    ):
        read = ProductCatalogService._units_read(
            None,
            product,
            rows,
            [kgm],
            custom,  # type: ignore[arg-type]
        )
        assert read.conversions[0].name == "New bag"
