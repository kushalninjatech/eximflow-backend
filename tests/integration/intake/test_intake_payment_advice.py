"""A payment advice in the Smart inbox suggests "Check the suggested payment" (ADR 0063): a
suggestion only, no approval and no payment."""

from __future__ import annotations

from app.core.intake_constants import AnalysisStatus
from tests.intake_fixtures import classification
from tests.integration.conftest import Workspace
from tests.integration.intake.support import make_env


async def test_payment_advice_suggests_recording_a_payment(ws: Workspace) -> None:
    env = await make_env(ws)
    env.harness.a.push(
        "intake_classify",
        classification(
            intent="payment_advice",
            evidence=["USD 12,450.00 has been credited"],
            summary="Bank advice of a payment received",
        ),
    )
    out = await env.run("Advice: USD 12,450.00 has been credited to your account.")
    assert out.status is AnalysisStatus.COMPLETED
    analysis = await env.analysis(out.message_id)
    kinds = [a["kind"] for a in analysis.suggested_actions]
    assert "record_payment" in kinds
    [action] = [a for a in analysis.suggested_actions if a["kind"] == "record_payment"]
    assert action["approval_id"] is None
    assert action["label"] == "Check the suggested payment"
