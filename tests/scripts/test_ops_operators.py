"""`scripts/ops_operators.py` (#168): argument parsing only; the database behaviour (audit rows,
exit codes on real data) runs in `tests/integration/ops/test_ops_audit.py`."""

from __future__ import annotations

import pytest

from app.core.platform_ops_constants import OperatorRole
from scripts import ops_operators


def test_grant_parses_email_role_and_note() -> None:
    args = ops_operators.parse_args(
        ["grant", " Ops@Example.TEST ", "--role", "reviewer", "--note", " on call "]
    )
    assert (args.command, args.email, args.role, args.note) == (
        "grant",
        "ops@example.test",
        OperatorRole.REVIEWER,
        "on call",
    )
    assert ops_operators.parse_args(["grant", "a@b.test", "--role", "operator"]).note is None


@pytest.mark.parametrize(
    "argv",
    [
        ["grant", "a@b.test"],  # the role is required
        ["grant", "a@b.test", "--role", "owner"],
        ["grant", "not-an-email", "--role", "operator"],
        ["grant", "a@b.test", "--role", "operator", "--note", "   "],
        ["grant", "a@b.test", "--role", "operator", "--note", "x" * 501],
        ["revoke"],
        ["delete", "a@b.test"],
        [],
    ],
)
def test_bad_arguments_exit_2(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        ops_operators.parse_args(argv)
    assert exc.value.code == 2


def test_revoke_and_list() -> None:
    assert ops_operators.parse_args(["revoke", "a@b.test"]).email == "a@b.test"
    assert ops_operators.parse_args(["list"]).all is False
    assert ops_operators.parse_args(["list", "--all"]).all is True
