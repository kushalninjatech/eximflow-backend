"""Purser's answer language (#700): who decides, the prompt text, and ASCII digits.

The model detects the language of the person's own question. Code resolves only the explicit
choice and the fallback (profile language, workspace language, English). Pure: no I/O.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from app.core.purser_constants import ANSWER_LANGUAGES


@dataclass(frozen=True, slots=True)
class AnswerLanguage:
    code: str
    name: str
    # True when the person picked this language for this message.
    chosen: bool


def base_tag(tag: str | None) -> str | None:
    """`"hi-IN"` -> `"hi"`, `"  GU "` -> `"gu"`, empty or None -> None."""
    if tag is None:
        return None
    cleaned = tag.strip().lower().replace("_", "-")
    base = cleaned.split("-", 1)[0]
    return base or None


def _supported(tag: str | None) -> str | None:
    base = base_tag(tag)
    return base if base in ANSWER_LANGUAGES else None


def resolve(
    requested: str | None, member_locale: str | None, tenant_locale: str | None
) -> AnswerLanguage:
    chosen = _supported(requested)
    if chosen is not None:
        return AnswerLanguage(chosen, ANSWER_LANGUAGES[chosen], True)
    for tag in (member_locale, tenant_locale):
        code = _supported(tag)
        if code is not None:
            return AnswerLanguage(code, ANSWER_LANGUAGES[code], False)
    return AnswerLanguage("en", ANSWER_LANGUAGES["en"], False)


def language_rule(lang: AnswerLanguage) -> str:
    if lang.chosen:
        return f"Always answer in {lang.name} ({lang.code}): the person chose this language."
    return (
        "Answer in the language of the person's latest question. If the question doesn't show a "
        "language (for example it is only a reference, a number or a name), answer in "
        f"{lang.name} ({lang.code})."
    )


def ascii_digits(text: str) -> str:
    """Every Unicode decimal digit becomes 0-9; nothing else changes."""
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.decimal(ch)) if not ch.isascii() and ch.isdecimal() else ch for ch in text
    )
