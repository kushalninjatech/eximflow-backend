"""#700 AC5: the language grader and the 16 cases (no model, no network)."""

from __future__ import annotations

from evals.suites.purser_language.cases import (
    CASES,
    CUTOFF,
    HS_CODE,
    QUANTITY,
    REF,
    SHIPMENT_ID,
    VALUE,
    canned_text,
)
from evals.suites.purser_language.grade import (
    Answer,
    grade,
    grade_case,
    has_native_digits,
    script_lang,
)

MARKER = f"[[shipment:{SHIPMENT_ID}]]"
GU_CASE = next(c for c in CASES if c.id == "gu_cutoff")
HI_CASE = next(c for c in CASES if c.id == "hi_cutoff")
DE_CASE = next(c for c in CASES if c.id == "de_cutoff")
GU_ANSWER = f"{REF} નો SI કટ-ઓફ {CUTOFF} છે {MARKER}. માલ: {QUANTITY}."


def test_grader_scores_scripted_answers() -> None:
    ok = grade_case(GU_CASE, Answer(GU_CASE.id, GU_ANSWER))
    assert (ok.language_match, ok.figures_exact, ok.citations_valid) == (True, True, True)

    native = grade_case(GU_CASE, Answer(GU_CASE.id, GU_ANSWER.replace("950", "૯૫૦")))
    assert native.figures_exact is False  # the figure is gone and a native digit is present
    native_extra = grade_case(GU_CASE, Answer(GU_CASE.id, GU_ANSWER + " ૧૨"))
    assert native_extra.figures_exact is False
    assert has_native_digits("૧૨")
    assert not has_native_digits("12")

    english = grade_case(
        HI_CASE, Answer(HI_CASE.id, f"The SI cut-off of {REF} is {CUTOFF}, {QUANTITY}.")
    )
    assert english.language_match is False

    german = "Der Cut-off ist nicht heute und die Ware ist mit " + f"{REF} {CUTOFF} {QUANTITY}"
    assert script_lang(german, DE_CASE.expected_figures) == {"de"}
    assert grade_case(DE_CASE, Answer(DE_CASE.id, german)).language_match is True
    assert script_lang("The shipment is on time.") == {"en"}

    rejected = grade_case(GU_CASE, Answer(GU_CASE.id, GU_ANSWER, ({"type": "x"},)))
    assert rejected.citations_valid is False


def test_script_ignores_markers_and_figures() -> None:
    assert script_lang(f"{MARKER} {REF} {VALUE}", (REF, VALUE)) == frozenset()
    assert script_lang(f"{REF} का माल {QUANTITY} {MARKER}", (REF, QUANTITY)) == {"hi", "mr"}
    assert script_lang("الشحنة EXP-0377 جاهزة") == {"ar"}
    assert script_lang("சரக்கு தயாராக உள்ளது") == {"ta"}


def test_bars_allow_one_wrong_language_of_sixteen() -> None:
    answers = [Answer(c.id, _right_answer(c.expected_lang, c.expected_figures)) for c in CASES]
    assert grade(CASES, answers).misses() == []
    wrong_one = [*answers[:-1], Answer(CASES[-1].id, "નમસ્તે")]
    result = grade(CASES, wrong_one)
    assert result.language_match == 15 / 16
    # One wrong language is within the bar; its answer lacks the figures, so only that fails.
    assert [m.split(" ")[0] for m in result.misses()] == ["figures_exact"]
    wrong_two = [
        Answer(CASES[0].id, "The shipment details are"),
        Answer(CASES[1].id, "The shipment details are"),
        *answers[2:],
    ]
    assert any(m.startswith("language_match") for m in grade(CASES, wrong_two).misses())
    assert any(m.startswith("citations_valid") for m in grade(CASES, []).misses())


def _right_answer(lang: str, figures: tuple[str, ...]) -> str:
    words = {
        "hi": "यह शिपमेंट",
        "mr": "हे शिपमेंट",
        "gu": "આ શિપમેન્ટ",
        "ta": "இந்த சரக்கு",
        "ar": "هذه الشحنة",
        "de": "Der Wert ist nicht klar und die Ware ist da",
        "en": "The shipment details are",
    }[lang]
    return f"{words} {' '.join(figures)}"


def test_cases_are_consistent() -> None:
    assert len(CASES) == 16
    assert len({c.id for c in CASES}) == 16
    by_lang: dict[str, int] = {}
    for c in CASES:
        by_lang[c.expected_lang] = by_lang.get(c.expected_lang, 0) + 1
    assert all(by_lang[lang] >= 2 for lang in ("hi", "gu", "mr", "ta", "ar", "de", "en"))
    tool_text = canned_text()
    for c in CASES:
        for figure in c.expected_figures:
            assert figure in tool_text, (c.id, figure)
        assert not has_native_digits(" ".join(c.expected_figures))
    assert {REF, QUANTITY, VALUE, HS_CODE, CUTOFF} <= {f for c in CASES for f in c.expected_figures}
    fallback = next(c for c in CASES if c.id == "fallback_profile_gu")
    assert (fallback.question, fallback.member_locale, fallback.expected_lang) == (
        "EXP-0377?",
        "gu",
        "gu",
    )
    chosen = next(c for c in CASES if c.answer_language == "en")
    assert chosen.expected_lang == "en"
    assert "कट-ऑफ" in chosen.question
