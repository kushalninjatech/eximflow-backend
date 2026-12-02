"""The reader interface autonomy gates use (ADR 0212)."""

from __future__ import annotations

from app.core.shadow_metrics import StaticShadowMetrics, empty_agreement
from app.core.stats import rate


async def test_no_evidence_never_passes_a_gate() -> None:
    a = await StaticShadowMetrics().agreement(
        action_type="send_reminder", recipient_class="regular_forwarder"
    )
    assert a.samples == 0
    assert a.lower_bound == 0.0
    assert a.rate.value is None
    assert a.critical_errors_recent == 0


async def test_static_table_returns_what_it_holds() -> None:
    held = empty_agreement("send_reminder", "supplier")
    held = type(held)(
        action_type="send_reminder",
        recipient_class="supplier",
        window_days=90,
        samples=200,
        matches=196,
        rate=rate(196, 200),
        no_human_action=12,
        recent=200,
        critical_errors_recent=0,
        last_critical_at=None,
    )
    reader = StaticShadowMetrics({("send_reminder", "supplier"): held})
    got = await reader.agreement(action_type="send_reminder", recipient_class="supplier")
    assert got is held
    assert got.lower_bound > 0.94
