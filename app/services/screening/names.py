"""Name normalisation for screening (ADR 0234 §3). Pure and deterministic: no I/O, no model.

A name becomes tokens through the same steps on both sides (the party's name and every listed
name), so two spellings of one name meet in the middle:

1. Unicode NFKC, then transliteration to ASCII (`anyascii`: Cyrillic, Greek, Arabic, Han, ...),
   then case folding.
2. `&` reads as "and"; apostrophes join (O'Neil → oneil); every other punctuation mark separates.
3. Runs of single letters join (A.B.C. → abc, S.A. → sa).
4. Legal forms are removed (Ltd, GmbH, LLC, S.A. de C.V., Sp. z o.o., OOO, Pvt Ltd, FZE...), and
   particles (the, of, and, al, de, van...), as long as something is left.
5. Generic business words (trading, international, group, bank...) stay, but weigh little in the
   score and never select candidates on their own.

`keys` are what the list index is searched with: each distinctive token and its consonant
skeleton (`~mhmd` for Mohammed and Muhammad).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from anyascii import anyascii

GENERIC_WEIGHT: Final = 0.25

# Legal forms as token sequences, after punctuation and initials are handled (so "S.A." is "sa",
# "Sp. z o.o." is "sp zoo"). Longest first: a phrase wins over its parts.
LEGAL_FORMS: Final[tuple[tuple[str, ...], ...]] = tuple(
    sorted(
        (
            tuple(p.split())
            for p in (
                "public joint stock company",
                "closed joint stock company",
                "open joint stock company",
                "joint stock company",
                "limited liability company",
                "limited liability partnership",
                "public limited company",
                "private limited company",
                "private limited",
                "limited partnership",
                "sa de cv",
                "sapi de cv",
                "sab de cv",
                "s de rl",
                "sp zoo",
                "free zone establishment",
                "free zone company",
                "sdn bhd",
                "pte ltd",
                "pty ltd",
                "pvt ltd",
                "co ltd",
                "gmbh co kg",
                "ltd",
                "limited",
                "llc",
                "llp",
                "lp",
                "inc",
                "incorporated",
                "corp",
                "corporation",
                "co",
                "company",
                "plc",
                "gmbh",
                "mbh",
                "ag",
                "kg",
                "kgaa",
                "ohg",
                "ug",
                "se",
                "sa",
                "sas",
                "sarl",
                "srl",
                "spa",
                "sl",
                "slu",
                "bv",
                "nv",
                "oy",
                "oyj",
                "ab",
                "asa",
                "aps",
                "kk",
                "jsc",
                "ojsc",
                "cjsc",
                "pjsc",
                "ooo",
                "zao",
                "oao",
                "pao",
                "tov",
                "fze",
                "fzco",
                "fzc",
                "fzllc",
                "wll",
                "pte",
                "pty",
                "pvt",
                "bhd",
                "tbk",
                "cv",
                "kft",
                "zrt",
                "sro",
                "doo",
                "ltda",
                "eirl",
                "est",
            )
        ),
        key=len,
        reverse=True,
    )
)

PARTICLES: Final = frozenset(
    {
        "the",
        "of",
        "and",
        "for",
        "de",
        "del",
        "della",
        "des",
        "du",
        "la",
        "le",
        "les",
        "da",
        "das",
        "do",
        "dos",
        "di",
        "van",
        "von",
        "der",
        "den",
        "al",
        "el",
        "ul",
    }
)

GENERIC: Final = frozenset(
    {
        "trading",
        "trade",
        "traders",
        "international",
        "intl",
        "global",
        "group",
        "holding",
        "holdings",
        "industries",
        "industry",
        "industrial",
        "enterprise",
        "enterprises",
        "import",
        "imports",
        "export",
        "exports",
        "impex",
        "general",
        "services",
        "service",
        "solutions",
        "logistics",
        "shipping",
        "agency",
        "investment",
        "investments",
        "development",
        "technology",
        "technologies",
        "tech",
        "engineering",
        "manufacturing",
        "products",
        "commercial",
        "partners",
        "associates",
        "ventures",
        "resources",
        "systems",
        "network",
        "worldwide",
        "overseas",
        "national",
        "bank",
        "foundation",
        "organization",
        "organisation",
        "institute",
        "centre",
        "center",
        "office",
        "mining",
        "energy",
        "marine",
        "maritime",
    }
)

_APOSTROPHES = re.compile(r"['`´ʼ’‘]")
_SEPARATORS = re.compile(r"[^0-9a-z]+")
_VOWELS = frozenset("aeiouy")
_DIGRAPHS: Final = (("ph", "f"), ("ck", "k"), ("kh", "h"), ("gh", "g"), ("dh", "d"), ("th", "t"))
_LETTERS: Final = str.maketrans({"q": "k", "c": "k", "z": "s", "w": "v", "x": "k"})


@dataclass(frozen=True)
class NormalisedName:
    """A name ready for matching."""

    original: str
    # Tokens in their order, legal forms and particles removed.
    tokens: tuple[str, ...]

    @property
    def text(self) -> str:
        return " ".join(self.tokens)

    @property
    def joined(self) -> str:
        """Tokens without spaces: "Petro Trade" and "Petrotrade" meet here."""
        return "".join(self.tokens)

    @property
    def sorted_text(self) -> str:
        """Word order removed: "Ivanov Petr" and "Petr Ivanov" meet here."""
        return " ".join(sorted(self.tokens))

    @property
    def distinctive(self) -> tuple[str, ...]:
        return tuple(t for t in self.tokens if t not in GENERIC)

    @property
    def keys(self) -> tuple[str, ...]:
        """What selects candidates from the list index: distinctive tokens and their skeletons;
        a name made only of generic words uses those."""
        base = self.distinctive or self.tokens
        out: dict[str, None] = {}
        for token in base:
            out[token] = None
            sk = skeleton(token)
            if sk is not None:
                out[f"~{sk}"] = None
        return tuple(out)

    @property
    def is_empty(self) -> bool:
        return not self.tokens


def weight(token: str) -> float:
    return GENERIC_WEIGHT if token in GENERIC else 1.0


def fold(raw: str) -> str:
    """NFKC, transliterated to ASCII, case-folded."""
    text = unicodedata.normalize("NFKC", raw)
    return anyascii(text).casefold()


def _tokens(folded: str) -> list[str]:
    text = folded.replace("&", " and ").replace("+", " and ")
    text = _APOSTROPHES.sub("", text)
    raw = [t for t in _SEPARATORS.split(text) if t]
    # Runs of single letters are initials or a dotted legal form: A.B.C. -> abc, S.A. -> sa.
    out: list[str] = []
    run: list[str] = []
    for token in raw:
        if len(token) == 1 and token.isalpha():
            run.append(token)
            continue
        if run:
            out.append("".join(run))
            run = []
        out.append(token)
    if run:
        out.append("".join(run))
    return out


def _strip_legal_forms(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        for form in LEGAL_FORMS:
            if tuple(tokens[i : i + len(form)]) == form:
                i += len(form)
                break
        else:
            out.append(tokens[i])
            i += 1
    return out


@lru_cache(maxsize=65536)
def normalise(raw: str) -> NormalisedName:
    """The tokens of a name. Removing legal forms or particles never empties a name: "The
    Company" stays "the company" rather than nothing."""
    tokens = _tokens(fold(raw))
    kept = [t for t in _strip_legal_forms(tokens) if t not in PARTICLES]
    return NormalisedName(original=raw, tokens=tuple(kept or tokens))


@lru_cache(maxsize=65536)
def skeleton(token: str) -> str | None:
    """A consonant skeleton for transliteration variants (Mohammed / Muhammad -> mhmd,
    Yusuf / Yousef -> ysf): common digraphs simplified, look-alike letters merged, vowels after
    the first letter dropped (a first vowel becomes `a`: Omar / Umar), doubles collapsed. Only
    for tokens of 4+ letters whose skeleton keeps 3+ letters; None otherwise."""
    if len(token) < 4 or not token.isalpha():
        return None
    word = token
    for digraph, single in _DIGRAPHS:
        word = word.replace(digraph, single)
    word = word.translate(_LETTERS)
    first = "a" if word[0] in _VOWELS else word[0]
    rest = [ch for ch in word[1:] if ch not in _VOWELS]
    out = [first]
    for ch in rest:
        if ch != out[-1]:
            out.append(ch)
    result = "".join(out)
    return result if len(result) >= 3 else None
