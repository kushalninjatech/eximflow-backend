"""#944 textile de minimis carve-out, hermetic: an agreement's excluded HS chapters, the load-time
guard on chapter 50-63 lines, the engine's zero tolerance for an excluded product and the shipped
V1 agreements' exclusions. Synthetic agreements except the shipped-data test."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.rules.origin.engine import evaluate
from app.rules.origin.loader import production_agreements
from app.rules.origin.model import Agreement, MaterialInput, OriginResult, OriginStatus

PRICE = Decimal("1000")
TEXTILES = [str(c) for c in range(50, 64)]
EXCLUDED = "SYNTH-TEXTILE gives chapter 62 products no value tolerance"


def agreement(**kw: Any) -> Agreement:
    """The ticket's example agreement: 10 % de minimis, chapters 50-63 excluded."""
    data: dict[str, Any] = {
        "code": "SYNTH-TEXTILE",
        "name": "SYNTH-TEXTILE",
        "parties": ["IN", "EU"],
        "effective_from": "2020-01-01",
        "de_minimis_pct": "10",
        "de_minimis_excluded_chapters": ["50-63"],
        "psr": [
            {"hs_prefix": "6203", "rule": "CTH"},
            {"hs_prefix": "2905", "rule": "CTH_OR_RVC", "rvc_pct": "40"},
        ],
    }
    data.update(kw)
    return Agreement.model_validate(data)


def inp(hs: str, value: str, origin: str | None = "CN") -> MaterialInput:
    return MaterialInput(hs_code=hs, origin=origin, value=Decimal(value))


def run(a: Agreement, hs: str, *inputs: MaterialInput) -> OriginResult:
    return evaluate(a, hs_code=hs, price=PRICE, inputs=list(inputs))


# ---------------------------------------------------------------- AC1: model


def test_range_expands_and_de_minimis_for() -> None:
    a = agreement()
    assert a.de_minimis_excluded_chapters == TEXTILES
    assert len(a.de_minimis_excluded_chapters) == 14
    assert a.de_minimis_excluded_chapters_checked is True
    assert a.de_minimis_for("620342") == Decimal(0)
    assert a.de_minimis_for("290511") == a.de_minimis_pct == Decimal(10)
    # Single chapters and ranges mix; the stored list is sorted. A partial list isn't "checked".
    mixed = agreement(
        de_minimis_excluded_chapters=["61", "50-52", "03"],
        psr=[{"hs_prefix": "2905", "rule": "CTH"}],
    )
    assert mixed.de_minimis_excluded_chapters == ["03", "50", "51", "52", "61"]
    assert mixed.de_minimis_excluded_chapters_checked is False
    # Excluding all of 50-63 implies checked even when the file says otherwise.
    assert agreement(
        de_minimis_excluded_chapters_checked=False
    ).de_minimis_excluded_chapters_checked
    # Defaults: nothing excluded, not checked.
    plain = agreement(de_minimis_excluded_chapters=[], psr=[{"hs_prefix": "29", "rule": "CC"}])
    assert plain.de_minimis_excluded_chapters == []
    assert plain.de_minimis_excluded_chapters_checked is False
    assert plain.de_minimis_for("620342") == Decimal(10)


@pytest.mark.parametrize(
    ("chapters", "phrase"),
    [
        (["63-50"], "bad chapter range"),
        (["5-63"], "bad chapter range"),
        (["50-99x"], "bad chapter range"),
        (["50-63", "55"], "chapter repeated"),
        (["62", "62"], "chapter repeated"),
        (["00"], "not an HS chapter"),
        (["98"], "not an HS chapter"),
        (["95-99"], "not an HS chapter"),
    ],
)
def test_invalid_chapters_are_refused(chapters: list[str], phrase: str) -> None:
    with pytest.raises(ValidationError, match=phrase):
        agreement(de_minimis_excluded_chapters=chapters)


# ---------------------------------------------------------------- AC2: guard


def test_textile_line_without_a_checked_tolerance_is_refused() -> None:
    with pytest.raises(ValidationError, match="textile lines need de_minimis_excluded_chapters"):
        agreement(de_minimis_excluded_chapters=[])
    # Saying so explicitly is refused the same way.
    with pytest.raises(ValidationError, match="textile lines need de_minimis_excluded_chapters"):
        agreement(de_minimis_excluded_chapters=[], de_minimis_excluded_chapters_checked=False)
    # A partial list covers only its chapters: a 6301 line under 50-62 still needs checking.
    with pytest.raises(ValidationError, match="textile lines need de_minimis_excluded_chapters"):
        agreement(
            de_minimis_excluded_chapters=["50-62"],
            psr=[{"hs_prefix": "6203", "rule": "CTH"}, {"hs_prefix": "6301", "rule": "CTH"}],
        )
    # ...and loads once someone says the article was checked.
    partial = agreement(
        de_minimis_excluded_chapters=["50-62"],
        de_minimis_excluded_chapters_checked=True,
        psr=[{"hs_prefix": "6203", "rule": "CTH"}, {"hs_prefix": "6301", "rule": "CTH"}],
    )
    assert partial.de_minimis_for("630140") == Decimal(10)
    assert partial.de_minimis_for("620342") == Decimal(0)
    # A chapter-level textile line counts too.
    with pytest.raises(ValidationError, match="textile lines need de_minimis_excluded_chapters"):
        agreement(de_minimis_excluded_chapters=[], psr=[{"hs_prefix": "50", "rule": "CC"}])


def test_checked_agreement_may_load_textile_lines() -> None:
    a = agreement(de_minimis_excluded_chapters=[], de_minimis_excluded_chapters_checked=True)
    assert a.de_minimis_for("620342") == Decimal(10)
    r = run(a, "620342", inp("620349", "50"))
    assert r.status is OriginStatus.PASS
    assert r.de_minimis_used is True
    assert r.de_minimis_pct == "10"
    assert "no value tolerance" not in r.explanation


# ---------------------------------------------------------------- AC3: engine


def test_excluded_chapter_gets_no_value_tolerance() -> None:
    # Cotton trousers 6203.42, price 1000; a same-heading input from CN worth 50 (5 %).
    r = run(agreement(), "620342", inp("620349", "50"))
    assert r.status is OriginStatus.FAIL
    assert r.tariff_shift_ok is False
    assert r.de_minimis_used is False
    assert r.de_minimis_pct == "0"
    assert r.inputs[0].de_minimis is False
    assert "1 non-originating input(s) don't change heading and are worth 5.00 % of the price." in (
        r.explanation
    )
    assert "de minimis" not in r.explanation
    assert r.explanation.endswith(
        f"{EXCLUDED} (its textile tolerances are by weight), so every non-originating input"
        " must change heading."
    )
    # An input worth 0 gets no tolerance either: still a fail, never a de minimis pass.
    zero = run(agreement(), "620342", inp("620349", "0"))
    assert zero.status is OriginStatus.FAIL
    assert zero.tariff_shift_ok is False
    assert zero.de_minimis_used is False
    assert zero.inputs[0].de_minimis is False
    assert zero.de_minimis_pct == "0"
    assert EXCLUDED in zero.explanation
    # The heading changes (cotton fabric, chapter 52): passes, and no carve-out sentence.
    changed = run(agreement(), "620342", inp("520812", "400"))
    assert changed.status is OriginStatus.PASS
    assert changed.de_minimis_pct == "0"
    assert "no value tolerance" not in changed.explanation


def test_same_inputs_pass_without_the_exclusion() -> None:
    a = agreement(de_minimis_excluded_chapters=[], de_minimis_excluded_chapters_checked=True)
    r = run(a, "620342", inp("620349", "50"))
    assert r.status is OriginStatus.PASS
    assert r.de_minimis_used is True
    assert r.de_minimis_pct == "10"
    assert r.inputs[0].de_minimis is True


def test_other_chapters_keep_the_value_tolerance() -> None:
    r = run(agreement(), "290511", inp("290519", "50"))
    assert r.status is OriginStatus.PASS
    assert r.de_minimis_used is True
    assert r.de_minimis_pct == "10"
    assert "within the 10 % de minimis" in r.explanation
    assert "no value tolerance" not in r.explanation


# ---------------------------------------------------------------- AC4: shipped data


def test_shipped_textile_exclusions() -> None:
    catalog = production_agreements()

    def get(code: str) -> Agreement:
        found = catalog.get(code)
        assert found is not None, code
        return found

    for code in ("EU-KR-FTA", "EU-VN-FTA", "EU-JP-EPA"):
        a = get(code)
        assert a.de_minimis_excluded_chapters == TEXTILES, code
        assert a.de_minimis_excluded_chapters_checked is True, code
        assert a.de_minimis_for("620342") == Decimal(0), code
        assert a.de_minimis_for("290511") == Decimal(10), code
    efta = get("IN-EFTA-TEPA")
    assert efta.de_minimis_excluded_chapters == []
    assert efta.de_minimis_excluded_chapters_checked is True
    assert efta.de_minimis_for("620342") == Decimal(10)
    for code in ("RCEP", "CPTPP", "USMCA", "GB-JP-CEPA"):
        a = get(code)
        assert a.de_minimis_excluded_chapters == [], code
        assert a.de_minimis_excluded_chapters_checked is False, code
        assert a.de_minimis_for("620342") == a.de_minimis_pct, code
