"""India's certificates of origin by destination (#645, ADR 0713).

Never asserts the exact set of the India pack's forms: later tickets add more (#685). Each
destination asserts the forms this ticket loads are present, in the pack's order.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from scripts.verify_report import load_register

from app.core import clock
from app.packs.in_ import origin_forms as in_forms
from app.packs.origin import OriginFormSpec, OriginKind, origin_forms
from app.rules.origin.model import OriginRule

READ_DATE = re.compile(r"read \d{4}-\d{2}-\d{2}")
OURS = ("IN-AE-CEPA", "IN-AU-ECTA", "IN-GB-CETA", "IN-EFTA-TEPA", "FORM-AI", "SAFTA", "APTA")
OURS += ("IN-JP-CEPA", "IN-KR-CEPA", "FORM-A")


def codes(destination: str) -> list[str]:
    return [f.code for f in origin_forms("IN", destination)]


def in_order(listed: list[str], expected: list[str]) -> bool:
    """`expected` appear in `listed`, in that relative order (others may sit between)."""
    positions = [listed.index(c) for c in expected if c in listed]
    return len(positions) == len(expected) and positions == sorted(positions)


@pytest.mark.parametrize(
    ("destination", "expected"),
    [
        ("AE", ["IN-NONPREF", "IN-AE-CEPA"]),
        ("AU", ["IN-NONPREF", "IN-AU-ECTA"]),
        ("CH", ["IN-NONPREF", "IN-EFTA-TEPA"]),
        ("ID", ["IN-NONPREF", "FORM-AI"]),
        # The docstring's order: SAFTA (regional) before APTA.
        ("BD", ["IN-NONPREF", "SAFTA", "APTA"]),
        # The bilateral CEPA before APTA.
        ("KR", ["IN-NONPREF", "IN-KR-CEPA", "APTA"]),
        # The bilateral CEPA before the importing country's GSP.
        ("JP", ["IN-NONPREF", "IN-JP-CEPA", "FORM-A"]),
        ("US", ["IN-NONPREF"]),
    ],
)
def test_forms_per_destination(destination: str, expected: list[str]) -> None:
    with clock.frozen_at(datetime(2026, 12, 10, 6, tzinfo=UTC)):
        listed = codes(destination)
    assert listed[0] == "IN-NONPREF"
    assert in_order(listed, expected), listed
    if destination == "US":
        # No agreement with the US, and India's US GSP ended in 2019: nothing preferential.
        assert all(f.kind is OriginKind.NON_PREFERENTIAL for f in origin_forms("IN", destination))


def test_destinations_are_case_insensitive_and_unknown_is_empty() -> None:
    assert codes("ae") == codes("AE")
    assert origin_forms("IN", None) == ()
    # "EU" isn't a country: callers pass a member state; nothing preferential is offered for it.
    assert codes("EU") == ["IN-NONPREF"]
    assert "IN-NONPREF" in codes("DE")
    assert not {"FORM-A", "IN-GB-CETA"} & set(codes("DE"))  # EU GSP is REX (#685)


def test_every_form_is_sourced_and_unverified() -> None:
    forms = in_forms.ORIGIN_FORMS
    assert set(OURS) | {"IN-NONPREF"} <= set(forms)
    register = {item.id for item in load_register().items}
    source_text = in_forms.__file__
    with open(source_text, encoding="utf-8") as f:
        module = f.read()
    for code, form in forms.items():
        assert form.verified is False, code
        assert form.sources, code
        for s in form.sources:
            assert s.startswith("https://"), s
            assert READ_DATE.search(s), s
        if form.kind is OriginKind.PREFERENTIAL:
            assert form.boxes, code
            assert form.criteria, code
            assert form.declaration, code
            assert form.verify, code
            keys = {b.key for b in form.boxes}
            assert {"exporter", "origin_criterion", "exporter_declaration"} <= keys, code
        entry = f"IN-COO-{form.agreement_code or 'NONPREF'}"
        assert entry in register, entry
        assert f"TODO(verify): {entry} " in module, entry


def test_criterion_mappings_use_origin_engine_rules() -> None:
    rules = {r.value for r in OriginRule}
    for form in in_forms.ORIGIN_FORMS.values():
        for rule, criterion in form.criterion_for_rule:
            assert rule in rules, (form.code, rule)
            assert criterion in form.criteria
    # Wholly obtained maps on every preferential form loaded here.
    for code in OURS:
        assert dict(in_forms.ORIGIN_FORMS[code].criterion_for_rule).get("WO"), code


def test_agreements_not_in_force_are_not_offered() -> None:
    # India-UK CETA entered into force on 15 July 2026 (PIB, 15 July 2026).
    with clock.frozen_at(datetime(2026, 7, 14, 12, tzinfo=UTC)):
        before = codes("GB")
    with clock.frozen_at(datetime(2026, 7, 15, 12, tzinfo=UTC)):
        after = codes("GB")
    assert "IN-GB-CETA" not in before
    assert "IN-GB-CETA" in after
    # Form A for the UK ends when India leaves the DCTS (15 July 2028).
    with clock.frozen_at(datetime(2028, 7, 14, 12, tzinfo=UTC)):
        assert "FORM-A" in codes("GB")
    with clock.frozen_at(datetime(2028, 7, 15, 12, tzinfo=UTC)):
        assert "FORM-A" not in codes("GB")
    # TEPA from 1 October 2025.
    with clock.frozen_at(datetime(2025, 9, 30, 12, tzinfo=UTC)):
        assert "IN-EFTA-TEPA" not in codes("NO")
    with clock.frozen_at(datetime(2025, 10, 1, 12, tzinfo=UTC)):
        assert "IN-EFTA-TEPA" in codes("NO")


def test_the_provider_returns_specs() -> None:
    forms = in_forms.india_origin_forms("VN")
    assert all(isinstance(f, OriginFormSpec) for f in forms)
    assert "FORM-AI" in [f.code for f in forms]


@pytest.mark.parametrize(
    ("at_utc", "destination", "code", "offered"),
    [
        # India-UK CETA from 15 July 2026 (IST). 18:29 UTC on the 14th is 23:59 IST: not yet.
        (datetime(2026, 7, 14, 18, 29, tzinfo=UTC), "GB", "IN-GB-CETA", False),
        # 18:30 UTC on the 14th is 00:00 IST on the 15th, and 23:00 UTC is 04:30 IST: offered,
        # though the UTC date is still the 14th.
        (datetime(2026, 7, 14, 18, 30, tzinfo=UTC), "GB", "IN-GB-CETA", True),
        (datetime(2026, 7, 14, 23, 0, tzinfo=UTC), "GB", "IN-GB-CETA", True),
        # Form A for the UK until 14 July 2028 (IST) inclusive: 18:29 UTC is 23:59 IST, offered;
        # 18:30 and 19:00 UTC are 00:00 and 00:30 IST on the 15th, not offered (UTC date: 14th).
        (datetime(2028, 7, 14, 18, 29, tzinfo=UTC), "GB", "FORM-A", True),
        (datetime(2028, 7, 14, 18, 30, tzinfo=UTC), "GB", "FORM-A", False),
        (datetime(2028, 7, 14, 19, 0, tzinfo=UTC), "GB", "FORM-A", False),
    ],
)
def test_in_force_is_judged_on_the_date_in_india(
    at_utc: datetime, destination: str, code: str, offered: bool
) -> None:
    with clock.frozen_at(at_utc):
        assert (code in codes(destination)) is offered


def test_china_is_offered_apta_from_its_accession() -> None:
    with clock.frozen_at(datetime(2001, 12, 31, 12, tzinfo=UTC)):
        assert "APTA" not in codes("CN")
        assert "APTA" in codes("KR")
    with clock.frozen_at(datetime(2002, 1, 1, 12, tzinfo=UTC)):
        assert "APTA" in codes("CN")
