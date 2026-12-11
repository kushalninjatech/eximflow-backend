"""#880: the IN pack's IGST refund names its payout account rule, cited and unverified."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.packs.base import PayoutAccountRule
from app.packs.registry import get_pack, list_packs

ROOT = Path(__file__).resolve().parents[2]


def _rule(**overrides: object) -> PayoutAccountRule:
    values: dict[str, object] = {
        "label": "Refund account",
        "authority": "Authority",
        "where_to_check": "The portal",
        "blocked_message": "Fix the account.",
        "currency": "INR",
        "sources": ("https://example.test/notice.pdf",),
        "accessed_on": date(2026, 12, 11),
        "verify": "check it",
    }
    values.update(overrides)
    return PayoutAccountRule(**values)  # type: ignore[arg-type]


def test_igst_refund_carries_the_cited_rule() -> None:
    program = get_pack("IN").incentive_program("IGST_REFUND")
    assert program is not None
    rule = program.payout_account
    assert rule is not None
    assert rule.currency == "INR"
    assert rule.authority == "ICEGATE / PFMS"
    assert "ICEGATE" in rule.label
    assert "IGST" in rule.label
    assert "PFMS" in rule.where_to_check
    assert "PFMS" in rule.blocked_message
    assert "ICEGATE" in rule.blocked_message
    assert set(rule.sources) >= {
        "https://www.chennaicustoms.gov.in/wp-content/uploads/2025/08/IGST-Refund-Response.pdf",
        "https://bangalorecustoms.gov.in/wp-content/uploads/2024/04/city_pn_45_2020.pdf",
    }
    assert rule.accessed_on == date(2026, 12, 11)
    assert rule.verified is False
    assert rule.verify
    assert "agent" not in rule.blocked_message.lower()
    # The TODO(verify) line is anchored by the register entry.
    code = (ROOT / "app/packs/in_/programmes.py").read_text()
    assert "TODO(verify): IGST refund account is an INR account" in code
    register = (ROOT / "docs/reference/verify_register.yaml").read_text()
    assert "id: IN-IGST-REFUND-ACCOUNT" in register


def test_only_igst_refund_has_the_rule() -> None:
    pack = get_pack("IN")
    with_rule = {p.code for p in pack.incentive_programs if p.payout_account is not None}
    assert with_rule == {"IGST_REFUND"}
    # Pack-neutral: no other pack carries one yet, and the field defaults to None.
    others = [
        p.code
        for pk in list_packs()
        if pk.code != "IN"
        for p in pk.incentive_programs
        if p.payout_account is not None
    ]
    assert others == []


def test_rule_validation() -> None:
    assert _rule().currency == "INR"
    assert _rule(currency=None, verified=True, verify=None).currency is None
    for name in ("label", "authority", "where_to_check", "blocked_message"):
        with pytest.raises(ValueError, match=name):
            _rule(**{name: "  "})
    with pytest.raises(ValueError, match="https"):
        _rule(sources=("http://example.test",))
    with pytest.raises(ValueError, match="sources"):
        _rule(sources=())
    with pytest.raises(ValueError, match="verify"):
        _rule(verify=None)
    with pytest.raises(ValueError, match="ISO 4217"):
        _rule(currency="inr")
