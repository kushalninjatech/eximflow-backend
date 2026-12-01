"""Packing arithmetic (ADR 0082): weights, volume and the packing-list seam `plan_packing`."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.packing_math import (
    PackingError,
    PackingSpec,
    plan_packing,
    resolve_weights,
    volume_cbm,
)

D = Decimal


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ((D(160), D(20), None), (D(160), D(20), D(180))),
        ((D(160), None, D(180)), (D(160), D(20), D(180))),
        ((None, D(20), D(180)), (D(160), D(20), D(180))),
        ((D(160), D(20), D(180)), (D(160), D(20), D(180))),
        ((D(160), None, None), (D(160), None, None)),
        ((None, None, None), (None, None, None)),
    ],
)
def test_resolve_weights(
    given: tuple[Decimal | None, ...], expected: tuple[Decimal | None, ...]
) -> None:
    w = resolve_weights(*given)
    assert (w.net, w.tare, w.gross) == expected


@pytest.mark.parametrize(
    ("given", "code"),
    [
        ((D(160), D(20), D(181)), "weights_disagree"),
        ((D(160), None, D(150)), "gross_below_net"),
        ((None, D(20), D(20)), "gross_below_tare"),
    ],
)
def test_contradicting_weights(given: tuple[Decimal | None, ...], code: str) -> None:
    with pytest.raises(PackingError) as err:
        resolve_weights(*given)
    assert err.value.code == code


def test_volume_in_cubic_metres() -> None:
    assert volume_cbm(D(58), D(58), D(95), D("0.01")) == D("0.319580")
    assert volume_cbm(D(5), D(5), D(5), D("0.01")) == D("0.000125")
    assert volume_cbm(D(20), D(10), D(10), D("0.0254")) == D("0.032774")
    with pytest.raises(PackingError):
        volume_cbm(D(1), D(1), D(1), D("0.001"))


DRUM = PackingSpec(
    quantity_per_package=D(160),
    net_weight=D(160),
    tare_weight=D(20),
    weight_unit="KGM",
    volume_cbm=D("0.319580"),
    packages_per_pallet=4,
    container_fill={"22G1": 80, "42G1": 160},
)


def test_exact_fill() -> None:
    plan = plan_packing(DRUM, D(12800))
    assert (plan.packages, plan.full_packages, plan.last_package_quantity) == (80, 80, None)
    assert (plan.net_weight, plan.gross_weight) == (D("12800.0000"), D("14400.0000"))
    assert plan.volume_cbm == D("25.566400")
    assert plan.pallets == 20
    assert plan.containers == {"22G1": 1, "42G1": 1}


def test_part_filled_last_package() -> None:
    plan = plan_packing(DRUM, D(1000))
    assert (plan.packages, plan.full_packages, plan.last_package_quantity) == (7, 6, D(40))
    assert plan.net_weight == D("1000.0000")
    assert plan.gross_weight == D("1140.0000")  # 7 tares
    assert plan.pallets == 2
    assert plan.weight_unit == "KGM"


def test_gross_only_is_known_for_full_packages_only() -> None:
    spec = PackingSpec(quantity_per_package=D(25), gross_weight=D("25.2"), weight_unit="KGM")
    assert plan_packing(spec, D(100)).gross_weight == D("100.8000")
    assert plan_packing(spec, D(110)).gross_weight is None


def test_without_weights_or_dimensions() -> None:
    plan = plan_packing(PackingSpec(quantity_per_package=D(12)), D(30))
    assert plan.packages == 3
    assert (plan.net_weight, plan.gross_weight, plan.weight_unit) == (None, None, None)
    assert (plan.volume_cbm, plan.pallets, plan.containers) == (None, None, {})


def test_quantity_must_be_positive() -> None:
    with pytest.raises(PackingError):
        plan_packing(DRUM, D(0))
