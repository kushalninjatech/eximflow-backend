"""Record live `hs_suggest` answers on the golden set (#696). Run by the owner, never in CI:

    LLM_PROVIDER_MODE=live uv run python -m evals.suites.classification.record [--limit N]

Uses the provider keys of the environment (`.env`), the real `ModelRouter` (low-cost primary,
frontier escalation) and `HsSuggestReader`, one item at a time. Writes `recorded/hs_suggest.json`
(answers, escalations, cost; no keys), which `test_recorded_hs_suggestions_meet_the_gate` grades
offline, and prints the metrics line. Costs about USD 0.001 per item on the low-cost primary, more
for escalated items. Re-record after a change to the `hs_suggest` prompt, model or schema.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import get_router_config
from app.clients.llm.factory import build_llm_providers
from app.core import clock
from app.core.config import get_settings
from evals.suites.classification.metrics import load_golden
from evals.suites.classification.runner import NODE, live_router, run_items

RECORDED = Path(__file__).parent / "recorded" / "hs_suggest.json"
TASK = "hs_suggest"


def record(limit: int | None, out: Path) -> int:
    settings = get_settings()
    if settings.llm_provider_mode != "live" or not build_llm_providers(settings):
        print("recording needs LLM_PROVIDER_MODE=live and a provider key", file=sys.stderr)  # noqa: T201
        return 2
    items = load_golden(limit=limit)
    report, records = asyncio.run(run_items(items, live_router()))
    cfg = get_router_config()
    spec = cfg.task(TASK)
    prompt = get_prompt_registry().get(TASK, spec.prompt_version)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "task": TASK,
        "node": NODE,
        "candidates": list(cfg.candidates(TASK)),
        "prompt_version": spec.prompt_version,
        "prompt_hash": prompt.content_hash,
        "recorded_at": clock.now().isoformat(),
        "items": records,
    }
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", "utf-8")
    cost = sum((Decimal(str(r.get("cost_usd") or 0)) for r in records), Decimal(0))
    print(report.summary())  # noqa: T201 - the recorder's output is its report
    print(f"recorded {len(records)} items to {out}: cost USD {cost}")  # noqa: T201
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="only the first N items")
    parser.add_argument("--out", type=Path, default=RECORDED)
    args = parser.parse_args(argv)
    return record(args.limit, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
