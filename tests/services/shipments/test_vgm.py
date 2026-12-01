"""VGM computation (SOLAS VI/2, MSC.1/Circ.1475; ADR 0091): pure, exact, no tolerance applied."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.shipment_constants import VgmMethod
from app.services.shipments.vgm import VgmError, VgmInput, compute, in_unit

D = Decimal


def inp(method: VgmMethod = VgmMethod.METHOD_1, **kw: object) -> VgmInput:
    base: dict[str, object] = {
        "method": method,
        "unit": "KGM",
        "verified_gross_mass": None,
        "tare_mass": None,
        "cargo_mass": None,
        "packing_mass": None,
        "max_gross_mass": None,
    }
    base.update(kw)
    return VgmInput(**base)  # type: ignore[arg-type]


def test_method_1_is_the_weighed_figure() -> None:
    r = compute(inp(verified_gross_mass=D("12600")))
    assert r.verified_gross_mass == D("12600")
    assert r.expected_gross_mass is None
    assert r.difference is None


def test_method_1_reports_the_difference_to_tare_plus_contents() -> None:
    r = compute(
        inp(verified_gross_mass=D("12650"), container_tare=D("2200"), contents_gross=D("10400"))
    )
    assert r.expected_gross_mass == D("12600")
    assert r.difference == D("50")
    assert r.tare_mass == D("2200")


def test_method_1_with_packing_in_the_expected_mass() -> None:
    r = compute(
        inp(
            verified_gross_mass=D("12600"),
            tare_mass=D("2200"),
            cargo_mass=D("10200"),
            packing_mass=D("200"),
        )
    )
    assert r.expected_gross_mass == D("12600")
    assert r.difference == D("0")


def test_method_2_adds_cargo_packing_and_tare() -> None:
    r = compute(
        inp(
            VgmMethod.METHOD_2,
            tare_mass=D("2200.5"),
            cargo_mass=D("10200.25"),
            packing_mass=D("150"),
        )
    )
    assert r.verified_gross_mass == D("12550.75")
    assert (r.tare_mass, r.cargo_mass, r.packing_mass) == (D("2200.5"), D("10200.25"), D("150"))


def test_method_2_takes_tare_and_cargo_from_master_data() -> None:
    r = compute(inp(VgmMethod.METHOD_2, container_tare=D("3750"), contents_gross=D("20000")))
    assert r.verified_gross_mass == D("23750")
    assert r.cargo_mass == D("20000")


def test_method_2_given_figure_must_equal_the_sum() -> None:
    with pytest.raises(VgmError) as exc:
        compute(
            inp(
                VgmMethod.METHOD_2,
                verified_gross_mass=D("12000"),
                tare_mass=D("2200"),
                cargo_mass=D("10200"),
            )
        )
    assert exc.value.code == "vgm_sum_mismatch"
    assert exc.value.data == {"computed": "12400"}
    ok = compute(
        inp(
            VgmMethod.METHOD_2,
            verified_gross_mass=D("12400"),
            tare_mass=D("2200"),
            cargo_mass=D("10200"),
        )
    )
    assert ok.verified_gross_mass == D("12400")


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"cargo_mass": D("10")}, "vgm_tare_required"),
        ({"tare_mass": D("2200")}, "vgm_cargo_required"),
    ],
)
def test_method_2_needs_tare_and_cargo(kw: dict[str, object], code: str) -> None:
    with pytest.raises(VgmError) as exc:
        compute(inp(VgmMethod.METHOD_2, **kw))
    assert exc.value.code == code


def test_a_packed_container_weighs_more_than_its_tare() -> None:
    with pytest.raises(VgmError) as exc:
        compute(inp(verified_gross_mass=D("2200"), tare_mass=D("2200")))
    assert exc.value.code == "vgm_not_above_tare"


def test_never_above_the_csc_plate_maximum() -> None:
    with pytest.raises(VgmError) as exc:
        compute(inp(verified_gross_mass=D("30481"), max_gross_mass=D("30480")))
    assert exc.value.code == "vgm_exceeds_max_gross"
    assert "CSC plate" in exc.value.message
    assert compute(inp(verified_gross_mass=D("30480"), max_gross_mass=D("30480")))


def test_units_convert_exactly_to_four_places() -> None:
    assert in_unit(D("1000"), "LBR", "KGM") == D("453.5924")
    assert in_unit(D("2200"), "KGM", "KGM") == D("2200.0000")
    assert in_unit(None, "KGM", "LBR") is None
    assert in_unit(D("1"), None, "KGM") is None
