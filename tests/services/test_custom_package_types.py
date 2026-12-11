"""#894 custom package types: the pure pick and default rules, and the widened `PackageCode`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.master_list_constants import EntryKind
from app.schemas.product_catalog import PackageCode as CatalogPackageCode
from app.schemas.shipment import PackageCode as ShipmentPackageCode
from app.services.custom_package_types import packing_defaults, pick_entries
from app.services.master_list_service import code_length_problems


@dataclass(frozen=True)
class Row:
    code: str = "CRT-L"
    name: str = "Large crate"
    length_cm: Decimal | None = Decimal("120.000")
    width_cm: Decimal | None = Decimal("80.000")
    height_cm: Decimal | None = Decimal("100.000")
    tare_kg: Decimal | None = Decimal("12.500")
    archived_at: datetime | None = None


SIZE = {
    "length": Decimal("120.000"),
    "width": Decimal("80.000"),
    "height": Decimal("100.000"),
    "dimension_unit": "CMT",
}
TARE = {"tare_weight": Decimal("12.500")}


def _values(**sent: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "net_weight": None,
        "tare_weight": None,
        "gross_weight": None,
        "weight_unit": None,
        "length": None,
        "width": None,
        "height": None,
        "dimension_unit": None,
    }
    return base | sent


@pytest.mark.parametrize(
    ("entry", "sent", "expected"),
    [
        pytest.param(Row(), {"net_weight": Decimal(500)}, TARE | SIZE, id="all-filled"),
        pytest.param(
            Row(), {"net_weight": Decimal(500), "weight_unit": "KGM"}, TARE | SIZE, id="kgm-sent"
        ),
        pytest.param(
            Row(), {"net_weight": Decimal(500), "tare_weight": Decimal(10)}, SIZE, id="tare-sent"
        ),
        pytest.param(
            Row(), {"net_weight": Decimal(500), "gross_weight": Decimal(515)}, SIZE, id="gross-sent"
        ),
        pytest.param(Row(), {}, SIZE, id="no-net"),
        pytest.param(
            Row(), {"net_weight": Decimal(500), "weight_unit": "LBR"}, SIZE, id="lbr-no-tare"
        ),
        pytest.param(
            Row(height_cm=None), {"net_weight": Decimal(500)}, TARE, id="partial-size-on-entry"
        ),
        pytest.param(
            Row(), {"net_weight": Decimal(500), "dimension_unit": "MMT"}, TARE, id="size-sent"
        ),
        pytest.param(
            Row(), {"net_weight": Decimal(500), "length": Decimal(1)}, TARE, id="length-sent"
        ),
        pytest.param(
            Row(tare_kg=None, length_cm=None),
            {"net_weight": Decimal(500)},
            {},
            id="nothing-on-entry",
        ),
    ],
)
def test_packing_defaults_rules(entry: Row, sent: dict[str, Any], expected: dict[str, Any]) -> None:
    out = packing_defaults(entry, _values(**sent), set(sent))
    assert out == expected
    # Exact Decimals, as stored on the entry.
    for key, value in out.items():
        assert type(value) is type(expected[key])


def test_packing_defaults_explicit_null_counts_as_sent() -> None:
    sent = {"net_weight": Decimal(500), "tare_weight": None, "length": None}
    assert packing_defaults(Row(), _values(**sent), set(sent)) == {}


def test_pick_entries_live_wins() -> None:
    old = Row(name="Old crate", archived_at=datetime(2026, 1, 1, tzinfo=UTC))
    newer = Row(name="Newer crate", archived_at=datetime(2026, 6, 1, tzinfo=UTC))
    live = Row(name="Large crate")
    other = Row(code="DRM-S", name="Small drum", archived_at=datetime(2026, 2, 1, tzinfo=UTC))
    for order in ([old, live, newer, other], [live, newer, old, other], [newer, old, other, live]):
        picked = pick_entries(order)
        assert {c: r.name for c, r in picked.items()} == {
            "CRT-L": "Large crate",
            "DRM-S": "Small drum",
        }
    # Without a live entry, the latest archived one.
    assert pick_entries([old, newer])["CRT-L"].name == "Newer crate"
    assert pick_entries([newer, old])["CRT-L"].name == "Newer crate"
    assert pick_entries([]) == {}


ALIASES = [CatalogPackageCode, ShipmentPackageCode]


@pytest.mark.parametrize("alias", ALIASES, ids=["product_catalog", "shipment"])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("CRT-L", "CRT-L"), ("crt_l", "CRT_L"), ("DR", "DR"), ("PALLET08", "PALLET08")],
)
def test_package_code_pattern(alias: Any, raw: str, expected: str) -> None:
    assert TypeAdapter(alias).validate_python(raw) == expected


@pytest.mark.parametrize("alias", ALIASES, ids=["product_catalog", "shipment"])
@pytest.mark.parametrize("raw", ["CRATE-L09", "-AB", "A", "BAG 50"])
def test_package_code_pattern_rejects(alias: Any, raw: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(alias).validate_python(raw)


def test_package_type_code_length_rule() -> None:
    assert code_length_problems(EntryKind.PACKAGE_TYPE, "CRATE-L8") == []
    [problem] = code_length_problems(EntryKind.PACKAGE_TYPE, "CRATE-L09")
    assert problem == {
        "loc": ["body", "code"],
        "msg": "A package type code can be at most 8 characters.",
        "type": "package_type_code_too_long",
    }
    # Places keep 16 characters; units keep their own code.
    assert code_length_problems(EntryKind.PLACE, "ICD-PATLI9") == []
    [unit] = code_length_problems(EntryKind.UNIT, "BAGOF50KG")
    assert unit["type"] == "unit_code_too_long"
