"""The prototype's walkthrough end to end on the seeded workspace (ADR 0064), in-process with the
scripted fake provider: every screen's API answers and the transcript reads like the demo."""

from __future__ import annotations

from app.seed.demo import DemoReport, DemoWorld
from app.seed.demo_data import DEMO_ORG
from app.seed.walkthrough import Walkthrough


async def test_walkthrough_runs_every_screen(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    lines: list[str] = []
    t = await Walkthrough(demo_world.client(DEMO_ORG), demo_world.ai, out=lines.append).run()
    text = "\n".join(lines)
    for section in (
        "1. Onboarding",
        "2. Operations summary",
        "3. Inbox",
        "4. Orders",
        "5. Approvals",
        "6. Shipments",
        "7. Shipment file",
        "8. Document review",
        "9. Payments",
        "10. Purser",
        "11. Automations",
    ):
        assert f"== {section}" in text, section
    assert t.skipped == []
    f = t.facts
    assert f["workspace"] == "Meridian Exports"
    assert f["receivables_available"] is True
    assert f["held_subject"] == "Updated bank details for remittance"
    assert f["bl_linked"] is True
    assert f["analysis_status"] == "completed"
    assert f["approved_status"] == "edited_and_approved"
    assert f["board_groups"]["in_transit"] >= 1
    assert f["board_groups"]["closed"] >= 1
    assert {"hs.consistent", "consignee.consistent"} <= set(f["mismatches"])
    assert f["corrected"] == "corrected"
    assert f["bank_charges"] == "45.0000"
    for question, (status, citations, tools) in f["purser"].items():
        assert status == "complete", question
        assert citations >= 1, question
        assert set(tools) == {"ok"}, question
    assert f["proposed_memory"] >= 2
    assert "agent" not in text.lower()
