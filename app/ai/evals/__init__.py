"""Eval gates and results (plan `docs/plans/AI-agentic.md` §7, `docs/plans/AG1-evals-v2.md`).

Pure schemas shared by the eval harness (`evals/`, which writes them) and the code that decides
whether an AI job may be switched on for a customer (which reads them):

- `gates`: `evals/gates.yaml`, the thresholds per job and suite;
- `results`: `evals/results/latest.json`, what the latest nightly run measured;
- `evaluate`: the two joined into a verdict per job (`met`, `not_met`, `not_run`).

Nothing here runs a model, reads the network or touches the database.
"""
