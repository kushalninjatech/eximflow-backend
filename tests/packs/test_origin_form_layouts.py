"""Certificate-of-origin form layouts in the core (#645, ADR 0713): boxes, criteria and their
validation. Synthetic forms only; no country's form is written here."""

from __future__ import annotations

from typing import Any

import pytest

from app.packs.origin import ORIGIN_BOX_KEYS, FormBox, OriginFormSpec, OriginKind

SOURCE = "https://example.org/synthetic-form.pdf (read 2026-12-10)"


def spec(**overrides: Any) -> OriginFormSpec:
    data: dict[str, Any] = {
        "code": "SYN-PREF",
        "name": "Synthetic preferential certificate",
        "kind": OriginKind.PREFERENTIAL,
        "agreement_code": "SYN-FTA",
        "issuing_body_kind": "a synthetic issuing body",
        "verified": False,
        "boxes": (
            FormBox(no="1", label="Exporter", key="exporter"),
            FormBox(no="8", label="Origin criterion", key="origin_criterion"),
            FormBox(no="11a", label="Filled by the issuer"),
        ),
        "criteria": ("WO", "PSR"),
        "criterion_for_rule": (("WO", "WO"), ("CTH", "PSR")),
        "declaration": "The undersigned declares that the goods were produced in {COUNTRY}.",
        "sources": (SOURCE,),
    }
    data.update(overrides)
    return OriginFormSpec(**data)


def test_a_full_layout_builds() -> None:
    s = spec()
    assert [b.no for b in s.boxes] == ["1", "8", "11a"]
    assert s.boxes[2].key is None
    assert s.criteria == ("WO", "PSR")
    assert dict(s.criterion_for_rule) == {"WO": "WO", "CTH": "PSR"}
    assert s.self_certified is False
    assert {"exporter", "origin_criterion", "certification", "cumulation"} <= ORIGIN_BOX_KEYS


@pytest.mark.parametrize(
    "overrides",
    [
        # Duplicate box numbers.
        {"boxes": (FormBox(no="1", label="A"), FormBox(no="1", label="B"))},
        # A criterion mapping pointing outside the criteria.
        {"criterion_for_rule": (("RVC", "RVC 40%"),)},
        # The same rule mapped twice.
        {"criterion_for_rule": (("WO", "WO"), ("WO", "PSR"))},
        # A criterion longer than 10 characters, or blank, or repeated.
        {"criteria": ("CTSH + RVC 35%",), "criterion_for_rule": ()},
        {"criteria": (" ",), "criterion_for_rule": ()},
        {"criteria": ("WO", "WO"), "criterion_for_rule": ()},
        # Boxes or criteria without a source.
        {"sources": ()},
        {"sources": (), "boxes": ()},
        {"sources": (), "criteria": (), "criterion_for_rule": ()},
        # A blank declaration.
        {"declaration": "  "},
    ],
)
def test_layout_validation(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="origin form SYN-PREF"):
        spec(**overrides)
    # A box key outside ORIGIN_BOX_KEYS is refused when the box is built.
    with pytest.raises(ValueError, match="ORIGIN_BOX_KEYS"):
        spec(boxes=(FormBox(no="1", label="Exporter's bank", key="exporters_bank"),))


@pytest.mark.parametrize(
    "box",
    [
        {"no": "1", "label": "Exporter", "key": "exporters_bank"},
        {"no": "1234567", "label": "Too long a number"},
        {"no": "", "label": "No number"},
        {"no": "1", "label": " "},
        {"no": "1", "label": "x" * 301},
    ],
)
def test_box_validation(box: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="box"):
        FormBox(**box)


def test_a_box_key_outside_the_list_is_refused_in_a_spec() -> None:
    # A box built around the check (object.__setattr__ on a frozen box) still fails the spec.
    bad = FormBox(no="1", label="Exporter", key="exporter")
    object.__setattr__(bad, "key", "exporters_bank")
    with pytest.raises(ValueError, match="box key"):
        spec(boxes=(bad,))


def test_old_style_specs_still_work() -> None:
    old = OriginFormSpec(
        code="chamber_coo",
        name="Certificate of origin (chamber of commerce)",
        kind=OriginKind.NON_PREFERENTIAL,
        agreement_code=None,
        issuing_body_kind="chamber of commerce",
        verified=False,
    )
    assert old.boxes == ()
    assert old.criteria == ()
    assert old.criterion_for_rule == ()
    assert old.declaration is None
    assert old.self_certified is False
    assert old.sources == ()
    assert old.verify is None
    # The identity rules are unchanged.
    with pytest.raises(ValueError, match="names its trade agreement"):
        OriginFormSpec(
            code="SYN",
            name="Synthetic",
            kind=OriginKind.PREFERENTIAL,
            agreement_code=None,
            issuing_body_kind="x",
            verified=False,
        )
    # A self-certified form with a declaration only needs no source.
    self_issued = OriginFormSpec(
        code="SYN-SELF",
        name="Synthetic statement",
        kind=OriginKind.PREFERENTIAL,
        agreement_code="SYN-FTA",
        issuing_body_kind="the exporter",
        verified=False,
        declaration="The exporter declares ...",
        self_certified=True,
    )
    assert self_issued.self_certified
