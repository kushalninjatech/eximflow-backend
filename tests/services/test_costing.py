"""The cost-sheet ladder (ADR 0086): Incoterms 2020 stages, percentages of the price, insurance on
the cover, per-lot allocation, FX, the reverse calculation, incentives on FOB, rounding once per
printed amount, and property checks (columns add up; prices never fall up the ladder)."""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from app.core.order_constants import IncotermCode
from app.core.sales_constants import LADDER, TERM_STAGES, CostBasis, CostElementCode, CostStage
from app.services.costing import (
    CostingError,
    CostingInput,
    CostingResult,
    CostLineIn,
    ElementIn,
    FxRateIn,
    IncentiveIn,
    calculate,
)

D = Decimal
I = IncotermCode  # noqa: E741
E = CostElementCode


def el(code: CostElementCode, basis: CostBasis = CostBasis.PER_LOT, **kw: object) -> ElementIn:
    return ElementIn(code, basis, **kw)  # type: ignore[arg-type]


def acetone(**kw: object) -> CostLineIn:
    values: dict[str, object] = {
        "quantity": D("1000"),
        "unit": "KGM",
        "unit_cost": D("1.00"),
        "packing_cost": D("0.05"),
    }
    values.update(kw)
    return CostLineIn(**values)  # type: ignore[arg-type]


EXPORT_ELEMENTS = (
    el(E.INLAND_ORIGIN, amount=D("200")),
    el(E.EXPORT_CLEARANCE, amount=D("100")),
    el(E.ORIGIN_TERMINAL, amount=D("150")),
    el(E.MAIN_FREIGHT, amount=D("1200")),
    el(E.INSURANCE, CostBasis.PERCENT, rate_pct=D("0.2")),
    el(E.COMMISSION, CostBasis.PERCENT, rate_pct=D("2")),
    el(E.DESTINATION_TERMINAL, amount=D("300")),
    el(E.DUTIES_TAXES, CostBasis.PERCENT, rate_pct=D("5")),
)


def sheet(**kw: object) -> CostingResult:
    values: dict[str, object] = {
        "currency": "USD",
        "margin_pct": D("10"),
        "incoterm": I.CIF,
        "lines": [acetone()],
        "elements": EXPORT_ELEMENTS,
    }
    values.update(kw)
    return calculate(CostingInput(**values))  # type: ignore[arg-type]


# ---------------------------------------------------------------- the stages of each term


def test_term_stages_follow_incoterms_2020() -> None:
    s = CostStage
    assert TERM_STAGES[I.EXW] == {s.ORIGIN, s.PRICE}
    assert TERM_STAGES[I.FCA] == TERM_STAGES[I.FAS] == {s.ORIGIN, s.PRICE, s.EXPORT}
    assert TERM_STAGES[I.FOB] == TERM_STAGES[I.FCA] | {s.LOADING}
    assert TERM_STAGES[I.CFR] == TERM_STAGES[I.CPT] == TERM_STAGES[I.FOB] | {s.CARRIAGE}
    assert TERM_STAGES[I.CIF] == TERM_STAGES[I.CIP] == TERM_STAGES[I.CFR] | {s.INSURANCE}
    assert TERM_STAGES[I.DAP] == TERM_STAGES[I.CIF] | {s.DESTINATION}
    # DPU: the seller unloads; DDP: the seller clears import and pays duties, but doesn't unload.
    assert TERM_STAGES[I.DPU] == TERM_STAGES[I.DAP] | {s.UNLOADING}
    assert TERM_STAGES[I.DDP] == TERM_STAGES[I.DAP] | {s.IMPORT}
    assert s.UNLOADING not in TERM_STAGES[I.DDP]
    assert tuple(LADDER) == tuple(TERM_STAGES)


def test_exw_covers_goods_packing_and_price_shares_only() -> None:
    exw = sheet().term(I.EXW)
    # C = 1000 + 50; P = 1050 / (1 - 0.10 - 0.02) = 1193.1818…
    assert exw.lines[0].unit_price == D("1.1932")
    assert exw.price_total == D("1193.20")
    assert [(c.code, c.amount) for c in exw.components] == [
        ("goods", D("1000.00")),
        ("packing", D("50.00")),
        ("commission", D("23.86")),
    ]
    assert exw.cost_total == D("1050.00")
    assert exw.percent_total == D("23.86")
    assert exw.margin_amount == D("119.34")
    assert exw.margin_pct == D("10.00")
    # The buyer exports under EXW: no export incentive.
    assert exw.incentives == ()


def test_fob_adds_export_and_loading() -> None:
    fob = sheet().term(I.FOB)
    assert fob.cost_total == D("1500.00")
    assert fob.lines[0].unit_price == D("1.7045")
    assert fob.price_total == D("1704.50")
    assert {c.code for c in fob.components} == {
        "goods",
        "packing",
        "inland_origin",
        "export_clearance",
        "origin_terminal",
        "commission",
    }


def test_cif_insures_110_percent_of_its_own_price() -> None:
    cif = sheet().term(I.CIF)
    # P = 2700 / (1 - 0.10 - 0.02 - 0.002 * 1.10) = 3075.8715…
    assert cif.selected is True
    assert cif.lines[0].unit_price == D("3.0759")
    assert cif.price_total == D("3075.90")
    insurance = next(c for c in cif.components if c.code == "insurance")
    assert insurance.amount == D("6.77")
    assert insurance.percent is True
    assert cif.margin_amount + cif.cost_total + cif.percent_total == cif.price_total


def test_cfr_has_freight_but_no_insurance() -> None:
    cfr = sheet().term(I.CFR)
    codes = {c.code for c in cfr.components}
    assert "main_freight" in codes
    assert "insurance" not in codes
    assert cfr.selected is False


def test_ddp_adds_duties_on_its_price_and_dpu_doesnt() -> None:
    result = sheet()
    ddp, dpu = result.term(I.DDP), result.term(I.DPU)
    assert "duties_taxes" in {c.code for c in ddp.components}
    assert "duties_taxes" not in {c.code for c in dpu.components}
    duties = next(c for c in ddp.components if c.code == "duties_taxes")
    assert duties.amount == D("181.20")


def test_unloading_only_in_dpu() -> None:
    result = sheet(elements=(*EXPORT_ELEMENTS, el(E.UNLOADING, amount=D("80"))))
    assert result.term(I.DPU).cost_total == result.term(I.DAP).cost_total + D("80")
    assert result.term(I.DDP).cost_total == result.term(I.DAP).cost_total


def test_other_cost_at_a_named_stage() -> None:
    result = sheet(
        elements=(el(E.OTHER, amount=D("40"), stage=CostStage.CARRIAGE, label="Seal fee"),)
    )
    assert result.term(I.FOB).cost_total == D("1050.00")
    assert result.term(I.CFR).cost_total == D("1090.00")


def test_fixed_bank_charges_apply_at_every_term() -> None:
    result = sheet(elements=(el(E.BANK_CHARGES, amount=D("25")),))
    assert {result.term(t).cost_total for t in LADDER} == {D("1075.00")}


# ---------------------------------------------------------------- incentives


def test_incentives_are_a_share_of_the_fob_value_shown_beside_the_margin() -> None:
    result = sheet(incentives=[IncentiveIn("RODTEP", "RoDTEP", D("1.2"))])
    fob = result.term(I.FOB)
    cif = result.term(I.CIF)
    assert fob.incentives[0].amount == D("20.45")  # 1.2% of 1704.50
    assert cif.incentives_total == D("20.45")
    assert cif.margin_with_incentives == cif.margin_amount + D("20.45")
    assert cif.margin_with_incentives_pct == D("10.67")
    # Incentives don't lower the price.
    assert cif.price_total == sheet().term(I.CIF).price_total
    assert result.term(I.EXW).incentives_total == 0


# ---------------------------------------------------------------- allocation and FX


def test_per_lot_costs_follow_each_lines_goods_value() -> None:
    lines = [
        acetone(ref="a"),
        acetone(ref="b", quantity=D("500"), unit_cost=D("2.10"), packing_cost=D("0")),
    ]
    result = sheet(lines=lines, elements=(el(E.MAIN_FREIGHT, amount=D("1200")),))
    cfr = result.term(I.CFR)
    # Goods+packing: a = 1050, b = 1050 → freight splits 600 / 600.
    a, b = cfr.lines
    assert (a.ref, b.ref) == ("a", "b")
    assert a.exact_by_stage[CostStage.CARRIAGE] == D("600")
    assert b.exact_by_stage[CostStage.CARRIAGE] == D("600")
    assert cfr.cost_total == D("3300.00")


def test_per_lot_on_one_line_and_per_unit() -> None:
    lines = [acetone(), acetone(quantity=D("200"))]
    result = sheet(
        lines=lines,
        elements=(
            el(E.INLAND_ORIGIN, amount=D("90"), line=2),
            el(E.EXPORT_CLEARANCE, CostBasis.PER_UNIT, amount=D("0.01")),
        ),
    )
    fca = result.term(I.FCA)
    assert fca.lines[1].exact_by_stage[CostStage.EXPORT] == D("92.00")
    assert fca.lines[0].exact_by_stage[CostStage.EXPORT] == D("10.00")


def test_zero_value_lines_share_a_lot_equally() -> None:
    lines = [acetone(unit_cost=D(0), packing_cost=D(0)), acetone(unit_cost=D(0), packing_cost=D(0))]
    result = sheet(lines=lines, elements=(el(E.MAIN_FREIGHT, amount=D("100")),))
    first, second = result.term(I.CFR).lines
    assert first.exact_by_stage[CostStage.CARRIAGE] == second.exact_by_stage[CostStage.CARRIAGE]


def test_costs_in_another_currency_use_the_rate() -> None:
    result = sheet(
        lines=[acetone(unit_cost=D("83.25"), packing_cost=D("0"), cost_currency="INR")],
        elements=(el(E.INLAND_ORIGIN, amount=D("16650"), currency="INR"),),
        fx_rates=[FxRateIn("USD", "INR", D("83.25"))],
    )
    assert result.term(I.EXW).cost_total == D("1000.00")
    assert result.term(I.FCA).cost_total == D("1200.00")
    assert [(r.base, r.quote) for r in result.fx_used] == [("USD", "INR")]


def test_direct_rate_multiplies() -> None:
    result = sheet(
        lines=[acetone(unit_cost=D("100"), packing_cost=D("0"), cost_currency="INR")],
        elements=(),
        fx_rates=[FxRateIn("INR", "USD", D("0.012"))],
    )
    assert result.term(I.EXW).cost_total == D("1200.00")


def test_missing_rate_is_refused() -> None:
    with pytest.raises(CostingError) as exc:
        sheet(lines=[acetone(cost_currency="EUR")], elements=())
    assert exc.value.code == "fx_rate_missing"


def test_jpy_rounds_to_whole_yen() -> None:
    result = sheet(currency="JPY", lines=[acetone(unit_cost=D("150"))], elements=())
    exw = result.term(I.EXW)
    assert exw.price_total == exw.price_total.quantize(D(1))


# ---------------------------------------------------------------- reverse calculation


def test_reverse_from_a_target_fob_price() -> None:
    result = sheet(lines=[acetone(target_unit_price=D("1.80"))], target_incoterm=I.FOB)
    # m = 1 - 0.02 - 1500 / 1800 = 14.67 %
    assert result.margins[0].margin_pct == D("14.67")
    assert result.margins[0].from_target is True
    fob = result.term(I.FOB)
    assert fob.lines[0].unit_price == D("1.8000")
    assert fob.price_total == D("1800.00")
    # The other terms are priced with that margin.
    assert result.term(I.CIF).price_total > D("3075.90")


def test_reverse_target_below_cost_gives_a_negative_margin() -> None:
    result = sheet(lines=[acetone(target_unit_price=D("1.00"))], target_incoterm=I.FOB)
    assert result.margins[0].margin_pct < 0
    assert result.term(I.FOB).margin_amount < 0


def test_reverse_uses_the_quotation_term_when_no_target_term() -> None:
    result = sheet(lines=[acetone(target_unit_price=D("3.20"))], incoterm=I.CIF, margin_pct=None)
    assert result.term(I.CIF).lines[0].unit_price == D("3.2000")


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"lines": []}, "no_lines"),
        ({"lines": [acetone(quantity=D(0))]}, "quantity_not_positive"),
        ({"lines": [acetone(unit_cost=D(-1))]}, "negative_amount"),
        ({"margin_pct": None}, "margin_required"),
        ({"margin_pct": D(100)}, "margin_out_of_range"),
        ({"currency": "XAU"}, "unknown_currency"),
        ({"lines": [acetone(target_unit_price=D(0))]}, "target_not_positive"),
        (
            {"lines": [acetone(target_unit_price=D(2))], "incoterm": None},
            "target_incoterm_required",
        ),
        (
            {"elements": (el(E.MAIN_FREIGHT, CostBasis.PERCENT, rate_pct=D(1)),)},
            "percent_not_allowed",
        ),
        ({"elements": (el(E.COMMISSION, CostBasis.PERCENT),)}, "percent_needs_rate"),
        (
            {"elements": (el(E.COMMISSION, CostBasis.PERCENT, rate_pct=D(100)),)},
            "percent_out_of_range",
        ),
        ({"elements": (el(E.MAIN_FREIGHT),)}, "amount_needs_amount"),
        ({"elements": (el(E.MAIN_FREIGHT, amount=D(-1)),)}, "negative_amount"),
        ({"elements": (el(E.MAIN_FREIGHT, amount=D(1), line=2),)}, "element_line_unknown"),
        (
            {"elements": (el(E.MAIN_FREIGHT, amount=D(1), stage=CostStage.ORIGIN),)},
            "stage_only_other",
        ),
        (
            {"elements": (el(E.MAIN_FREIGHT, amount=D(1)), el(E.MAIN_FREIGHT, amount=D(2)))},
            "duplicate_element",
        ),
        (
            {"elements": (el(E.COMMISSION, CostBasis.PERCENT, rate_pct=D(1), cover_pct=D(110)),)},
            "cover_only_insurance",
        ),
        (
            {"elements": (el(E.INSURANCE, CostBasis.PERCENT, rate_pct=D(1), cover_pct=D(90)),)},
            "cover_out_of_range",
        ),
        (
            {
                "lines": [acetone(), acetone(unit="MTR")],
                "elements": (el(E.MAIN_FREIGHT, CostBasis.PER_UNIT, amount=D(1)),),
            },
            "per_unit_mixed_units",
        ),
        (
            {"elements": (el(E.COMMISSION, CostBasis.PERCENT, rate_pct=D("95")),)},
            "percentages_too_high",
        ),
        (
            {
                "incentives": [
                    IncentiveIn("RODTEP", "RoDTEP", D(1)),
                    IncentiveIn("RODTEP", "RoDTEP", D(2)),
                ]
            },
            "duplicate_incentive",
        ),
        (
            {"lines": [acetone(cost_currency="EUR")], "fx_rates": [FxRateIn("EUR", "USD", D(0))]},
            "fx_rate_not_positive",
        ),
    ],
)
def test_refusals(kwargs: dict[str, object], code: str) -> None:
    with pytest.raises(CostingError) as exc:
        sheet(**kwargs)
    assert exc.value.code == code
    assert exc.value.message


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        CostLineIn(quantity=1.5, unit="KGM")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ElementIn(E.MAIN_FREIGHT, CostBasis.PER_LOT, amount=1.0)  # type: ignore[arg-type]


def test_non_finite_is_refused() -> None:
    with pytest.raises(CostingError):
        CostLineIn(quantity=D("NaN"), unit="KGM")


# ---------------------------------------------------------------- properties


def _random_sheet(rng: random.Random) -> CostingInput:
    n = rng.randint(1, 4)
    lines = [
        CostLineIn(
            quantity=D(rng.randint(1, 50_000)),
            unit="KGM",
            unit_cost=D(rng.randint(0, 50_000)) / 100,
            packing_cost=D(rng.randint(0, 500)) / 100,
            ref=str(i),
        )
        for i in range(n)
    ]
    elements: list[ElementIn] = []
    for code in (E.INLAND_ORIGIN, E.ORIGIN_TERMINAL, E.MAIN_FREIGHT, E.DESTINATION_TERMINAL):
        if rng.random() < 0.7:
            elements.append(el(code, amount=D(rng.randint(0, 500_000)) / 100))
    if rng.random() < 0.7:
        elements.append(el(E.INSURANCE, CostBasis.PERCENT, rate_pct=D(rng.randint(1, 80)) / 100))
    if rng.random() < 0.5:
        elements.append(el(E.COMMISSION, CostBasis.PERCENT, rate_pct=D(rng.randint(0, 500)) / 100))
    if rng.random() < 0.4:
        elements.append(
            el(E.EXPORT_CLEARANCE, CostBasis.PER_UNIT, amount=D(rng.randint(0, 50)) / 1000)
        )
    return CostingInput(
        currency=rng.choice(["USD", "EUR", "JPY", "KWD", "INR"]),
        lines=lines,
        elements=elements,
        margin_pct=D(rng.randint(-2000, 4000)) / 100,
        incoterm=rng.choice(list(LADDER)),
    )


@pytest.mark.parametrize("seed", range(150))
def test_columns_add_up_and_prices_never_fall_up_the_ladder(seed: int) -> None:
    result = calculate(_random_sheet(random.Random(seed)))
    by_term = {t.incoterm: t for t in result.terms}
    for t in result.terms:
        assert t.margin_amount + t.cost_total + t.percent_total == t.price_total
        assert t.price_total == sum(ln.line_total for ln in t.lines)
        assert t.cost_total == sum(c.amount for c in t.components if not c.percent)
        for ln in t.lines:
            assert ln.unit_price == ln.unit_price.quantize(D("0.0001"))
            assert ln.line_total == ln.line_total.quantize(D(1).scaleb(-result.minor_units))
    for lower, higher in (
        (I.EXW, I.FCA),
        (I.FCA, I.FOB),
        (I.FOB, I.CFR),
        (I.CFR, I.CIF),
        (I.CIF, I.DAP),
        (I.DAP, I.DPU),
        (I.DAP, I.DDP),
    ):
        for a, b in zip(by_term[lower].lines, by_term[higher].lines, strict=True):
            assert a.unit_price <= b.unit_price


@pytest.mark.parametrize("seed", range(60))
def test_reverse_reproduces_the_target_exactly(seed: int) -> None:
    rng = random.Random(1000 + seed)
    data = _random_sheet(rng)
    term = rng.choice(list(LADDER))
    forward = calculate(data)
    targets = [ln.unit_price for ln in forward.term(term).lines]
    if any(t <= 0 for t in targets):
        return
    reverse = calculate(
        CostingInput(
            currency=data.currency,
            lines=[
                CostLineIn(
                    quantity=ln.quantity,
                    unit=ln.unit,
                    unit_cost=ln.unit_cost,
                    packing_cost=ln.packing_cost,
                    target_unit_price=t,
                    ref=ln.ref,
                )
                for ln, t in zip(data.lines, targets, strict=True)
            ],
            elements=data.elements,
            target_incoterm=term,
        )
    )
    assert [ln.unit_price for ln in reverse.term(term).lines] == targets
