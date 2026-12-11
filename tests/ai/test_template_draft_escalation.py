"""The `template_draft.v1` escalation rule (#683, ADR 0712; ADR 0013 Amendment 2)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.ai.router.config import ESCALATION_SCHEMAS, EscalationSpec, get_router_config
from app.ai.router.escalation import EMPTY_OUTPUT, LOW_CONFIDENCE, decide, template_draft_reason
from app.ai.schemas.template_draft import TemplateDraft
from app.core.constants import ModelTier
from evals.suites.template_sample.route import TASK, low_cost_config

SPEC = EscalationSpec(
    tier=ModelTier.FRONTIER,
    cost_ceiling_usd=Decimal("2.00"),
    min_confidence=Decimal("0.6"),
    max_weak=0,
)
GOOD = [
    ("doc.number", "Invoice No."),
    ("doc.date", "Date"),
    ("seller", "Exporter"),
    ("consignee", "Consignee"),
    ("transport.pol", "Port of Loading"),
    ("transport.pod", "Port of Discharge"),
    ("line.description", "Description of Goods"),
    ("line.quantity", "Quantity"),
    ("line.amount", "Amount"),
    ("totals.amount", "Total Invoice Value"),
]
KIND = {
    "doc": "meta",
    "seller": "parties",
    "consignee": "parties",
    "transport": "route",
    "line": "lines",
    "totals": "totals",
}


def draft(
    items: list[tuple[str, str]], *, invented: int = 0, confidence: float = 0.9
) -> TemplateDraft:
    blocks: dict[str, list[dict[str, Any]]] = {}
    for key, label in items:
        blocks.setdefault(KIND[key.split(".")[0]], []).append(
            {"key": key, "label": label, "on": True}
        )
    for n in range(invented):
        blocks.setdefault("references", []).append(
            {"key": f"bank.account_{n}", "label": f"Account {n}", "on": True}
        )
    return TemplateDraft.model_validate(
        {
            "blocks": [
                {"id": f"b{i}", "kind": kind, "items": its}
                for i, (kind, its) in enumerate(blocks.items(), 1)
            ],
            "confidence": confidence,
        }
    )


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        (draft(GOOD), None),
        (draft(GOOD, confidence=0.6), None),
        (draft(GOOD, confidence=0.59), LOW_CONFIDENCE),
        # 2 of 12 mapped items removed by the checks (16.7 %): stands.
        (draft(GOOD, invented=2), None),
        # 3 of 13 removed (23 %): more than a fifth.
        (draft(GOOD, invented=3), LOW_CONFIDENCE),
        # 2 of 10 exactly 20 %: not more than a fifth.
        (draft(GOOD[:8], invented=2), None),
        # Nothing survives: the only block holds only invented keys.
        (draft([], invented=1), EMPTY_OUTPUT),
    ],
    ids=["good", "at-floor", "below-floor", "17pct", "23pct", "20pct", "no-block"],
)
def test_escalation_rule(output: TemplateDraft, reason: str | None) -> None:
    assert template_draft_reason(SPEC, output) == reason
    # The router's entry point dispatches template drafts to this rule.
    assert decide(SPEC, output) == reason


def test_floor_comes_from_the_spec() -> None:
    strict = SPEC.model_copy(update={"min_confidence": Decimal("0.95")})
    assert decide(strict, draft(GOOD)) == LOW_CONFIDENCE


def test_template_draft_is_an_escalation_schema() -> None:
    assert "template_draft.v1" in ESCALATION_SCHEMAS
    # The ready low-cost route loads; the live route stays on #662's frontier entry.
    cfg = get_router_config()
    assert cfg.task(TASK).escalation is None
    ready = low_cost_config(cfg).task(TASK)
    assert ready.escalation is not None
    assert ready.escalation.tier is ModelTier.FRONTIER
    assert ready.escalation.min_confidence == Decimal("0.6")
    assert ready.cost_ceiling_usd == Decimal("0.10")
