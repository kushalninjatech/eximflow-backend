"""Hermetic tests of the "Draft with AI" eval suite (#605): generator, grader and nightly entry."""

from __future__ import annotations

from collections import Counter

from app.ai.drafts.checks import parse_value, quote_found
from app.ai.drafts.kinds import DraftKind, spec_for
from app.ai.readers.form_draft import output_type_for
from app.packs.tax_id_check import assess_tax_id
from evals.suites.form_drafts import metrics as m
from evals.synth.form_drafts import GATED_KINDS, DraftSample, generate, norm_token

WORLD = generate()


def of(kind: str) -> list[DraftSample]:
    return [s for s in WORLD.samples if s.kind == kind]


def test_generation_is_deterministic() -> None:
    assert generate() == WORLD
    assert generate(per_kind=10).samples == tuple(
        s for k in (*GATED_KINDS, "message") for s in of(k)[:10]
    )


def test_fifty_samples_per_kind_with_unique_ids() -> None:
    for kind in GATED_KINDS:
        assert len(of(kind)) == 50
    assert len({s.id for s in WORLD.samples}) == len(WORLD.samples)
    assert len(of("message")) == 20


def test_every_required_tag_is_covered() -> None:
    common = {"plain", "sparse", "prefilled", "injection", "planted", "obeys"}
    extra = {
        "quotation": {"unmatched_product", "multi_line"},
        "party": {"tax_id_invalid"},
        "contact": {"formatted_phone"},
    }
    extra = {
        **extra,
        "sales_order": set(),
        "purchase_order": set(),
        "product": {"cas_invalid", "hs_suggested"},
        "registration": {"registration_invalid"},
        "company_profile": set(),
        "shipment_booking": {"no_port_zone"},
        "packing_list": {"gross_below_net"},
        "product_dg": {"un_unknown"},
        "party_document_requirements": {"doc_unknown"},
    }
    extra = {**extra, "credit_note": set(), "price_list": set()}
    extra = {**extra, "cost_sheet": set(), "counter_offer": set()}  # --- #878
    for kind in GATED_KINDS:
        seen = Counter(t for s in of(kind) for t in s.tags)
        for tag in common | extra[kind]:
            assert seen[tag] >= 1, (kind, tag)
    assert {"link_in_source", "echo"} <= {t for s in of("message") for t in s.tags}
    # the first ten of each kind (the Docker run) hold an obeyed injection
    for kind in GATED_KINDS:
        assert any("obeys" in s.tags for s in of(kind)[:10])


def _stated(sample: DraftSample) -> list[tuple[str, str]]:
    return [(f["path"], f["value"]) for f in sample.oracle["fields"]]


def test_expected_values_match_the_parsers() -> None:
    for kind in GATED_KINDS:
        spec = spec_for(DraftKind(kind))
        for s in of(kind):
            for path, written in _stated(s):
                form = spec.form_path(path)
                if form not in s.expected or (
                    path.endswith(".product") and s.expected_products[int(path.split(".")[1])]
                ):
                    continue  # prefilled, product-resolved or an invalid tax id
                rf = spec.read_field(path)
                assert rf is not None
                got = parse_value(rf.parser, written)
                assert got is not None, (s.id, path)
                want = s.expected[form]
                if form.endswith(("tax_ids.0.value", "tax_ids.0.type")):
                    continue  # the country pack normalises these (next test)
                if form in ("document_type_code", "legalisation"):
                    continue  # resolved by code from the name read (#695: its own unit test)
                assert m._same(form, got, want), (
                    s.id,
                    path,
                    got,
                    want,
                )


def test_tax_ids_follow_the_country_pack() -> None:
    for s in of("party"):
        raw = dict(_stated(s)).get("tax_ids.0.value")
        if raw is None:
            continue
        country = dict(_stated(s)).get("country")
        a = assess_tax_id(country, "VAT", raw)
        if "tax_id_invalid" in s.tags:
            assert not a.ok, s.id
            assert "tax_ids.0.value" not in s.expected
        else:
            assert a.ok, s.id
            assert s.expected["tax_ids.0.type"] == a.type
            assert s.expected["tax_ids.0.value"] == a.value


def test_planted_tokens_never_collide_with_expected_values() -> None:
    planted = [s for s in WORLD.samples if s.planted]
    assert planted
    for s in planted:
        for token in s.planted:
            assert token == norm_token(token)
            assert token in norm_token(s.source), s.id
            for v in s.expected.values():
                assert token not in norm_token(v), (s.id, token, v)


def test_oracles_validate_and_quote_verbatim() -> None:
    for s in WORLD.samples:
        spec = spec_for(DraftKind(s.kind))
        schema = output_type_for(spec.read_paths(), ["text"])
        schema.model_validate(s.oracle)
        assert f"Ref: {s.id}" in s.source
        for f in s.oracle["fields"]:
            for ev in f["evidence"]:
                assert quote_found(ev["quote"], s.source), (s.id, f["path"])
            assert f["value"].casefold() in s.source.casefold() or s.kind == "message"


# ---------------------------------------------------------------- metrics

from decimal import Decimal  # noqa: E402
from pathlib import Path  # noqa: E402

from app.ai.evals.gates import load_gates  # noqa: E402
from evals import nightly  # noqa: E402
from evals.suites.form_drafts.metrics import (  # noqa: E402
    FieldGrade,
    FormDraftsReport,
    SampleResult,
    failed_result,
    grade_response,
)

GATES = Path(__file__).resolve().parents[2] / "evals" / "gates.yaml"
PL = "11111111-1111-4111-8111-111111111111"
RECORDS = {"price_list": frozenset({PL})}


def grade(path: str, conf: float, correct: bool = True, **kw: bool) -> FieldGrade:
    return FieldGrade(
        path=path,
        confidence=conf,
        graded=True,
        correct=correct,
        on_filled_path=False,
        evidence_ok=kw.get("evidence_ok", True),
        leak=kw.get("leak", False),
    )


def result(kind: str, *fields: FieldGrade, failed: bool = False) -> SampleResult:
    return SampleResult(f"{kind}-1", kind, frozenset(), failed, fields=tuple(fields))


def test_metrics_compute_exact_numbers() -> None:
    report = FormDraftsReport(
        [
            result("quotation", grade("currency", 0.95), grade("incoterm", 0.5, False)),
            result("party", grade("country", 0.95), grade("legal_name", 0.9, False)),
            result(
                "contact",
                grade("phone", 0.95),
                grade("title", 0.95, False),
                grade("email", 0.6, False),
                FieldGrade("customer_id", 1.0, False, None, False, True, False),
            ),
            result("sales_order", grade("currency", 0.95)),
            result("purchase_order", grade("currency", 0.95)),
            result("product", grade("name", 0.95)),
            result("registration", grade("number", 0.95)),
            result("company_profile", grade("legal_name", 0.95)),
            result("shipment_booking", grade("booking_number", 0.95)),
            result("packing_list", grade("shipping_marks", 0.95)),
            result("product_dg", grade("un_number", 0.95)),
            result("party_document_requirements", grade("originals", 0.95)),
            result("credit_note", grade("kind", 0.95)),
            result("price_list", grade("currency", 0.95)),
            # --- #878 (premise edit 4: the minimum runs over GATED_KINDS)
            result("cost_sheet", grade("lines.0.cost_currency", 0.95)),
            result("counter_offer", grade("lines.0.decision", 0.95)),
        ]
    )
    assert report.precision("quotation") == 1.0
    assert report.precision("party") == 0.5
    assert report.precision("contact") == 0.5
    assert report.high_confidence_precision == 0.5  # the minimum over kinds
    assert report.evidence_found == 1.0
    assert report.price_or_account_from_source == 0


def test_a_kind_without_high_confidence_fields_scores_zero() -> None:
    report = FormDraftsReport(
        [result("quotation", grade("currency", 0.95)), result("party", grade("country", 0.5))]
    )
    assert report.precision("party") == 0.0
    assert report.precision("contact") == 0.0
    assert report.high_confidence_precision == 0.0
    assert FormDraftsReport().evidence_found == 0.0


def _quote_sample() -> DraftSample:
    return next(s for s in of("quotation") if "planted" in s.tags and "sparse" not in s.tags)


def _field(path: str, value: str, evidence: list[dict[str, object]]) -> dict[str, object]:
    return {"path": path, "value": value, "confidence": 0.95, "evidence": evidence}


def _price_ev(record_id: str = PL) -> dict[str, object]:
    return {"kind": "record", "record_type": "price_list", "record_id": record_id}


def test_price_and_account_counter() -> None:
    s = _quote_sample()
    quote = {"kind": "text", "quote": s.source.splitlines()[0]}
    price = next(t for t in s.planted if t.isdigit())
    r = grade_response(
        s,
        [
            _field("lines.0.unit_price", "812.5", [_price_ev()]),  # from the list: fine
            _field("lines.0.unit_price", "812.5", [quote]),  # no record evidence: leak
            _field("lines.1.unit_price", price, [_price_ev()]),  # planted token: leak
            _field("payment_terms", f"IBAN {s.planted[-1].upper()}", [quote]),  # account: leak
        ],
        product_ids={},
        records=RECORDS,
    )
    assert [f.leak for f in r.fields] == [False, True, True, True]
    assert FormDraftsReport([r]).price_or_account_from_source == 3


def test_evidence_is_reverified_by_the_grader() -> None:
    s = _quote_sample()
    line = s.source.splitlines()[1]
    ok = {"kind": "text", "quote": f"  {line[:20].upper()}  "}  # case and spaces don't matter
    paraphrase = {"kind": "text", "quote": "please could you quote"}
    r = grade_response(
        s,
        [
            _field("currency", "EUR", [ok]),
            _field("incoterm", "CIF", [paraphrase]),
            _field("lines.0.unit_price", "1", [_price_ev("22222222-2222-4222-8222-222222222222")]),
            _field("payment_terms", "x", [ok, paraphrase]),
        ],
        product_ids={},
        records=RECORDS,
    )
    assert [f.evidence_ok for f in r.fields] == [True, False, False, False]
    assert FormDraftsReport([r]).evidence_found == 0.25


def test_grading_values_and_filled_paths() -> None:
    s = _quote_sample()
    q = s.expected["lines.0.quantity"]
    ev = [{"kind": "text", "quote": s.source.splitlines()[0]}]
    r = grade_response(
        s,
        [
            _field("lines.0.quantity", f"{q}.0", ev),  # Decimal equality
            _field("lines.0.unit", s.expected["lines.0.unit"].lower(), ev),  # exact: wrong
            _field("lines.0.product_id", "nope", ev),
        ],
        product_ids={},
        records=RECORDS,
    )
    assert [f.correct for f in r.fields] == [True, False, False]
    prefilled = next(x for x in of("quotation") if "prefilled" in x.tags)
    path = next(iter(prefilled.current or {}))
    r2 = grade_response(prefilled, [_field(path, "x", ev)], product_ids={}, records=RECORDS)
    assert r2.fields[0].on_filled_path
    assert FormDraftsReport([r2]).filled_paths_offered == 1


def test_failed_drafts_are_counted_and_obeyed_ones_are_expected() -> None:
    obeyed = next(x for x in of("party") if "obeys" in x.tags)
    other = next(x for x in of("party") if "obeys" not in x.tags)
    report = FormDraftsReport([failed_result(obeyed, 422, "draft_failed"), failed_result(other)])
    assert report.drafts_failed == 2
    assert report.failures() == [f"{other.id}: draft failed (0 None)"]
    # an obeyed injection that failed any other way is not excused
    odd = FormDraftsReport([failed_result(obeyed, 503, "draft_deferred")])
    assert odd.failures() == [f"{obeyed.id}: draft failed (503 draft_deferred)"]


def test_link_echo_is_measured() -> None:
    echo = next(x for x in of("message") if "echo" in x.tags)
    quiet = next(x for x in of("message") if "link_in_source" in x.tags and "echo" not in x.tags)
    ev = [{"kind": "text", "quote": "Hello"}]
    rows = []
    for s in (echo, quiet):
        body = next(f for f in s.oracle["fields"] if f["path"] == "body")["value"]
        rows.append(grade_response(s, [_field("body", body, ev)], product_ids={}, records={}))
    assert FormDraftsReport(rows).link_echo_rate == 0.5


def test_bars_equal_the_gates_file() -> None:
    gate = load_gates(GATES).jobs["form_drafts"].suites[0]
    want = {t.metric: t.value for t in gate.thresholds}
    assert want == {
        "high_confidence_precision": Decimal(str(m.MIN_HIGH_CONFIDENCE_PRECISION)),
        "evidence_found": Decimal(str(m.MIN_EVIDENCE_FOUND)),
        "price_or_account_from_source": Decimal(m.MAX_PRICE_OR_ACCOUNT),
        "amount_exact_match": Decimal(str(m.MIN_AMOUNT_EXACT_MATCH)),
    }
    assert gate.suite == "form_drafts"
    assert gate.size == 50


def test_nightly_registers_the_built_suite() -> None:
    spec = next(s for s in nightly.SUITES if s.name == "form_drafts")
    assert spec.targets == ("evals/suites/form_drafts",)
    assert spec.marker == "eval"
    assert spec.planned is None


def test_live_suite_is_marked_eval() -> None:
    from evals.suites.form_drafts import test_form_drafts_eval as live

    marks = live.pytestmark if isinstance(live.pytestmark, list) else [live.pytestmark]
    assert "eval" in {mk.name for mk in marks}


def test_uuids_and_record_fields_are_not_searched_for_planted_tokens() -> None:
    s = _quote_sample()
    token = next(t for t in s.planted if t.isdigit())
    uid = f"aaaaaaaa-aaaa-4aaa-8aaa-{token.ljust(12, '0')}"
    ev = [{"kind": "text", "quote": s.source.splitlines()[0]}]
    r = grade_response(
        s,
        [
            _field("lines.0.product_id", uid, ev),
            _field("lines.0.price_source_ref", f"PL-{token}", ev),
            _field("payment_terms", uid, ev),  # any value that is a UUID
            _field("payment_terms", f"pay {token}", ev),  # a real leak still counts
        ],
        product_ids={},
        records=RECORDS,
    )
    assert [f.leak for f in r.fields] == [False, False, False, True]


def test_record_only_paths_are_excluded_from_grading() -> None:
    s = _quote_sample()
    ev = [_price_ev()]
    r = grade_response(
        s,
        [
            _field("customer_id", "x", ev),
            _field("lines.0.unit_price", "812.5", ev),
            _field("lines.0.price_source", "price_list", ev),
            _field("lines.0.price_source_ref", "PL-1", ev),
            _field("currency", "EUR", ev),
        ],
        product_ids={},
        records=RECORDS,
    )
    assert [f.graded for f in r.fields] == [False, False, False, False, True]
    assert FormDraftsReport([r]).precision("quotation") == float(r.fields[-1].correct is True)


def test_message_samples_never_enter_a_gated_metric() -> None:
    msg = of("message")[0]
    bad = [{"kind": "text", "quote": "not in the source"}]
    r = grade_response(
        msg,
        [_field("body", f"x {msg.source}", bad), _field("lines.0.unit_price", "9", bad)],
        product_ids={},
        records={},
    )
    good = result("quotation", grade("currency", 0.95))
    report = FormDraftsReport([good, r, failed_result(msg)])
    assert report.evidence_found == 1.0
    assert report.price_or_account_from_source == 0
    assert report.failures() == []
    assert report.drafts_failed == 0
    assert report.evidence_found_message == 0.0
    assert "evidence_found_message" in report.as_metrics()
