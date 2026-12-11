"""#865: the IN pack's caution-list rule is cited, unverified and carries no invented number."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import (
    CautionRule,
    RealisationRequestKind,
    RealisationScheme,
    RealisationStage,
    StageRecorder,
)
from app.packs.registry import get_pack


def test_in_caution_rule_is_cited_and_unverified() -> None:
    scheme = get_pack("IN").realisation_for(TradeDirection.EXPORT)
    assert scheme is not None
    rule = scheme.caution
    assert rule is not None
    assert rule.sources
    assert all(s.startswith("https://") and "rbi.org.in" in s for s in rule.sources)
    assert rule.accessed_on == date(2026, 12, 11)
    assert rule.verified is False
    assert rule.verify
    # No official source states a number of days (FEMA 23(R)/2026-RB Reg 13, RBI 2020 circular).
    assert rule.after_days_overdue is None
    assert scheme.declaration_bank_field == "ad_code"
    # #283's request rules survive the replace.
    assert {r.kind for r in scheme.requests} >= {
        RealisationRequestKind.EXTENSION,
        RealisationRequestKind.WRITE_OFF,
    }


def test_caution_rule_checks_its_threshold_and_sources() -> None:
    with pytest.raises(ValueError, match="1-3650"):
        CautionRule(label="x", after_days_overdue=0, sources=("https://example.test",))
    with pytest.raises(ValueError, match="sources"):
        CautionRule(label="x", after_days_overdue=None, sources=())
    assert CautionRule(label="x", after_days_overdue=365, sources=("s",)).after_days_overdue == 365


def test_packs_without_a_caution_rule_default_to_none() -> None:
    bare = RealisationScheme(
        name="x", stages=(RealisationStage("paid", "Paid", StageRecorder.PAYMENT),)
    )
    assert (bare.caution, bare.declaration_bank_field) == (None, None)
