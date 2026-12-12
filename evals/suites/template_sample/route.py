"""The low-cost route `template_from_sample` takes once its recording passes the gate (#683).

ADR 0013 Amendment 2: the cheapest model that passes the eval gate, frontier on escalation. The
route is ready but off: `tasks.yaml` keeps #662's frontier entry and carries this route, commented
out, in its `# --- #683` block (a test keeps the two equal). The record script records this
route's primary alone, so the recording can be made before the switch; switching on is replacing
#662's entry with the commented one.
"""

from __future__ import annotations

from typing import Any, Final

from app.ai.router.config import RouterConfig, TaskSpec

TASK: Final = "template_from_sample"

LOW_COST_ROUTE: Final[dict[str, Any]] = {
    "tier": "fast",
    "primary": "gemini-3.5-flash-lite",
    "fallbacks": ["gpt-6-luna", "claude-haiku-5-5"],
    "feature": "form_drafts",
    "mode": "structured",
    "prompt_version": "v1",
    "output_schema": "template_draft.v1",
    "effort": "medium",
    "max_tokens": 8192,
    "timeout_s": 180,
    "second_opinion": False,
    "cost_ceiling_usd": "0.10",
    "allow_bank_details": False,
    "escalation": {
        "tier": "frontier",
        "cost_ceiling_usd": "2.00",
        "min_confidence": "0.6",
        "max_weak": 0,
        "required": [],
    },
}


def low_cost_config(cfg: RouterConfig) -> RouterConfig:
    """`cfg` with `template_from_sample` on the low-cost route, validated like `tasks.yaml`."""
    data = cfg.model_dump(mode="json")
    data["tasks"][TASK] = LOW_COST_ROUTE
    return RouterConfig.model_validate(data)


def low_cost_spec(cfg: RouterConfig) -> TaskSpec:
    return low_cost_config(cfg).task(TASK)
