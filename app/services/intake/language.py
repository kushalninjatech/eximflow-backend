"""Deterministic language detection (hard rule 6: deterministic first, ADR 0049).

The translation reader costs a model call, so it runs only when this detector is not confident the
message is English. Script counts decide non-Latin languages outright; for Latin script, English
function words are weighed against Hinglish and common European markers. False "not English" only
costs one translation call; false "English" would send Hinglish to the classifier untranslated, so
the bar for "confidently English" is deliberately high.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SCRIPTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ar", re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")),
    ("hi", re.compile(r"[ऀ-ॿ]")),
    ("zh", re.compile(r"[一-鿿㐀-䶿]")),
    ("ja", re.compile(r"[぀-ヿ]")),
    ("ko", re.compile(r"[가-힯]")),
    ("th", re.compile(r"[฀-๿]")),
    ("ru", re.compile(r"[Ѐ-ӿ]")),
    ("el", re.compile(r"[Ͱ-Ͽ]")),
    ("he", re.compile(r"[֐-׿]")),
    ("bn", re.compile(r"[ঀ-৿]")),
)
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)

ENGLISH = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "from",
        "by",
        "at",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "will",
        "would",
        "can",
        "could",
        "please",
        "we",
        "you",
        "your",
        "our",
        "us",
        "it",
        "this",
        "that",
        "these",
        "those",
        "as",
        "have",
        "has",
        "had",
        "do",
        "does",
        "not",
        "no",
        "yes",
        "kindly",
        "send",
        "sent",
        "find",
        "attached",
        "regards",
        "thanks",
        "thank",
        "dear",
        "hi",
        "hello",
        "let",
        "know",
        "need",
        "required",
        "as",
        "soon",
        "per",
        "under",
        "about",
        "when",
        "what",
        "which",
        "who",
        "how",
        "shall",
        "may",
        "also",
        "into",
        "than",
        "then",
        "there",
        "their",
        "here",
    ]
)
HINGLISH = frozenset(
    [
        "hai",
        "hain",
        "kal",
        "aaj",
        "parso",
        "bhej",
        "bhejna",
        "bhejenge",
        "bhejunga",
        "bhejdenge",
        "karenge",
        "karunga",
        "kar",
        "karo",
        "nahi",
        "nahin",
        "kya",
        "aap",
        "bhai",
        "ji",
        "haan",
        "raha",
        "rahe",
        "rahi",
        "dunga",
        "denge",
        "tak",
        "abhi",
        "jaldi",
        "theek",
        "thik",
        "accha",
        "acha",
        "maal",
        "paisa",
        "wala",
        "wali",
        "mein",
        "mujhe",
        "hum",
        "humko",
        "apko",
        "aapko",
        "sir",
        "ji",
        "baje",
        "shaam",
        "subah",
        "sab",
        "kuch",
        "chahiye",
        "bata",
        "batao",
        "bolo",
        "diya",
        "dena",
    ]
)
OTHER_MARKERS: dict[str, frozenset[str]] = {
    "es": frozenset(
        [
            "el",
            "la",
            "los",
            "las",
            "de",
            "del",
            "que",
            "y",
            "por",
            "para",
            "con",
            "una",
            "uno",
            "estimado",
            "gracias",
            "favor",
        ]
    ),
    "pt": frozenset(
        [
            "o",
            "os",
            "as",
            "do",
            "da",
            "dos",
            "das",
            "que",
            "e",
            "para",
            "com",
            "uma",
            "obrigado",
            "favor",
            "prezado",
        ]
    ),
    "fr": frozenset(
        [
            "le",
            "la",
            "les",
            "des",
            "du",
            "et",
            "pour",
            "avec",
            "une",
            "merci",
            "bonjour",
            "veuillez",
            "nous",
            "vous",
        ]
    ),
    "de": frozenset(
        [
            "der",
            "die",
            "das",
            "und",
            "mit",
            "für",
            "eine",
            "einen",
            "bitte",
            "danke",
            "wir",
            "sie",
            "ist",
            "nicht",
        ]
    ),
    "it": frozenset(
        ["il", "lo", "gli", "della", "per", "con", "una", "grazie", "gentile", "cortesemente"]
    ),
    "tr": frozenset(["ve", "ile", "için", "bir", "lütfen", "teşekkür", "ederiz", "merhaba"]),
}
MIN_ENGLISH_RATIO = 0.15
NON_LATIN_SHARE = 0.2


@dataclass(frozen=True, slots=True)
class LanguageGuess:
    language: str | None  # ISO 639-1 when guessed, None when there is too little text
    confident_english: bool
    reason: str


def _letters(text: str) -> list[str]:
    return [c for c in text if c.isalpha()]


def detect_language(text: str) -> LanguageGuess:
    normalised = unicodedata.normalize("NFKC", text or "")
    letters = _letters(normalised)
    if len(letters) < 3:
        return LanguageGuess(None, True, "too_short")
    for code, pattern in _SCRIPTS:
        share = sum(1 for c in letters if pattern.match(c)) / len(letters)
        if share >= NON_LATIN_SHARE:
            return LanguageGuess(code, False, f"script:{code}")
    words = [w.casefold() for w in _WORD.findall(normalised)]
    if not words:
        return LanguageGuess(None, True, "no_words")
    english = sum(1 for w in words if w in ENGLISH)
    hinglish = sum(1 for w in words if w in HINGLISH)
    if hinglish >= 2 and hinglish * 3 >= english:
        return LanguageGuess("hi", False, "hinglish_markers")
    best_other, other_hits = max(
        ((code, sum(1 for w in words if w in markers)) for code, markers in OTHER_MARKERS.items()),
        key=lambda item: item[1],
    )
    if other_hits >= 3 and other_hits > english:
        return LanguageGuess(best_other, False, f"markers:{best_other}")
    ratio = english / len(words)
    if ratio >= MIN_ENGLISH_RATIO and hinglish < 2:
        return LanguageGuess("en", True, "english_markers")
    if len(words) <= 4 and hinglish == 0 and other_hits == 0:
        # "Noted, thanks" / "PO attached": too short to doubt, nothing foreign in it.
        return LanguageGuess("en", True, "short_latin")
    return LanguageGuess(None, False, "uncertain")
