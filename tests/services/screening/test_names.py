"""Name normalisation for screening (ADR 0234 §3). Every name here is invented."""

from __future__ import annotations

import pytest

from app.services.screening.names import GENERIC_WEIGHT, fold, normalise, skeleton, weight


@pytest.mark.parametrize(
    ("raw", "tokens"),
    [
        # Case, spacing and punctuation.
        ("ZORVANTHE   Petrotrade", ("zorvanthe", "petrotrade")),
        ("Zorvanthe-Petrotrade, (Kolvex)", ("zorvanthe", "petrotrade", "kolvex")),
        ("Kestrel/Volnaya; Holdings.", ("kestrel", "volnaya", "holdings")),
        # Apostrophes join, initials join, ampersands read as "and" (a particle).
        ("O'Varnish Kolvex", ("ovarnish", "kolvex")),
        ("A.B.C. Kolvex", ("abc", "kolvex")),
        ("Kestrel & Volnaya", ("kestrel", "volnaya")),
        # Legal forms anywhere, single or multi-token, dotted or not.
        ("Zorvanthe Petrotrade LLC", ("zorvanthe", "petrotrade")),
        ("Zorvanthe Petrotrade L.L.C.", ("zorvanthe", "petrotrade")),
        ("Kolvex Industrie GmbH & Co. KG", ("kolvex", "industrie")),
        ("Velantra S.A. de C.V.", ("velantra",)),
        ("Volnaya Sp. z o.o.", ("volnaya",)),
        ("Kestrel Volnaya Pvt. Ltd.", ("kestrel", "volnaya")),
        ("Public Joint Stock Company Kolvex Orvanto", ("kolvex", "orvanto")),
        ("OOO Zarvinsk", ("zarvinsk",)),
        ("Orvanto Marine FZE", ("orvanto", "marine")),
        ("Kolvex Sdn. Bhd.", ("kolvex",)),
        # Particles go; something always stays.
        ("The Bank of Nordland", ("bank", "nordland")),
        ("Al-Zarvi Establishment for Trading", ("zarvi", "establishment", "trading")),
        ("The Company", ("the", "company")),
        ("LLC", ("llc",)),
        # Numbers stay tokens.
        ("Kolvex Plant 23", ("kolvex", "plant", "23")),
    ],
)
def test_tokens(raw: str, tokens: tuple[str, ...]) -> None:
    assert normalise(raw).tokens == tokens


@pytest.mark.parametrize(
    ("raw", "ascii_form"),
    [
        ("Зорван Петротрейд", "zorvan petrotreyd"),  # Cyrillic
        ("ЗОРВАН", "zorvan"),
        ("Κεστρέλ Ναυτιλιακή", "kestrel naytiliaki"),  # Greek
        ("محمد الزاروي", "mhmd lzrwy"),  # Arabic: consonants
        ("Ürün Dış Ticaret", "urun dis ticaret"),  # Turkish
        ("Đorđe Žarković", "dorde zarkovic"),  # Serbian/Croatian Latin
        ("Müller Straße", "muller strasse"),
        ("ＫＯＬＶＥＸ", "kolvex"),  # full-width forms (NFKC)
    ],
)
def test_fold_transliterates_to_ascii(raw: str, ascii_form: str) -> None:
    assert fold(raw) == ascii_form


def test_derived_forms() -> None:
    name = normalise("Petro Trade Zorvan International LLC")
    assert name.text == "petro trade zorvan international"
    assert name.joined == "petrotradezorvaninternational"
    assert name.sorted_text == "international petro trade zorvan"
    assert name.distinctive == ("petro", "zorvan")
    assert not name.is_empty


def test_keys_are_distinctive_tokens_and_skeletons() -> None:
    keys = normalise("Mohammed Zarvi Trading").keys
    assert "mohammed" in keys
    assert "~mhmd" in keys
    assert "zarvi" in keys
    assert "trading" not in keys  # generic words never select candidates on their own


def test_a_name_of_generic_words_uses_them_as_keys() -> None:
    assert normalise("Global Trading Services").keys[:1] == ("global",)


def test_empty_name() -> None:
    name = normalise("  -- ,, ")
    assert name.is_empty
    assert name.keys == ()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("mohammed", "muhammad"),
        ("yusuf", "yousef"),
        ("omar", "umar"),
        ("khalid", "halid"),
        ("philippe", "filippe"),
        ("zarvinsk", "sarvinsk"),
    ],
)
def test_skeleton_merges_transliteration_variants(a: str, b: str) -> None:
    assert skeleton(a) is not None
    assert skeleton(a) == skeleton(b)


@pytest.mark.parametrize("token", ["abc", "ivo", "a1b2", "12345"])
def test_skeleton_skips_short_or_non_alpha_tokens(token: str) -> None:
    assert skeleton(token) is None


def test_weights() -> None:
    assert weight("trading") == GENERIC_WEIGHT
    assert weight("zorvan") == 1.0
