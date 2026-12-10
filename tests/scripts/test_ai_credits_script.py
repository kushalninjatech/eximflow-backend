"""`scripts/ai_credits.py` (#711): arguments and exit codes that need no database. Inserting
a rate and granting by slug run against the real database in
`tests/integration/ai_credits/test_ai_credits_script_db.py`."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.ai_credits import CreditRequestStatus
from app.core.ai_usage import Meter
from scripts import ai_credits


def test_set_rate_parses_meter_rate_time_and_note() -> None:
    args = ai_credits.parse_args(
        [
            "set-rate",
            "--meter",
            "ai_drafts",
            "--credits-per-unit",
            "2.5",
            "--from",
            "2027-02-01",
            "--note",
            " repriced ",
        ]
    )
    assert args.meter is Meter.AI_DRAFTS
    assert args.credits_per_unit == Decimal("2.5")
    assert args.effective_from is not None
    assert args.effective_from.tzinfo is not None
    assert args.note == "repriced"
    assert ai_credits.parse_args(["requests"]).status is CreditRequestStatus.OPEN


def test_grant_parses_workspace_amount_reason() -> None:
    args = ai_credits.parse_args(
        ["grant", "--workspace", "meridian", "--amount", "500", "--reason", "Goodwill"]
    )
    assert (args.workspace, args.amount, args.reason, args.key) == (
        "meridian",
        Decimal(500),
        "Goodwill",
        None,
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["set-rate", "--meter", "bogus", "--credits-per-unit", "1"],
        ["set-rate", "--meter", "ai_drafts", "--credits-per-unit", "-1"],
        ["set-rate", "--meter", "ai_drafts", "--credits-per-unit", "abc"],
        ["set-rate", "--meter", "ai_drafts", "--credits-per-unit", "1", "--from", "soon"],
        ["set-rate", "--credits-per-unit", "1"],
        ["set-rate", "--meter", "ai_drafts", "--credits-per-unit", "1", "--from", "2020-01-01"],
        ["grant", "--workspace", "w", "--amount", "0", "--reason", "x"],
        ["grant", "--workspace", "w", "--amount", "-5", "--reason", "x"],
        ["grant", "--workspace", "w", "--amount", "1000001", "--reason", "x"],
        ["grant", "--workspace", "w", "--amount", "1.00001", "--reason", "x"],
        ["grant", "--workspace", "w", "--amount", "NaN", "--reason", "x"],
        ["grant", "--workspace", "w", "--amount", "5", "--reason", "  "],
        ["requests", "--status", "closed"],
        ["bogus"],
        [],
    ],
)
def test_bad_input_exit_2(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        ai_credits.parse_args(argv)
    assert exc.value.code == 2
