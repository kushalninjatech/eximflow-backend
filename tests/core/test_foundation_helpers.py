"""Pure helpers: numbering templates and periods, ETags, permissions, audit diffs."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.constants import NumberingReset, Role
from app.core.diff import changes_between
from app.core.exceptions import PreconditionFailedError, PreconditionRequiredError
from app.core.http import ensure_version, etag_for, parse_if_match
from app.core.numbering import (
    DEFAULT_SERIES,
    fiscal_year_start,
    period_label,
    render,
    validate_template,
)
from app.core.permissions import ROLE_PERMISSIONS, Permission, has_permission, permissions_for

# ---------------------------------------------------------------- numbering


@pytest.mark.parametrize(
    ("today", "start", "expected"),
    [
        (date(2026, 4, 1), 4, 2026),
        (date(2027, 3, 31), 4, 2026),
        (date(2026, 1, 1), 1, 2026),
        (date(2026, 12, 31), 1, 2026),
        (date(2026, 6, 30), 7, 2025),
        (date(2026, 7, 1), 7, 2026),
        (date(2026, 9, 30), 10, 2025),
    ],
)
def test_fiscal_year_start(today: date, start: int, expected: int) -> None:
    assert fiscal_year_start(today, start) == expected


@pytest.mark.parametrize(
    ("reset", "today", "start", "expected"),
    [
        (NumberingReset.NEVER, date(2026, 12, 1), 4, None),
        (NumberingReset.CALENDAR_YEAR, date(2026, 12, 1), 4, "2026"),
        (NumberingReset.FISCAL_YEAR, date(2026, 12, 1), 4, "26-27"),
        (NumberingReset.FISCAL_YEAR, date(2027, 3, 31), 4, "26-27"),
        (NumberingReset.FISCAL_YEAR, date(2027, 4, 1), 4, "27-28"),
        (NumberingReset.FISCAL_YEAR, date(2026, 12, 1), 1, "2026"),
        (NumberingReset.FISCAL_YEAR, date(2099, 5, 1), 4, "99-00"),
    ],
)
def test_period_label(reset: NumberingReset, today: date, start: int, expected: str | None) -> None:
    assert period_label(reset, today, start) == expected


@pytest.mark.parametrize(
    ("template", "seq", "today", "start", "expected"),
    [
        ("EXP-{seq:4}", 418, date(2026, 12, 1), 4, "EXP-0418"),
        ("PI/{fy}/{seq:3}", 88, date(2026, 12, 1), 4, "PI/26-27/088"),
        ("INV/{fyyyy}/{seq:4}", 371, date(2026, 12, 1), 4, "INV/2026-27/0371"),
        ("QT-{yy}-{seq:3}", 114, date(2026, 12, 1), 4, "QT-26-114"),
        ("{yyyy}-{seq:1}", 12345, date(2026, 1, 1), 1, "2026-12345"),
        ("PI/{fy}/{seq:3}", 1, date(2026, 12, 1), 1, "PI/2026/001"),
        ("A{seq:2}", 7, date(2026, 1, 1), 1, "A07"),
    ],
)
def test_render(template: str, seq: int, today: date, start: int, expected: str) -> None:
    validate_template(template)
    assert render(template, seq, today, start) == expected


@pytest.mark.parametrize(
    ("template", "message"),
    [
        ("NO-SEQ", "exactly one"),
        ("{seq:3}-{seq:3}", "exactly one"),
        ("X-{seq}", "width"),
        ("X-{seq:0}", "width"),
        ("X-{seq:10}", "width"),
        ("X-{month}-{seq:3}", "Unknown"),
        ("X-{seq:3}}", "Braces"),
        ("{X-{seq:3}", "Braces"),
    ],
)
def test_invalid_templates(template: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        validate_template(template)


def test_default_series_are_valid() -> None:
    for template, _ in DEFAULT_SERIES.values():
        validate_template(template)


# ---------------------------------------------------------------- etag / If-Match


@pytest.mark.parametrize("header", ['W/"3"', '"3"', ' W/"3" '])
def test_parse_if_match(header: str) -> None:
    assert parse_if_match(header) == 3


@pytest.mark.parametrize("header", [None, "", "   "])
def test_missing_if_match_is_428(header: str | None) -> None:
    with pytest.raises(PreconditionRequiredError):
        parse_if_match(header)


@pytest.mark.parametrize("header", ["3", "W/3", '"abc"', "*", 'W/"3", W/"4"'])
def test_malformed_if_match_is_412(header: str) -> None:
    with pytest.raises(PreconditionFailedError):
        parse_if_match(header)


def test_etag_round_trip_and_version_check() -> None:
    assert parse_if_match(etag_for(12)) == 12
    ensure_version(4, 4)
    with pytest.raises(PreconditionFailedError) as exc:
        ensure_version(3, 4)
    assert exc.value.details == {"current_version": 4}


# ---------------------------------------------------------------- permissions


def test_owner_has_everything() -> None:
    assert permissions_for(Role.OWNER) == frozenset(Permission)


def test_admin_cannot_write_finance() -> None:
    assert not has_permission(Role.ADMIN, Permission.FINANCE_WRITE)
    assert has_permission(Role.ADMIN, Permission.MEMBERS_MANAGE)


@pytest.mark.parametrize(
    ("role", "allowed", "denied"),
    [
        (Role.OPS, Permission.TRADE_WRITE, Permission.FINANCE_READ),
        (Role.FINANCE, Permission.FINANCE_WRITE, Permission.MASTER_WRITE),
        (Role.VIEWER, Permission.TRADE_READ, Permission.APPROVALS_DECIDE),
    ],
)
def test_role_boundaries(role: Role, allowed: Permission, denied: Permission) -> None:
    assert has_permission(role, allowed)
    assert not has_permission(role, denied)


def test_every_role_is_mapped_and_can_read_the_workspace() -> None:
    assert set(ROLE_PERMISSIONS) == set(Role)
    for role in Role:
        assert has_permission(role, Permission.TENANT_READ)


def test_only_owner_and_admin_manage_members_and_settings() -> None:
    managers = {r for r in Role if has_permission(r, Permission.MEMBERS_MANAGE)}
    assert managers == {Role.OWNER, Role.ADMIN}


# ---------------------------------------------------------------- audit diffs


def test_changes_between_reports_only_changes() -> None:
    before = {"a": 1, "b": "x", "updated_at": "t1", "version": 1}
    after = {"a": 2, "b": "x", "updated_at": "t2", "version": 2}
    assert changes_between(before, after) == {"a": {"from": 1, "to": 2}}


def test_changes_between_hides_sensitive_values() -> None:
    assert changes_between({"iban": "DE00"}, {"iban": "DE11"}) == {"iban": {"changed": True}}


def test_changes_between_limited_to_fields() -> None:
    assert changes_between({"a": 1, "b": 1}, {"a": 2, "b": 2}, fields=["b"]) == {
        "b": {"from": 1, "to": 2}
    }
