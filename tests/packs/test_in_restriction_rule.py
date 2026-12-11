"""#885: the IN pack's restriction on further exports (FEMA 23(R)/2026-RB Reg 13) is cited,
unverified and anchored in the register; `CautionRule` validates the new fields."""

from __future__ import annotations

import inspect
from datetime import date
from pathlib import Path

import pytest

from app.core.constants import TradeDirection
from app.packs.base import CautionRule, RealisationRequestKind
from app.packs.in_ import payments
from app.packs.registry import get_pack

ROOT = Path(__file__).parents[2]


def test_in_restriction_is_cited_and_unverified() -> None:
    scheme = get_pack("IN").realisation_for(TradeDirection.EXPORT)
    assert scheme is not None
    rule = scheme.caution
    assert rule is not None
    assert rule.restriction_after_months == 12
    assert rule.restriction_label == (
        "Further exports only against full advance payment or an irrevocable letter of credit"
    )
    # The FEMA 23(R)/2026-RB page is a source, with an access date; unverified, to verify.
    assert payments.FEMA_2026 in rule.sources
    assert rule.accessed_on is not None
    assert date(2026, 12, 12) == payments.RESTRICTION_ACCESSED
    assert rule.verified is False
    assert rule.verify
    # The caution-list threshold stays None (no official number of days, #865).
    assert rule.after_days_overdue is None
    # #865's and #283's settings survive the replace.
    assert scheme.declaration_bank_field == "ad_code"
    assert {r.kind for r in scheme.requests} >= {
        RealisationRequestKind.EXTENSION,
        RealisationRequestKind.WRITE_OFF,
    }
    # The code carries the quote, the TODO(verify) and the register id; the register has it.
    source = inspect.getsource(payments)
    assert "Regulation 13" in source
    assert "beyond one year from the due date of realisation" in source
    assert "TODO(verify): IN-UNREALISED-RESTRICTION" in source
    register = (ROOT / "docs" / "reference" / "verify_register.yaml").read_text()
    assert "- id: IN-UNREALISED-RESTRICTION" in register


def test_caution_rule_validation() -> None:
    src = ("https://example.test",)
    for months in (0, 121, -1):
        with pytest.raises(ValueError, match="1-120"):
            CautionRule(
                label="x",
                after_days_overdue=None,
                sources=src,
                restriction_after_months=months,
                restriction_label="Advance only",
            )
    for label in (None, "", "   "):
        with pytest.raises(ValueError, match="restriction_label"):
            CautionRule(
                label="x",
                after_days_overdue=None,
                sources=src,
                restriction_after_months=12,
                restriction_label=label,
            )
    for months in (1, 120):
        ok = CautionRule(
            label="x",
            after_days_overdue=None,
            sources=src,
            restriction_after_months=months,
            restriction_label="Advance only",
        )
        assert ok.restriction_after_months == months
    bare = CautionRule(label="x", after_days_overdue=None, sources=src)
    assert (bare.restriction_after_months, bare.restriction_label) == (None, None)
