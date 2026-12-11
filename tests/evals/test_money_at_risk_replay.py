"""The money-at-risk recorded eval (#671), run in the normal suite: `evals/` is outside
`testpaths`, so CI collects the offline gate through this module."""

from __future__ import annotations

from evals.suites.money_at_risk.test_money_at_risk_eval import (  # noqa: F401 - collected here
    test_days_wording_grader,
    test_golden_set_size,
    test_recorded_low_cost_model_meets_the_bars,
    test_recording_matches_current_config,
)
