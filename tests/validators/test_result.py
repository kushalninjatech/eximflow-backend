"""Result model, message rendering and copy coverage."""

from __future__ import annotations

import re
import string

import pytest

from app.core import copy
from app.validators.codes import ValidationCode
from app.validators.result import Result, Severity, combine, failed, issue, passed, warning


def test_passed_is_ok_with_value() -> None:
    r = passed("X")
    assert r.ok
    assert r.value == "X"
    assert r.code is None
    assert r.message is None
    assert r.errors == ()
    assert r.warnings == ()


def test_failed_carries_code_message_and_params() -> None:
    r: Result[str] = failed(ValidationCode.CONTAINER_CHECK_DIGIT, "ABCU", expected=3, actual=4)
    assert not r.ok
    assert r.value == "ABCU"
    assert r.code is ValidationCode.CONTAINER_CHECK_DIGIT
    assert r.message == "The container number's check digit should be 3, not 4."
    assert dict(r.errors[0].params) == {"expected": "3", "actual": "4"}


def test_warnings_do_not_fail() -> None:
    r = passed("X", warning(ValidationCode.BIC_TEST))
    assert r.ok
    assert r.code is None
    assert r.warnings[0].severity is Severity.WARNING
    assert r.codes == (ValidationCode.BIC_TEST,)


def test_first_error_wins_for_code_and_message() -> None:
    r: Result[str] = Result(
        value=None,
        issues=(
            warning(ValidationCode.BIC_TEST),
            issue(ValidationCode.IBAN_CHECKSUM),
            issue(ValidationCode.IBAN_FORMAT),
        ),
    )
    assert r.code is ValidationCode.IBAN_CHECKSUM
    assert len(r.errors) == 2


def test_combine_merges_issues() -> None:
    a: Result[str] = failed(ValidationCode.IBAN_FORMAT)
    b = passed("y", warning(ValidationCode.BIC_TEST))
    c = combine("z", a, b)
    assert c.value == "z"
    assert c.codes == (ValidationCode.IBAN_FORMAT, ValidationCode.BIC_TEST)
    assert not c.ok


def test_result_is_immutable() -> None:
    r = passed("x")
    with pytest.raises(AttributeError):
        r.value = "y"  # type: ignore[misc]


@pytest.mark.parametrize("code", list(ValidationCode))
def test_every_code_has_a_message(code: ValidationCode) -> None:
    assert code.value in copy.VALIDATION_MESSAGES


@pytest.mark.parametrize("code", list(ValidationCode))
def test_messages_are_sentences_without_agent(code: ValidationCode) -> None:
    text = copy.VALIDATION_MESSAGES[code.value]
    assert text.endswith(".")
    assert not re.search(r"\bagents?\b", text, re.IGNORECASE)


def test_no_orphan_messages() -> None:
    assert set(copy.VALIDATION_MESSAGES) == {c.value for c in ValidationCode}


@pytest.mark.parametrize("code", list(ValidationCode))
def test_message_renders_with_all_placeholders(code: ValidationCode) -> None:
    template = copy.VALIDATION_MESSAGES[code.value]
    names = {f for _, f, _, _ in string.Formatter().parse(template) if f}
    rendered = issue(code, **{n: f"<{n}>" for n in names}).message
    assert "{" not in rendered
    for n in names:
        assert f"<{n}>" in rendered


def test_missing_placeholder_stays_visible() -> None:
    assert copy.validation_message("required") == "{field} is required."
    assert copy.validation_message("no.such.code") == "no.such.code"
