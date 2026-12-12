"""The export-control evaluation (#116, ADR 0284), hermetic: every status per line and regime,
licence coverage and balance (value through FX, quantity through units), the catch-all, stale
decisions, the seller pack's regimes and legend, rows to facts, and the CI/PI view. Regimes are
synthetic (no real pack declares one yet)."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.models.export_controls import ExportLicence
from app.models.orders import SalesOrderLine
from app.models.shipment import ShipmentLine
from app.packs.base import CountryPack
from app.packs.registry import get_pack
from app.services.compose.context import (
    ExportControlLineSnap,
    ExportControlSnap,
    export_control_view,
)
from app.services.export_controls import evaluation
from app.services.export_controls.decision_service import (
    licence_fact,
    order_line_fact,
    shipment_line_fact,
)
from app.services.export_controls.drawdowns import unmeasured_reasons
from app.services.export_controls.evaluation import (
    CheckFacts,
    CheckStatus,
    ClassFact,
    DecisionFact,
    LicenceFact,
    LineFact,
    covers,
    evaluate,
    licence_draw,
    problems,
)
from app.services.payments.matching import FxRate
from tests.services.export_controls.regimes import ear, regime

ON = date(2026, 12, 5)
ENTITY = uuid.uuid4()
BUYER = uuid.uuid4()
PRODUCT = uuid.uuid4()
OTHER_PRODUCT = uuid.uuid4()
LICENCE = uuid.uuid4()
LISTED = ClassFact("5A002", False)
NO = {"military_end_use": False, "wmd_concern": False, "sanctioned_end_user": False}


def line(
    no: int = 1,
    *,
    product: uuid.UUID | None = PRODUCT,
    qty: str = "20",
    unit: str = "C62",
    value: str | None = "20000",
    currency: str | None = "USD",
    line_id: uuid.UUID | None = None,
) -> LineFact:
    lid = line_id or uuid.uuid4()
    return LineFact(
        line_id=lid,
        decision_line_id=lid,
        line_no=no,
        product_id=product,
        quantity=Decimal(qty),
        unit=unit,
        value=Decimal(value) if value is not None else None,
        currency=currency,
    )


def licence(**kw: Any) -> LicenceFact:
    values: dict[str, Any] = {
        "id": LICENCE,
        "regime": "EAR",
        "entity_id": ENTITY,
        "kind": "global",
        "valid": True,
        "countries": frozenset({"AE"}),
        "end_users_named": True,
        "end_user_ids": frozenset({BUYER}),
        "items_named": True,
        "item_codes": frozenset({"5A002"}),
        "item_products": frozenset(),
        "currency": "USD",
        "value_balance": Decimal("380000"),  # cap 500,000, used 120,000
        "quantity_unit": None,
        "quantity_balance": None,
    }
    values.update(kw)
    return LicenceFact(**values)


def decision(**kw: Any) -> DecisionFact:
    values: dict[str, Any] = {
        "product_id": PRODUCT,
        "code": "5A002",
        "licence_required": True,
        "licence_id": LICENCE,
        "reason": None,
        "catch_all": None,
        "overridden": False,
    }
    values.update(kw)
    return DecisionFact(**values)


def facts(
    lines: list[LineFact],
    *,
    cls: ClassFact | None = None,
    unclassified: bool = False,
    decide: Callable[[LineFact], DecisionFact | None] | None = None,
    licences: list[LicenceFact] | None = None,
    regimes: tuple[str, ...] = ("EAR",),
    rates: tuple[FxRate, ...] = (),
    destination: str | None = "AE",
) -> CheckFacts:
    if cls is None and not unclassified:
        cls = LISTED
    classifications = {}
    if cls is not None:
        for ln in lines:
            if ln.product_id is not None:
                for r in regimes:
                    classifications[(ln.product_id, r)] = cls
    decisions = {}
    for ln in lines:
        d = decide(ln) if decide else None
        if d is not None and ln.decision_line_id is not None:
            for r in regimes:
                decisions[(ln.decision_line_id, r)] = d
    return CheckFacts(
        entity_id=ENTITY,
        destination=destination,
        end_user_id=BUYER,
        regimes=regimes,
        lines=tuple(lines),
        classifications=classifications,
        decisions=decisions,
        licences={lic.id: lic for lic in (licences if licences is not None else [licence()])},
        rates=rates,
        on=ON,
    )


def statuses(f: CheckFacts) -> list[CheckStatus]:
    return [r.status for r in evaluate(f)]


# ---------------------------------------------------------------- AC1 needs a decision


def test_ac1_listed_product_without_a_decision_needs_one() -> None:
    f = facts([line()])
    [result] = evaluate(f)
    assert result.status is CheckStatus.NEEDS_DECISION
    assert (result.regime, result.code, result.not_listed) == ("EAR", "5A002", False)
    assert problems([result]) == [
        {
            "line_id": str(result.line_id),
            "line_no": 1,
            "product_id": str(PRODUCT),
            "regime": "EAR",
            "status": "needs_decision",
        }
    ]


def test_ac1_no_licence_needed_with_a_reason_is_ok() -> None:
    d = decision(licence_required=False, licence_id=None, reason="NLR: no reason for control")
    assert statuses(facts([line()], decide=lambda _: d)) == [CheckStatus.OK]
    assert problems(evaluate(facts([line()], decide=lambda _: d))) == []


def test_ac1_no_licence_needed_without_a_reason_still_needs_a_decision() -> None:
    d = decision(licence_required=False, licence_id=None, reason=None)
    assert statuses(facts([line()], decide=lambda _: d)) == [CheckStatus.NEEDS_DECISION]


@pytest.mark.parametrize(
    "stale", [{"product_id": OTHER_PRODUCT}, {"code": "5A992"}, {"code": None}]
)
def test_a_decision_made_for_another_product_or_code_needs_a_new_one(
    stale: dict[str, Any],
) -> None:
    d = decision(licence_required=False, licence_id=None, reason="NLR", **stale)
    assert statuses(facts([line()], decide=lambda _: d)) == [CheckStatus.NEEDS_DECISION]


# ---------------------------------------------------------------- AC2 licence coverage and balance


def test_ac2_a_covering_licence_with_balance_is_ok() -> None:
    [r] = evaluate(facts([line()], decide=lambda _: decision()))
    assert r.status is CheckStatus.OK
    assert r.licence_id == LICENCE


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"countries": frozenset({"DE"})}, "destination"),
        ({"countries": frozenset()}, "no destinations named"),
        ({"valid": False}, "expired or not yet valid"),
        ({"entity_id": uuid.uuid4()}, "another entity's licence"),
        ({"regime": "REV_A"}, "another regime"),
        ({"end_user_ids": frozenset({uuid.uuid4()})}, "another end user"),
        ({"item_codes": frozenset({"5A992"})}, "another item"),
        ({"end_users_named": False, "end_user_ids": frozenset(), "kind": "individual"}, "ind."),
        ({"items_named": False, "item_codes": frozenset()}, "a global licence names no items"),
        ({"value_balance": Decimal("19999.99")}, "value balance"),
        ({"value_balance": Decimal("-1")}, "overdrawn"),
    ],
)
def test_ac2_a_licence_that_doesnt_cover_or_lacks_balance_is_insufficient(
    change: dict[str, Any], why: str
) -> None:
    [r] = evaluate(facts([line()], decide=lambda _: decision(), licences=[licence(**change)]))
    assert r.status is CheckStatus.LICENCE_INSUFFICIENT, why


def test_ac2_licence_required_without_a_licence_or_an_unknown_one_is_insufficient() -> None:
    assert statuses(facts([line()], decide=lambda _: decision(licence_id=None))) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]
    assert statuses(facts([line()], decide=lambda _: decision(), licences=[])) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]


def test_ac2_exact_balance_is_enough() -> None:
    lic = licence(value_balance=Decimal("20000"))
    assert statuses(facts([line()], decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.OK
    ]


def test_ac2_lines_sharing_a_licence_are_summed() -> None:
    lic = licence(value_balance=Decimal("30000"))
    two = [line(1), line(2)]
    assert statuses(facts(two, decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.LICENCE_INSUFFICIENT,
        CheckStatus.LICENCE_INSUFFICIENT,
    ]
    lic = licence(value_balance=Decimal("40000"))
    assert statuses(facts(two, decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.OK,
        CheckStatus.OK,
    ]


def test_ac2_a_line_without_a_price_can_t_be_measured_against_a_value_cap() -> None:
    assert statuses(facts([line(value=None)], decide=lambda _: decision())) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]
    # Without a value cap the price doesn't matter.
    lic = licence(value_balance=None)
    assert statuses(facts([line(value=None)], decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.OK
    ]


def test_ac2_value_is_converted_to_the_licence_currency() -> None:
    eur = line(value="10000", currency="EUR")
    rate = FxRate("EUR", "USD", date(2026, 12, 1), Decimal("1.10"))
    lic = licence(value_balance=Decimal("11000"))
    assert statuses(facts([eur], decide=lambda _: decision(), licences=[lic], rates=(rate,))) == [
        CheckStatus.OK
    ]
    lic = licence(value_balance=Decimal("10999.99"))
    assert statuses(facts([eur], decide=lambda _: decision(), licences=[lic], rates=(rate,))) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]
    # No rate within 30 days: never guessed.
    old = FxRate("EUR", "USD", date(2026, 10, 1), Decimal("1.10"))
    lic = licence(value_balance=Decimal("1000000"))
    assert statuses(facts([eur], decide=lambda _: decision(), licences=[lic], rates=(old,))) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]


def test_ac2_quantity_is_converted_to_the_licence_unit() -> None:
    tonnes = line(qty="2", unit="TNE")
    lic = licence(quantity_unit="KGM", quantity_balance=Decimal("2000"), value_balance=None)
    assert statuses(facts([tonnes], decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.OK
    ]
    lic = licence(quantity_unit="KGM", quantity_balance=Decimal("1999"), value_balance=None)
    assert statuses(facts([tonnes], decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]
    # Pieces can't be weighed.
    lic = licence(quantity_unit="KGM", quantity_balance=Decimal("9999"), value_balance=None)
    assert statuses(facts([line()], decide=lambda _: decision(), licences=[lic])) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]


def test_licence_draw_reports_each_amount_in_the_licence_terms() -> None:
    lic = licence(quantity_unit="KGM", quantity_balance=Decimal("1"))
    draw = licence_draw(line(qty="1.5", unit="TNE"), lic, (), ON)
    assert draw.value == Decimal("20000.00")
    assert draw.quantity == Decimal("1500")
    assert licence_draw(line(), licence(currency=None), (), ON).value is None


@pytest.mark.parametrize(
    ("kind", "users_named", "items_named", "expected"),
    [
        ("general", False, False, True),  # an OGEL names neither
        ("global", False, True, True),
        ("global", False, False, False),  # a global licence lists its items
        ("individual", False, True, False),  # an individual licence names its end user
        ("individual", True, True, True),
    ],
)
def test_coverage_by_licence_kind(
    kind: str, users_named: bool, items_named: bool, expected: bool
) -> None:
    lic = licence(
        kind=kind,
        end_users_named=users_named,
        end_user_ids=frozenset({BUYER}) if users_named else frozenset(),
        items_named=items_named,
        item_codes=frozenset({"5A002"}) if items_named else frozenset(),
    )
    got = covers(
        lic,
        regime="EAR",
        entity_id=ENTITY,
        destination="AE",
        end_user_id=BUYER,
        product_id=PRODUCT,
        code="5A002",
    )
    assert got is expected


def test_an_item_named_by_product_covers_it() -> None:
    lic = licence(item_codes=frozenset(), item_products=frozenset({PRODUCT}))
    kw: dict[str, Any] = {
        "regime": "EAR",
        "entity_id": ENTITY,
        "destination": "AE",
        "end_user_id": BUYER,
        "code": "5A002",
    }
    assert covers(lic, product_id=PRODUCT, **kw)
    assert not covers(lic, product_id=OTHER_PRODUCT, **kw)
    assert not covers(lic, product_id=PRODUCT, **{**kw, "destination": None})
    assert not covers(lic, product_id=PRODUCT, **{**kw, "end_user_id": None})


# ---------------------------------------------------------------- AC3 classification


def test_ac3_an_unclassified_product_needs_classification() -> None:
    [r] = evaluate(facts([line()], unclassified=True))
    assert r.status is CheckStatus.NEEDS_CLASSIFICATION
    assert (r.code, r.not_listed) == (None, None)


def test_ac3_a_line_without_a_product_needs_classification() -> None:
    assert statuses(facts([line(product=None)])) == [CheckStatus.NEEDS_CLASSIFICATION]


def _orphan(**kw: Any) -> LineFact:
    """A shipment line that came from no sales-order line."""
    return dataclasses.replace(line(**kw), decision_line_id=None)


def test_a_shipment_line_from_no_order_line_needs_one() -> None:
    """Decisions live on sales-order lines: a classified line with none can't be decided until it
    is linked to the order line it delivers (not a `needs_decision` nobody can settle)."""
    [r] = evaluate(facts([_orphan()]))
    assert (r.status, r.code, r.decision_line_id) == (CheckStatus.NEEDS_ORDER_LINE, "5A002", None)
    assert problems([r])[0]["status"] == "needs_order_line"
    assert statuses(facts([_orphan()], cls=NOT_LISTED)) == [CheckStatus.NEEDS_ORDER_LINE]
    # Classification still comes first.
    assert statuses(facts([_orphan()], unclassified=True)) == [CheckStatus.NEEDS_CLASSIFICATION]
    assert statuses(facts([_orphan(product=None)])) == [CheckStatus.NEEDS_CLASSIFICATION]


def test_every_line_is_checked_under_every_regime() -> None:
    results = evaluate(facts([line(2), line(1)], regimes=("EAR", "REV_A")))
    assert [(r.line_no, r.regime) for r in results] == [
        (1, "EAR"),
        (1, "REV_A"),
        (2, "EAR"),
        (2, "REV_A"),
    ]


# ---------------------------------------------------------------- AC4 catch-all


NOT_LISTED = ClassFact(None, True)


def _catch_all(**answers: Any) -> DecisionFact:
    return decision(code=None, licence_required=False, licence_id=None, catch_all=answers or None)


def test_ac4_not_listed_without_answers_needs_a_decision() -> None:
    assert statuses(facts([line()], cls=NOT_LISTED)) == [CheckStatus.NEEDS_DECISION]
    assert statuses(facts([line()], cls=NOT_LISTED, decide=lambda _: _catch_all())) == [
        CheckStatus.NEEDS_DECISION
    ]
    partial = _catch_all(military_end_use=False, wmd_concern=False)
    assert statuses(facts([line()], cls=NOT_LISTED, decide=lambda _: partial)) == [
        CheckStatus.NEEDS_DECISION
    ]


def test_ac4_clean_answers_are_ok() -> None:
    d = _catch_all(**NO)
    [r] = evaluate(facts([line()], cls=NOT_LISTED, decide=lambda _: d))
    assert r.status is CheckStatus.OK
    assert r.not_listed is True


@pytest.mark.parametrize("question", ["military_end_use", "wmd_concern", "sanctioned_end_user"])
def test_ac4_any_yes_is_flagged_until_overridden(question: str) -> None:
    answers = {**NO, question: True}
    flagged = _catch_all(**answers)
    assert statuses(facts([line()], cls=NOT_LISTED, decide=lambda _: flagged)) == [
        CheckStatus.CATCH_ALL_FLAGGED
    ]
    overridden = dataclasses.replace(flagged, overridden=True, reason="End use verified")
    assert statuses(facts([line()], cls=NOT_LISTED, decide=lambda _: overridden)) == [
        CheckStatus.OK
    ]


def test_ac4_a_licence_the_person_says_an_unlisted_item_needs_is_checked() -> None:
    d = decision(code=None, catch_all=NO)
    lic = licence(items_named=False, item_codes=frozenset(), kind="general")
    assert statuses(facts([line()], cls=NOT_LISTED, decide=lambda _: d, licences=[lic])) == [
        CheckStatus.OK
    ]
    lic = licence(countries=frozenset({"DE"}))
    assert statuses(facts([line()], cls=NOT_LISTED, decide=lambda _: d, licences=[lic])) == [
        CheckStatus.LICENCE_INSUFFICIENT
    ]


# ---------------------------------------------------------------- AC8 no regime


def test_ac8_no_regime_means_nothing_to_check() -> None:
    assert evaluate(facts([line()], regimes=())) == []


def test_ac8_real_packs_declare_no_regime_yet() -> None:
    for country in ("IN", "DE", "GB", "AE", "CN"):
        assert evaluation.seller_regimes(country, ON) == ()
    assert [r.code for r in evaluation.seller_regimes("US", ON)] == ["EAR"]
    assert evaluation.seller_regimes(None, ON) == ()


# ---------------------------------------------------------------- the seller pack's regimes


def _with(pack: CountryPack, *regimes: Any) -> Callable[[str | None], CountryPack]:
    def lookup(code: str | None) -> CountryPack:
        real = get_pack(code)
        if real.code != pack.code:
            return real
        return dataclasses.replace(real, export_control_regimes=tuple(regimes))

    return lookup


def test_seller_regimes_in_force_and_their_legend(monkeypatch: pytest.MonkeyPatch) -> None:
    dcs = ear(legend_treatment="DESTINATION_CONTROL_STATEMENT")
    future = regime("REV_A", effective_from=date(2027, 1, 1))
    monkeypatch.setattr(evaluation, "get_pack", _with(get_pack("US"), dcs, future))
    found = evaluation.seller_regimes("US", ON)
    assert [r.code for r in found] == ["EAR"]
    treatment = evaluation.legend_treatment("US", found[0], ON)
    assert treatment is not None
    assert treatment.legend is not None
    assert treatment.legend.startswith("These items are controlled by the U.S. Government")
    assert evaluation.legend_treatment("US", future, ON) is None
    assert evaluation.legend_treatment(None, dcs, ON) is None


# ---------------------------------------------------------------- rows to facts


def test_order_line_fact_counts_what_is_left_to_deliver() -> None:
    row = SalesOrderLine(
        id=uuid.uuid4(),
        line_no=3,
        product_id=PRODUCT,
        quantity=Decimal("20"),
        unit="C62",
        cancelled_qty=Decimal("5"),
        line_total=Decimal("20000"),
    )
    fact = order_line_fact(row, "USD")
    assert fact is not None
    assert (fact.quantity, fact.value, fact.currency) == (Decimal(15), Decimal(15000), "USD")
    assert fact.decision_line_id == row.id
    row.cancelled_qty = Decimal("20")
    assert order_line_fact(row, "USD") is None
    row.cancelled_qty, row.line_total = Decimal(0), None
    fact = order_line_fact(row, "USD")
    assert fact is not None
    assert (fact.value, fact.currency) == (None, None)


def test_order_line_fact_leaves_out_what_already_drew_a_licence() -> None:
    """A partly shipped line's drawn part is in the licence's `value_used` already: counting it
    again would show `licence_insufficient` on a confirmed order."""
    row = SalesOrderLine(
        id=uuid.uuid4(),
        line_no=1,
        product_id=PRODUCT,
        quantity=Decimal("20"),
        unit="C62",
        cancelled_qty=Decimal("0"),
        line_total=Decimal("20000"),
    )
    fact = order_line_fact(row, "USD", Decimal("15"))
    assert fact is not None
    assert (fact.quantity, fact.value) == (Decimal(5), Decimal(5000))
    shipped = order_line_fact(row, "USD", Decimal("20"))
    assert shipped is not None
    assert (shipped.quantity, shipped.value) == (Decimal(0), Decimal(0))
    # The line stays on the tab with nothing left to draw, under a tight balance too.
    lic = licence(value_balance=Decimal("0"))
    f = facts([shipped], decide=lambda _: decision(), licences=[lic])
    assert statuses(f) == [CheckStatus.OK]


def test_shipment_line_fact_takes_its_own_value_else_the_order_price() -> None:
    source = SalesOrderLine(
        id=uuid.uuid4(),
        line_no=1,
        product_id=PRODUCT,
        quantity=Decimal("100"),
        unit="C62",
        unit_price=Decimal("1000"),
        discount_pct=Decimal("10"),
    )
    own = ShipmentLine(
        id=uuid.uuid4(),
        line_no=1,
        product_id=None,
        sales_order_line_id=source.id,
        quantity=Decimal("20"),
        quantity_unit="C62",
        value_amount=Decimal("20000"),
        value_currency="USD",
    )
    fact = shipment_line_fact(own, source, "EUR")
    assert (fact.value, fact.currency, fact.product_id) == (Decimal(20000), "USD", PRODUCT)
    assert fact.decision_line_id == source.id
    own.value_amount, own.value_currency = None, None
    fact = shipment_line_fact(own, source, "EUR")
    assert (fact.value, fact.currency) == (Decimal("18000.0"), "EUR")
    own.quantity_unit = "KGM"
    assert shipment_line_fact(own, source, "EUR").value is None
    own.sales_order_line_id = None
    orphan = shipment_line_fact(own, None, None)
    assert (orphan.decision_line_id, orphan.product_id) == (None, None)


def test_unmeasured_reasons_name_each_amount_the_licence_keeps() -> None:
    lic = ExportLicence(currency="EUR", quantity_unit="KGM", number="D1")
    priced = line(currency="USD")
    assert unmeasured_reasons(priced, lic, Decimal(1), Decimal(1)) == []
    [rate, unit] = unmeasured_reasons(priced, lic, None, None)
    assert "USD to EUR" in rate
    assert "30 days" in rate
    assert "C62" in unit
    assert "KGM" in unit
    [price] = unmeasured_reasons(line(value=None, currency=None), lic, None, Decimal(1))
    assert "price" in price
    # A licence without a value (or quantity) term has nothing to miss there.
    bare = ExportLicence(currency=None, quantity_unit=None, number="D2")
    assert unmeasured_reasons(priced, bare, None, None) == []


def test_licence_fact_reads_coverage_and_balance() -> None:
    party = uuid.uuid4()
    row = ExportLicence(
        id=LICENCE,
        entity_id=ENTITY,
        regime="EAR",
        kind="global",
        valid_from=date(2026, 1, 1),
        valid_to=date(2027, 12, 31),
        currency="USD",
        value_cap=Decimal("500000"),
        value_used=Decimal("120000"),
        quantity_cap=None,
        quantity_used=Decimal(0),
        quantity_unit=None,
        countries=["AE"],
        end_users=[{"name": "Synthetic Gulf Telecom", "country": "AE", "party_id": str(party)}],
        items=[{"code": "5A002"}, {"product_id": str(PRODUCT)}],
        archived_at=None,
    )
    fact = licence_fact(row, ON)
    assert fact.valid
    assert fact.value_balance == Decimal("380000")
    assert fact.quantity_balance is None
    assert fact.end_user_ids == {party}
    assert fact.item_codes == frozenset({"5A002"})
    assert fact.item_products == frozenset({PRODUCT})
    assert not licence_fact(row, date(2028, 1, 1)).valid
    row.value_used = Decimal("500000")
    assert not licence_fact(row, ON).valid  # exhausted


# ---------------------------------------------------------------- AC7 the CI/PI view


def test_ac7_view_has_the_legend_and_each_controlled_code() -> None:
    snap = ExportControlSnap(
        legend="Synthetic legend.",
        lines=[ExportControlLineSnap(line_no=1, regime="EAR", code="5A002")],
    )
    assert export_control_view(snap) == {
        "legend": "Synthetic legend.",
        "lines": [{"line_no": 1, "regime": "EAR", "code": "5A002"}],
    }
    assert export_control_view(None) is None
    assert export_control_view(ExportControlSnap()) is None


# ---------------------------------------------------------------- #500 a fully shipped line


def _used_up() -> LicenceFact:
    """The licence the line's own shipment exhausted: no longer valid, nothing left."""
    return licence(valid=False, value_balance=Decimal(0))


def test_a_line_with_nothing_left_to_deliver_is_ok_on_a_used_up_licence() -> None:
    shipped = line(qty="0", value="0")
    [r] = evaluate(facts([shipped], decide=lambda _: decision(), licences=[_used_up()]))
    assert r.status is CheckStatus.OK
    assert r.licence_id == LICENCE
    assert problems([r]) == []


def test_a_line_with_something_left_on_a_used_up_licence_is_insufficient() -> None:
    rest = line(qty="5", value="5000")
    [r] = evaluate(facts([rest], decide=lambda _: decision(), licences=[_used_up()]))
    assert r.status is CheckStatus.LICENCE_INSUFFICIENT
    assert r.licence_id == LICENCE
    # A fully shipped line beside it doesn't change that, nor take any of the balance.
    done = line(2, qty="0", value="0")
    results = evaluate(facts([done, rest], decide=lambda _: decision(), licences=[_used_up()]))
    assert [x.status for x in results] == [CheckStatus.LICENCE_INSUFFICIENT, CheckStatus.OK]
