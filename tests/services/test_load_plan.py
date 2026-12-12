"""The container load plan's pure computation (SHP-03e, ADR 0356)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from app.schemas.load_plan import LoadWarningCode as W
from app.services import load_plan as lp
from app.services.shipments.packing import RowFacts
from app.validators.units import convert

C1, C2 = uuid.uuid4(), uuid.uuid4()
L1, L2 = uuid.uuid4(), uuid.uuid4()
TYPE_22G1 = lp.Capacity(Decimal("28300.00"), Decimal("33.200"))


def row(
    line: uuid.UUID = L1,
    container: uuid.UUID | None = C1,
    count: int = 20,
    gross: str | None = "1000",
    unit: str | None = "KGM",
    dims: tuple[str, str, str, str] | None = ("100", "100", "120", "CMT"),
    start: int = 1,
) -> RowFacts:
    length, width, height, dim_unit = dims if dims else (None, None, None, None)
    return RowFacts(
        shipment_line_id=line,
        container_id=container,
        package_from=start,
        package_to=start + count - 1,
        gross_weight_per_package=Decimal(gross) if gross is not None else None,
        weight_unit=unit,
        length=Decimal(length) if length else None,
        width=Decimal(width) if width else None,
        height=Decimal(height) if height else None,
        dimension_unit=dim_unit,
    )


LINES = {
    L1: lp.LineFacts(L1, 1, "Bagged goods"),
    L2: lp.LineFacts(L2, 2, "Drummed goods"),
}


def plan(rows: list[RowFacts], size_type: str | None = "22G1", capacity: lp.Capacity | None = None):
    caps = {"22G1": capacity or TYPE_22G1}
    return lp.compute(rows, LINES, [lp.ContainerFacts(C1, "SYNU1234567", size_type)], caps)


def test_ac1_sums_and_utilisation() -> None:
    result = plan([row()])
    [c] = result.containers
    assert (c.packages, c.gross_weight_kg) == (20, Decimal("20000.00"))
    assert c.volume_cbm == Decimal("24.000")  # 1.0 x 1.0 x 1.2 m x 20
    assert c.capacity_source == "typical"
    assert (c.max_payload_kg, c.internal_volume_cbm) == (Decimal("28300.00"), Decimal("33.200"))
    assert c.payload_utilisation_pct == Decimal("70.7")
    assert c.volume_utilisation_pct == Decimal("72.3")
    [line] = c.lines
    assert (line.line_no, line.packages, line.gross_weight_kg, line.volume_cbm) == (
        1,
        20,
        Decimal("20000.00"),
        Decimal("24.000"),
    )
    assert c.warnings == ()
    assert result.unassigned_packages == 0


def test_ac1_unknown_capacity_gives_no_utilisation() -> None:
    result = lp.compute([row()], LINES, [lp.ContainerFacts(C1, None, "22T0")], {})
    [c] = result.containers
    assert c.capacity_source is None
    assert (c.max_payload_kg, c.payload_utilisation_pct, c.volume_utilisation_pct) == (
        None,
        None,
        None,
    )
    assert c.warnings == ()


def test_ac1_an_empty_container_is_listed_with_zero_load() -> None:
    [c] = lp.compute(
        [], LINES, [lp.ContainerFacts(C1, None, "22G1")], {"22G1": TYPE_22G1}
    ).containers
    assert (c.packages, c.gross_weight_kg, c.volume_cbm) == (0, Decimal("0.00"), Decimal("0.000"))
    assert c.payload_utilisation_pct == Decimal("0.0")


def codes(c: lp.ContainerLoad) -> set[W]:
    return {w.code for w in c.warnings}


def test_ac2_payload_warnings_and_missing_dims() -> None:
    # 28 000 kg of 28 300: 98.9 % -> near; 28 300 exactly is 100 % -> still near (not over).
    assert codes(plan([row(gross="1400")]).containers[0]) == {W.NEAR_PAYLOAD}
    assert codes(plan([row(gross="1415")]).containers[0]) == {W.NEAR_PAYLOAD}
    assert codes(plan([row(gross="1416")]).containers[0]) == {W.OVER_PAYLOAD}
    # 95 % exactly is not "near" (> 95 %).
    assert codes(plan([row(gross="1344.25")]).containers[0]) == set()
    # Over volume: 20 x 2.0 m3 = 40 m3 of 33.2.
    over_volume = plan([row(dims=("100", "100", "200", "CMT"))]).containers[0]
    assert codes(over_volume) == {W.OVER_VOLUME}
    assert over_volume.volume_utilisation_pct == Decimal("120.5")

    result = plan([row(count=10), row(count=10, dims=None, start=11)])
    [c] = result.containers
    assert W.MISSING_DIMENSIONS in codes(c)
    assert c.volume_cbm is None
    assert c.volume_utilisation_pct is None
    assert c.gross_weight_kg == Decimal("20000.00")
    assert "10 packages" in next(w.detail for w in c.warnings if w.code is W.MISSING_DIMENSIONS)
    # The line's volume is null too; a line whose rows all have dimensions keeps its volume.
    mixed = plan([row(count=10), row(line=L2, count=10, dims=None, start=11)]).containers[0]
    by_line = {x.line_no: x.volume_cbm for x in mixed.lines}
    assert by_line == {1: Decimal("12.000"), 2: None}


def test_ac2_missing_weight_is_flagged_not_hidden() -> None:
    [c] = plan([row(count=5, gross=None, unit=None)]).containers
    assert codes(c) == {W.MISSING_WEIGHT}
    assert c.gross_weight_kg == Decimal("0.00")


def test_ac3_unassigned_and_dg_mixed() -> None:
    result = plan([row(count=16), row(container=None, count=4, start=17)])
    assert result.unassigned_packages == 4
    [w] = result.warnings
    assert (w.code, w.container_id, w.detail) == (
        W.UNASSIGNED_PACKAGES,
        None,
        "4 packages not in a container",
    )
    one = plan([row(container=None, count=1)])
    assert one.warnings[0].detail == "1 package not in a container"

    lines = {
        L1: lp.LineFacts(L1, 1, "Flammable liquid", "3"),
        L2: lp.LineFacts(L2, 2, "Corrosive", "8"),
    }
    rows = [row(line=L1, count=5, gross="100"), row(line=L2, count=5, gross="100", start=6)]
    [c] = lp.compute(
        rows, lines, [lp.ContainerFacts(C1, None, "22G1")], {"22G1": TYPE_22G1}
    ).containers
    assert codes(c) == {W.DG_MIXED_CLASSES}
    assert "3, 8" in c.warnings[0].detail
    # One class twice, or a single DG line, is fine.
    same = {L1: lines[L1], L2: lp.LineFacts(L2, 2, "More flammable", "3")}
    [ok] = lp.compute(
        rows, same, [lp.ContainerFacts(C1, None, "22G1")], {"22G1": TYPE_22G1}
    ).containers
    assert W.DG_MIXED_CLASSES not in codes(ok)


def test_ac3_rows_of_an_archived_container_count_as_unassigned() -> None:
    gone = uuid.uuid4()
    result = plan([row(container=gone, count=3)])
    assert result.unassigned_packages == 3


@given(
    weight=st.decimals(min_value="0.01", max_value="500", places=2),
    length=st.decimals(min_value="1", max_value="300", places=1),
    width=st.decimals(min_value="1", max_value="300", places=1),
    height=st.decimals(min_value="1", max_value="300", places=1),
    count=st.integers(min_value=1, max_value=200),
)
def test_ac4_unit_conversion_property(
    weight: Decimal, length: Decimal, width: Decimal, height: Decimal, count: int
) -> None:
    """Packages weighed in LBR and dimensioned in CMT give the same plan as the same packages
    in KGM and MTR."""
    in_lbr = row(
        count=count,
        gross=str(weight),
        unit="LBR",
        dims=(str(length), str(width), str(height), "CMT"),
    )
    kg = weight * Decimal("0.45359237")  # the exact international pound
    m_length, m_width, m_height = (convert(d, "CMT", "MTR") for d in (length, width, height))
    in_si = row(
        count=count,
        gross=str(kg),
        unit="KGM",
        dims=(str(m_length), str(m_width), str(m_height), "MTR"),
    )
    [a] = plan([in_lbr]).containers
    [b] = plan([in_si]).containers
    expected_kg = (kg * count).quantize(Decimal("0.01"))
    assert abs(a.gross_weight_kg - expected_kg) <= Decimal("0.01") * count
    assert abs(a.gross_weight_kg - b.gross_weight_kg) <= Decimal("0.01")
    assert a.volume_cbm is not None
    assert b.volume_cbm is not None
    assert abs(a.volume_cbm - b.volume_cbm) <= Decimal("0.001") * count


def test_ac4_a_known_pound_and_centimetre_case() -> None:
    # 1,000 lb = 453.59237 kg; 100 x 100 x 100 cm = 1 m3.
    [c] = plan(
        [row(count=10, gross="1000", unit="LBR", dims=("100", "100", "100", "CMT"))]
    ).containers
    assert c.gross_weight_kg == Decimal("4535.92")
    assert c.volume_cbm == Decimal("10.000")
