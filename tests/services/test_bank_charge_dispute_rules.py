"""#876: how a `bank_overcharge` row ends from the bank's live answer, and the money recovered
(the refund, capped at the overcharge). Pure rules, no database."""

from __future__ import annotations

from decimal import Decimal

from app.core.money_at_risk_constants import MoneyAtRiskKind, MoneyAtRiskResolution
from app.repositories.money_at_risk import SubjectState
from app.services.money_at_risk.refunds_and_charges import (
    overcharge_recovered,
    resolve_bank_overcharge,
)
from app.services.money_at_risk.service import resolution_for

REFUNDED = SubjectState(dispute_outcome="refunded", refunded_amount=Decimal("21.35"))
DECLINED = SubjectState(dispute_outcome="declined")


def test_resolve_bank_overcharge() -> None:
    assert resolve_bank_overcharge(None) is MoneyAtRiskResolution.CLEARED
    assert resolve_bank_overcharge(SubjectState()) is MoneyAtRiskResolution.CLEARED
    assert resolve_bank_overcharge(REFUNDED) is MoneyAtRiskResolution.RECOVERED
    assert resolve_bank_overcharge(DECLINED) is MoneyAtRiskResolution.LOST
    # The snapshot's dispatcher routes the kind to the rule.
    kind = MoneyAtRiskKind.BANK_OVERCHARGE
    assert resolution_for(kind, "payment", REFUNDED) is MoneyAtRiskResolution.RECOVERED
    assert resolution_for(kind, "payment", DECLINED) is MoneyAtRiskResolution.LOST
    assert resolution_for(kind, "payment", None) is MoneyAtRiskResolution.CLEARED


def test_overcharge_recovered() -> None:
    over = Decimal("21.3500")
    assert overcharge_recovered(REFUNDED, over) == Decimal("21.35")
    above = SubjectState(dispute_outcome="refunded", refunded_amount=Decimal("30.00"))
    assert overcharge_recovered(above, over) == over
    partial = SubjectState(dispute_outcome="refunded", refunded_amount=Decimal("10.00"))
    assert overcharge_recovered(partial, over) == Decimal("10.00")
    assert overcharge_recovered(DECLINED, over) is None
    assert overcharge_recovered(SubjectState(), over) is None
    assert overcharge_recovered(None, over) is None
