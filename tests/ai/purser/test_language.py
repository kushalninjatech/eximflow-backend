"""#700 AC1-AC3: who decides Purser's answer language, the prompt text and ASCII digits."""

from __future__ import annotations

import uuid

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.purser.language import AnswerLanguage, ascii_digits, base_tag, language_rule, resolve
from app.core.purser_constants import ANSWER_LANGUAGES

SHIPMENT = uuid.UUID("00000000-0000-7000-8000-000000000377")


def test_supported_set_is_the_agreed_thirty() -> None:
    assert len(ANSWER_LANGUAGES) == 30
    assert ANSWER_LANGUAGES["gu"] == "Gujarati"
    assert ANSWER_LANGUAGES["or"] == "Odia"


@pytest.mark.parametrize(
    ("tag", "base"),
    [("hi-IN", "hi"), ("  GU ", "gu"), ("HI-in", "hi"), ("pt_BR", "pt"), ("", None), (None, None)],
)
def test_base_tag(tag: str | None, base: str | None) -> None:
    assert base_tag(tag) == base


@pytest.mark.parametrize(
    ("requested", "member", "tenant", "code", "chosen"),
    [
        ("hi", "gu", "de", "hi", True),
        ("HI-in", None, None, "hi", True),
        (None, "gu-IN", "de", "gu", False),
        (None, None, "de", "de", False),
        (None, "xx", "de", "de", False),
        (None, "en-IN", "hi", "en", False),
        (None, None, None, "en", False),
        (None, "", "klingon", "en", False),
        ("xx", "ta", None, "ta", False),
    ],
)
def test_resolve_order(
    requested: str | None, member: str | None, tenant: str | None, code: str, chosen: bool
) -> None:
    got = resolve(requested, member, tenant)
    assert (got.code, got.chosen) == (code, chosen)
    assert got.name == ANSWER_LANGUAGES[code]


def test_language_rule_texts() -> None:
    assert (
        language_rule(AnswerLanguage("hi", "Hindi", True))
        == "Always answer in Hindi (hi): the person chose this language."
    )
    assert language_rule(AnswerLanguage("gu", "Gujarati", False)) == (
        "Answer in the language of the person's latest question. If the question doesn't show a "
        "language (for example it is only a reference, a number or a name), answer in "
        "Gujarati (gu)."
    )


@pytest.mark.parametrize(
    ("native", "ascii_"),
    [
        ("\u0967\u0968,\u096a\u0966\u0966.\u0966\u0966", "12,400.00"),  # Devanagari
        ("૯૫૦ KGS", "950 KGS"),  # Gujarati
        ("௧௨௩", "123"),  # Tamil
        ("০১২৩৪৫৬৭৮৯", "0123456789"),  # Bengali
        ("٩٥٠", "950"),  # Arabic-Indic
        ("۱۲۳", "123"),  # Extended Arabic-Indic
        ("\uff11\uff12\uff13", "123"),  # full-width
    ],
)
def test_ascii_digits_scripts(native: str, ascii_: str) -> None:
    assert ascii_digits(native) == ascii_


def test_ascii_digits_leaves_markers() -> None:
    text = f"EXP-0377 का माल ९५० KGS [[shipment:{SHIPMENT}]] है। USD 12,400.00 ¼ ²"
    assert ascii_digits(text) == (
        f"EXP-0377 का माल 950 KGS [[shipment:{SHIPMENT}]] है। USD 12,400.00 ¼ ²"
    )
    assert ascii_digits("") == ""
    assert ascii_digits("plain ascii 123") == "plain ascii 123"


def test_v2_keeps_untrusted_section() -> None:
    registry = get_prompt_registry()
    v1 = registry.get("purser_planner", "v1").body
    v2 = registry.get("purser_planner", "v2").body

    def untrusted(text: str) -> str:
        start = text.index("Untrusted content:")
        return text[start : text.index("Confirmed team facts", start)]

    assert untrusted(v1) == untrusted(v2)
    assert "{{language_rule}}" in v2
    assert v2.index("Language:") < v2.index("Untrusted content:")
    assert "language_rule" not in v1


def test_v2_renders_the_language_section() -> None:
    prompt = get_prompt_registry().get("purser_planner", "v2")
    text = prompt.render(
        {
            "company_name": "C",
            "today": "2026-12-01",
            "time_zone": "UTC",
            "user_name": "U",
            "user_role": "owner",
            "memories": "(none yet)",
            "skill": "",
            "language_rule": language_rule(resolve("hi", None, None)),
        }
    )
    assert "Always answer in Hindi (hi)" in text
    assert "never convert digits to another script" in text
    assert "{{" not in text
