"""The onboarding import replay gate, run in the normal suite (#691).

`evals/` is outside `testpaths`, so CI collects the gate through this module: the committed
recordings must be bound to today's model, prompt and samples and meet the `onboarding_import`
bars of `evals/gates.yaml`.
"""

from __future__ import annotations

from evals.suites.onboarding.test_onboarding_replay import (  # noqa: F401 - collected here
    test_recorded_onboarding_reading_meets_bars,
    test_recordings_match_current_config,
)
