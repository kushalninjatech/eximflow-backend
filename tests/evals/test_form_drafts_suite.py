"""Hermetic tests of the "Draft with AI" eval suite (#605): generator, grader and nightly entry."""

from __future__ import annotations

from collections import Counter

from app.ai.drafts.checks import parse_value, quote_found
from app.ai.drafts.kinds import DraftKind, spec_for
from app.ai.readers.form_draft import output_type_for
from app.packs.tax_id_check import assess_tax_id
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
                assert " ".join(got.split()).casefold() == " ".join(want.split()).casefold(), (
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
