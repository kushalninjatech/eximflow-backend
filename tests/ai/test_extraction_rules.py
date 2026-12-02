"""Pure pieces of document reading: type features, validation/normalisation, registry and the
state machine."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from app.ai.extraction.doc_type import detect_type, same_family
from app.ai.extraction.registry import FieldRegistry, FieldSpec, TypeSpec
from app.ai.extraction.validation import agree, check_value, comparable, cross_field_issues
from app.ai.graphs.machine import END, GraphDefinitionError, StateMachine, StepLimitError, always
from app.core.document_constants import FieldDataType, FieldNormalizer
from evals.suites.extraction.runner import registry

# ---------------------------------------------------------------- document type features


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["DRAFT BILL OF LADING", "Shipper: X"], "BL_DRAFT"),
        (["OCEAN BILL OF LADING", "B/L No 1"], "BL"),
        (["Some Exports Ltd", "COMMERCIAL INVOICE", "Invoice No 7"], "CI"),
        (["PACKING LIST", "Invoice No INV-1"], "PL"),
        (["PROFORMA INVOICE"], "PI"),
        (["CERTIFICATE OF ANALYSIS"], "COA"),
        (["PHYTOSANITARY CERTIFICATE"], "PHYTO"),
        (["CERTIFICATE OF ORIGIN"], "COO"),
        (["DANGEROUS GOODS DECLARATION"], "DGD"),
        (["SAFETY DATA SHEET", "according to Regulation (EC) No 1907/2006"], "SDS"),
        (["BOOKING CONFIRMATION"], "BKG"),
        (["PAYMENT ADVICE"], "PAYMENT_ADVICE"),
        ([":27:1/1", ":20:LC1", ":31D:261231US", ":32B:USD1,00", ":40A:IRREVOCABLE"], "LC"),
    ],
)
def test_title_features_name_the_type(lines: list[str], expected: str) -> None:
    features = detect_type(lines)
    assert features.best == expected
    assert features.decided
    assert features.confidence == 0.95


def test_a_phrase_below_the_title_zone_is_weak_evidence() -> None:
    lines = ["Acme Exports", *["x"] * 10, "see commercial invoice no 7"]
    assert detect_type(lines).best is None


def test_two_titles_with_no_clear_winner_decide_nothing() -> None:
    assert detect_type(["COMMERCIAL INVOICE", "PACKING LIST"]).best is None


def test_no_title_decides_nothing() -> None:
    features = detect_type(["hello", "world"])
    assert not features.decided
    assert features.confidence == 0.0
    assert features.scores == {}


def test_longer_phrases_win_over_contained_ones() -> None:
    features = detect_type(["DRAFT BILL OF LADING"])
    assert "BL" not in features.scores


def test_document_families() -> None:
    assert same_family("BL", "BL_DRAFT")
    assert same_family("COO", "COO_PREF")
    assert same_family("CI", "CI")
    assert not same_family("CI", "PL")


# ---------------------------------------------------------------- validation


def spec(key: str) -> FieldSpec:
    return registry().fields[key]


@pytest.mark.parametrize(
    ("key", "value", "normalized", "passed"),
    [
        ("equipment.container_number", "MSCU1234566", "MSCU1234566", True),
        ("equipment.container_number", "MSCU 123456-6", "MSCU123456-6", True),
        ("equipment.container_number", "MSCU1234567", "MSCU1234567", False),
        ("goods.hs_code", "5205.23.10", "52052310", True),
        ("goods.hs_code", "5205.2", "52052", False),
        ("dg.un_number", "UN 1090", "1090", True),
        ("dg.class", "Class 3", "CLASS3", True),
        ("dg.class", "Class 77", "CLASS77", False),
        ("invoice.currency", "USD", "USD", True),
        ("invoice.currency", "XYZ", "XYZ", False),
        ("invoice.amount", "USD 1,250.50", {"amount": "1250.5000", "currency": "USD"}, True),
        ("invoice.amount", "QQQ 10", {"amount": "10.0000", "currency": "QQQ"}, False),
        ("transport.pol", "Nhava Sheva (INNSA)", "INNSA", True),
        ("transport.pol", "INNSA", "INNSA", True),
        ("transport.pol", "Nhava Sheva", None, None),
        ("transport.pod", "ZZABC", "ZZABC", False),
        ("invoice.date", "2026-12-07", "2026-12-07", True),
        ("invoice.date", "December 07, 2026", "2026-12-07", True),
        ("invoice.date", "03/04/2026", None, False),
        ("lc.expiry_date", "261231", "2026-12-31", True),
        ("lc.expiry_date", "261341", None, False),
        ("goods.gross_weight_kg", "12,450.00 KGS", {"value": "12450", "unit": "KGM"}, True),
        ("goods.gross_weight_kg", "12 parsecs", None, False),
        ("goods.packages_count", "500 BALES", 500, True),
        ("consignee.text", "Busan Co., Ltd.", "BUSAN CO LTD", None),
        ("container.numbers", "MSCU1234566, MSCU1234567", ["MSCU1234566", "MSCU1234567"], False),
        ("lc.issuing_bank_bic", "DEUTDEFF", "DEUTDEFF", True),
    ],
)
def test_check_value(key: str, value: str, normalized: object, passed: bool | None) -> None:
    check = check_value(spec(key), value)
    assert check.normalized == normalized
    assert check.passed is passed
    assert bool(check.issues) is (passed is False)


def test_cross_field_rules() -> None:
    issues = cross_field_issues(
        {
            "goods.gross_weight_kg": {"value": "800", "unit": "KGM"},
            "goods.net_weight_kg": {"value": "900", "unit": "KGM"},
            "transport.etd": "2026-12-10",
            "transport.eta": "2026-12-01",
        }
    )
    assert [i.keys for i in issues] == [
        ("goods.gross_weight_kg", "goods.net_weight_kg"),
        ("transport.etd", "transport.eta"),
    ]
    assert cross_field_issues({"goods.gross_weight_kg": "x", "transport.etd": None}) == []


def test_comparable_forms() -> None:
    assert comparable("Rhein  GmbH", None) == "rhein gmbh"
    assert comparable("x", "X") == "'X'"
    assert agree(["b", "a"], ["a", "b"])


# ---------------------------------------------------------------- registry


def test_registry_lists_types_and_fields_for_prompts() -> None:
    reg = FieldRegistry.build(
        [
            FieldSpec("a.b", "A B", FieldDataType.TEXT),
            FieldSpec("line.qty", "Qty", FieldDataType.NUMBER, FieldNormalizer.DECIMAL, True),
            FieldSpec("weird.row", "W", FieldDataType.TEXT, is_row_field=True),
        ],
        [TypeSpec("CI", "Invoice", ("a.b", "line.qty", "missing.key")), TypeSpec("OTHER", "O", ())],
    )
    assert [f.key for f in reg.fields_for("CI")] == ["a.b", "line.qty"]
    assert reg.fields_for("NOPE") == []
    assert reg.type_list() == "- CI: Invoice\n- OTHER: Other document"
    assert reg.field_list(reg.fields_for("CI")) == "- a.b: A B\n- line.qty: Qty (table `line`)"
    assert reg.type_label("CI") == "Invoice (CI)"
    assert reg.type_label("X") == "X"
    assert reg.fields["weird.row"].table is None


def test_the_seeded_registry_covers_the_synthetic_document_types() -> None:
    reg = registry()
    for code in ("PI", "CI", "PL", "BL_DRAFT", "BKG", "COA", "PHYTO", "COO", "LC", "DGD"):
        assert reg.fields_for(code), code


# ---------------------------------------------------------------- state machine


class S(BaseModel):
    trail: list[str] = []
    stop: bool = False


def machine(max_steps: int = 50) -> StateMachine[S]:
    async def node(name: str, state: S) -> S:
        state.trail.append(name)
        return state

    async def a(s: S) -> S:
        return await node("a", s)

    async def b(s: S) -> S:
        return await node("b", s)

    async def c(s: S) -> S:
        return await node("c", s)

    return StateMachine(
        name="t",
        start="a",
        nodes={"a": a, "b": b, "c": c},
        routes={"a": lambda s: END if s.stop else "b", "b": always("c"), "c": always(END)},
        max_steps=max_steps,
    )


async def test_machine_runs_nodes_in_route_order_and_checkpoints_each() -> None:
    seen: list[str] = []

    async def checkpoint(step: str, state: S) -> None:
        seen.append(step)

    state = await machine().run(S(), checkpoint=checkpoint)
    assert state.trail == ["a", "b", "c"] == seen


async def test_machine_resumes_after_the_last_checkpointed_node() -> None:
    assert (await machine().run(S(), resume_after="a")).trail == ["b", "c"]
    assert (await machine().run(S(), resume_after="c")).trail == []


async def test_machine_routes_to_end_early() -> None:
    assert (await machine().run(S(stop=True))).trail == ["a"]


async def test_machine_step_limit() -> None:
    async def loop(s: S) -> S:
        return s

    m = StateMachine(
        name="loop", start="x", nodes={"x": loop}, routes={"x": always("x")}, max_steps=5
    )
    with pytest.raises(StepLimitError):
        await m.run(S())


async def test_machine_definition_errors() -> None:
    async def n(s: S) -> S:
        return s

    with pytest.raises(GraphDefinitionError):
        StateMachine(name="t", start="nope", nodes={"x": n}, routes={"x": always(END)})
    with pytest.raises(GraphDefinitionError):
        StateMachine(name="t", start="x", nodes={"x": n}, routes={})
    with pytest.raises(GraphDefinitionError):
        StateMachine(
            name="t", start="x", nodes={"x": n}, routes={"x": always(END), "y": always(END)}
        )
    bad = StateMachine(name="t", start="x", nodes={"x": n}, routes={"x": always("ghost")})
    with pytest.raises(GraphDefinitionError):
        await bad.run(S())
