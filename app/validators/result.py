"""The small result model every validator returns.

A validator never raises for bad *input*: it returns a `Result` carrying the normalised value (when
it could be computed) and zero or more `Issue`s. Errors make `ok` false; warnings don't. Messages
come from `app.core.copy.VALIDATION_MESSAGES`, keyed by the stable `ValidationCode`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from app.core.copy import validation_message
from app.validators.codes import ValidationCode


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Issue:
    code: ValidationCode
    severity: Severity
    message: str
    params: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True)
class Result[T]:
    """`value` is the normalised value (None when the input could not be normalised)."""

    value: T | None = None
    issues: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        return not any(i.severity is Severity.ERROR for i in self.issues)

    @property
    def errors(self) -> tuple[Issue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[Issue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.WARNING)

    @property
    def code(self) -> ValidationCode | None:
        """The first error's code (None when ok)."""
        errs = self.errors
        return errs[0].code if errs else None

    @property
    def message(self) -> str | None:
        """The first error's message (None when ok)."""
        errs = self.errors
        return errs[0].message if errs else None

    @property
    def codes(self) -> tuple[ValidationCode, ...]:
        return tuple(i.code for i in self.issues)


def issue(code: ValidationCode, severity: Severity = Severity.ERROR, /, **params: object) -> Issue:
    str_params = {k: str(v) for k, v in params.items()}
    return Issue(
        code=code,
        severity=severity,
        message=validation_message(code.value, str_params),
        params=MappingProxyType(str_params),
    )


def warning(code: ValidationCode, /, **params: object) -> Issue:
    return issue(code, Severity.WARNING, **params)


def passed[T](value: T, /, *warnings: Issue) -> Result[T]:
    return Result(value=value, issues=tuple(warnings))


def failed[T](code: ValidationCode, value: T | None = None, /, **params: object) -> Result[T]:
    return Result(value=value, issues=(issue(code, **params),))


def combine[T](value: T | None, *results: Result[object]) -> Result[T]:
    """Merge the issues of several results onto one value."""
    return Result(value=value, issues=tuple(i for r in results for i in r.issues))
