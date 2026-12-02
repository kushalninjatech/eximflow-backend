"""Deterministic matching (ADR 0234 §4). Every name is an invented look-alike, never a real listing.

Each case is (party name, listed name, expected match type or None)."""

from __future__ import annotations

import pytest

from app.core.screening_constants import AliasStrength, MatchType
from app.services.screening.matcher import (
    EXACT,
    POSSIBLE_AT,
    classify,
    compare,
    jaro_winkler,
    merge_compounds,
    score,
    token_similarity,
)
from app.services.screening.names import normalise

E, S, P = MatchType.EXACT, MatchType.STRONG, MatchType.POSSIBLE


def _type(party: str, listed: str) -> MatchType | None:
    return classify(score(normalise(party), normalise(listed)))


@pytest.mark.parametrize(
    ("party", "listed", "expected"),
    [
        ("Зорван Петротрейд", "Zorvan Petrotreyd", E),
        ("Мохаммед Зарви", "Mohammed Zarvi", S),
        ("Κεστρέλ Ναυτιλιακή", "Kestrel Naytiliaki", E),
        ("محمد الزاروي", "محمد الزاروي", E),  # an original-script alias on the list
        ("Muhammad Zarvi", "Mohammed Al-Zarvi", S),
        ("Yousef Qarani", "Yusuf Karani", S),
        ("Đorđe Žarković", "Dorde Zarkovic", E),
    ],
)
def test_transliteration(party: str, listed: str, expected: MatchType) -> None:
    assert _type(party, listed) is expected


@pytest.mark.parametrize(
    ("party", "listed", "expected"),
    [
        ("Volnaya Kestrel Shipping", "Kestrel Volnaya Shipping", E),
        ("Ivanor Petrask Sergeyev", "Sergeyev Ivanor Petrask", E),
        ("Bank of Nordland", "Nordland Bank", E),
        ("Grupo Velantra S.A. de C.V.", "Velantra Grupo", E),
    ],
)
def test_word_order(party: str, listed: str, expected: MatchType) -> None:
    assert _type(party, listed) is expected


@pytest.mark.parametrize(
    ("party", "listed", "expected"),
    [
        ("Zorvanthe-Petrotrade", "Zorvanthe Petrotrade", E),
        ("ZORVANTHE PETRO TRADE", "Zorvanthe Petrotrade", E),
        ("A.B.C. Kolvex", "ABC Kolvex", E),
        ("O'Varnish Kolvex", "Ovarnish Kolvex", E),
        ("Kestrel & Volnaya", "Kestrel and Volnaya", E),
        ("Kolvex (Orvanto)", "Kolvex Orvanto", E),
    ],
)
def test_punctuation(party: str, listed: str, expected: MatchType) -> None:
    assert _type(party, listed) is expected


@pytest.mark.parametrize(
    ("party", "listed", "expected"),
    [
        ("Zorvanthe Petrotrade LLC", "Zorvanthe Petrotrade Limited", E),
        ("Kolvex Orvanto GmbH", "Kolvex Orvanto AG", E),
        ("Kestrel Volnaya Pvt. Ltd.", "Kestrel Volnaya Private Limited", E),
        ("OOO Zarvinsk Kolvex", "Zarvinsk Kolvex JSC", E),
        ("Velantra Sp. z o.o.", "Velantra S.A.", E),
        ("Orvanto Marine FZE", "Orvanto Marine FZCO", E),
        ("Public Joint Stock Company Kolvex Orvanto", "PJSC Kolvex Orvanto", E),
    ],
)
def test_company_suffixes(party: str, listed: str, expected: MatchType) -> None:
    assert _type(party, listed) is expected


@pytest.mark.parametrize(
    ("party", "listed", "expected"),
    [
        ("Novatek Zarvinsk", "Novartek Zarvinsk", S),  # a typo
        ("Smyth Orvanto", "Smith Orvanto", S),
        ("Acme Petrochemical", "Acme Petrochemical Industries Kish", P),  # contained
        ("Zorvan Kestrel Shipping Agency Pvt Ltd", "Zorvan Kestrel", P),  # list name inside
        ("Zorvan", "Zorvan Trading", P),
        ("Bank of Nordland", "Nordland Shipping Bank", P),
    ],
)
def test_near_matches(party: str, listed: str, expected: MatchType) -> None:
    assert _type(party, listed) is expected


@pytest.mark.parametrize(
    ("party", "listed"),
    [
        # Shared generic words only.
        ("Global Trading LLC", "Kestrel Global Trading Co"),
        ("International Shipping Services", "Volnaya International Shipping"),
        # Same surname, different given name.
        ("Anna Petrask", "Elena Petrask"),
        # Same first word, different business.
        ("Kestrel Marine", "Kestrel Mining"),
        ("Zorvan Petroleum", "Zorvan"),
        # Short names pair only when equal.
        ("ABC Kolvex Trading", "ABD Kolvex Trading Orvanto Velantra"),
        # Different names with the same consonant skeleton but unlike spelling.
        ("Asif Trading", "Yusuf Trading"),
        # Unrelated.
        ("Meridian Synthetic Exports", "Zorvanthe Petrotrade"),
        ("Synthetic Exports 1a2b", "Kolvex Orvanto"),
    ],
)
def test_false_positive_guards(party: str, listed: str) -> None:
    assert _type(party, listed) is None


def test_exact_needs_the_same_name() -> None:
    near = score(normalise("Novatek Zarvinsk"), normalise("Novartek Zarvinsk"))
    assert near < EXACT
    assert score(normalise("Kolvex"), normalise("KOLVEX LTD")) == EXACT


def test_empty_names_never_match() -> None:
    assert score(normalise(""), normalise("Kolvex")) == 0.0
    assert score(normalise("Kolvex"), normalise("  ")) == 0.0


def test_score_is_symmetric_for_dice() -> None:
    a, b = normalise("Kestrel Volnaya Trading"), normalise("Volnaya Kestrel")
    assert score(a, b) == score(b, a)


@pytest.mark.parametrize(
    ("strength", "party", "listed", "expected"),
    [
        (AliasStrength.WEAK, "Kolvex", "KOLVEX", E),
        (AliasStrength.WEAK, "Novatek Zarvinsk", "Novartek Zarvinsk", None),
        (AliasStrength.STRONG, "Novatek Zarvinsk", "Novartek Zarvinsk", S),
    ],
)
def test_weak_aliases_need_the_same_name(
    strength: AliasStrength, party: str, listed: str, expected: MatchType | None
) -> None:
    result = compare(normalise(party), normalise(listed), strength=strength)
    assert result.match_type is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1.0, E), (0.95, S), (0.92, S), (0.9, P), (POSSIBLE_AT, P), (0.84, None), (0.0, None)],
)
def test_classify(value: float, expected: MatchType | None) -> None:
    assert classify(value) is expected


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("martha", "marhta", 0.961),  # Winkler's textbook examples
        ("dwayne", "duane", 0.84),
        ("dixon", "dicksonx", 0.813),
        ("abc", "abc", 1.0),
        ("abc", "", 0.0),
        ("abc", "xyz", 0.0),
    ],
)
def test_jaro_winkler(a: str, b: str, expected: float) -> None:
    assert jaro_winkler(a, b) == pytest.approx(expected, abs=0.001)


@pytest.mark.parametrize(
    ("a", "b", "positive"),
    [
        ("kolvex", "kolvex", True),
        ("abc", "abd", False),
        ("2023", "2024", False),
        ("mohammed", "muhammad", True),
        ("asif", "yusuf", False),
    ],
)
def test_token_similarity(a: str, b: str, positive: bool) -> None:
    assert (token_similarity(a, b) > 0) is positive


@pytest.mark.parametrize(
    ("tokens", "other", "expected"),
    [
        (("petro", "trade", "kolvex"), ("petrotrade",), ("petrotrade", "kolvex")),
        (("petrotrade",), ("petro", "trade"), ("petrotrade",)),
        (("kolvex", "orvanto"), ("orvanto",), ("kolvex", "orvanto")),
    ],
)
def test_merge_compounds(
    tokens: tuple[str, ...], other: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    assert merge_compounds(tokens, other) == expected


def test_a_compound_written_apart_still_pairs_inside_a_longer_name() -> None:
    assert _type("Zorvanthe Petro-Trade Ltd", "Zorvanthe Petrotrade Kolvex Holdings") is P
