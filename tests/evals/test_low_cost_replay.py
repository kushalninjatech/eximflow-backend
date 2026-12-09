"""The low-cost vision replay gate, run in the normal suite (#615).

`evals/` is outside `testpaths`, so CI collects the gate through this module. It skips while
`form_draft_vision` has no `escalation` block (not switched to the low-cost tier) and, once it has
one, fails unless a recording bound to today's model, prompt and samples meets the `form_drafts`
bars of `evals/gates.yaml`.
"""

from __future__ import annotations

import pytest

from app.ai.router.config import get_router_config
from evals.suites.low_cost.test_low_cost_replay import (  # noqa: F401 - collected here
    test_recorded_low_cost_vision_meets_form_drafts_bars,
    test_recording_matches_current_config,
)

pytestmark = pytest.mark.skipif(
    get_router_config().task("form_draft_vision").escalation is None,
    reason="form_draft_vision is not switched to the low-cost tier (see ADR 0013 Amendment 2)",
)
