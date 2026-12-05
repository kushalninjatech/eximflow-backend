#!/usr/bin/env python3
"""Token usage per Claude Code subagent, for model trials and cost control.

Reads the subagent transcripts Claude Code writes under
``~/.claude/projects/<project>/**/agent-*.jsonl`` and prints, per subagent:
model, agent type, turns, final context and CUMULATIVE tokens (input +
cache_creation + cache_read + output summed over every API request, each
``requestId`` counted once), plus the ticket number from its first prompt.
Then totals per model per day.

Cumulative tokens are the metric for trials: final context only shows the
last turn, while every turn re-sends (re-reads) the whole context.

By default it scans every project directory whose name starts with the
encoded path of this repo's parent folder (so sessions started in the
workspace folder, this repo and its worktrees all count).

    uv run python scripts/agent_usage.py                 # all subagents
    uv run python scripts/agent_usage.py --since 2026-12-05 --ticket 236
    uv run python scripts/agent_usage.py --projects-dir ~/.claude/projects/<dir>
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

TICKET_RE = re.compile(r"(?:#|issues?/|issue view |ticket )(\d{1,5})\b")
USAGE_KEYS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


@dataclass
class Agent:
    path: Path
    agent_id: str = ""
    agent_type: str = ""
    model: str = ""
    day: str = ""
    ticket: str = ""
    requests: dict[str, dict[str, int]] = field(default_factory=dict)
    last_request: str = ""

    @property
    def turns(self) -> int:
        return len(self.requests)

    def total(self, key: str | None = None) -> int:
        keys = (key,) if key else USAGE_KEYS
        return sum(u.get(k, 0) for u in self.requests.values() for k in keys)

    @property
    def final_context(self) -> int:
        u = self.requests.get(self.last_request, {})
        return sum(u.get(k, 0) for k in USAGE_KEYS)


def default_projects_glob() -> tuple[Path, str]:
    root = Path(__file__).resolve().parents[1]
    encoded = re.sub(r"[^A-Za-z0-9]", "-", str(root.parent))
    return Path.home() / ".claude" / "projects", encoded + "*"


def first_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def iter_lines(path: Path) -> Iterator[dict[str, object]]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def parse(path: Path) -> Agent:
    agent = Agent(path=path)
    meta = path.with_suffix(".meta.json")
    if meta.exists():
        with contextlib.suppress(json.JSONDecodeError, OSError):
            agent.agent_type = str(json.loads(meta.read_text()).get("agentType", ""))
    for rec in iter_lines(path):
        agent.agent_id = agent.agent_id or str(rec.get("agentId", ""))
        msg = rec.get("message")
        if not isinstance(msg, dict):
            continue
        if rec.get("type") == "user" and not agent.ticket and not rec.get("isMeta"):
            m = TICKET_RE.search(first_text(msg.get("content")))
            agent.ticket = m.group(1) if m else "-"
        if rec.get("type") != "assistant":
            continue
        usage = msg.get("usage")
        req = str(rec.get("requestId") or rec.get("uuid"))
        if not isinstance(usage, dict) or str(msg.get("model", "")).startswith("<"):
            continue
        agent.agent_type = agent.agent_type or str(rec.get("attributionAgent", ""))
        agent.model = str(msg.get("model", agent.model))
        agent.day = agent.day or str(rec.get("timestamp", ""))[:10]
        # A request is logged once per content block with the same usage; keep the last.
        agent.requests[req] = {k: int(usage.get(k) or 0) for k in USAGE_KEYS}
        agent.last_request = req
    return agent


def fmt(n: int) -> str:
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.0f}k"


def main() -> None:
    base, pattern = default_projects_glob()
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--projects-dir", type=Path, help="one project dir (default: this workspace's dirs)"
    )
    ap.add_argument("--since", help="YYYY-MM-DD, keep agents that started on/after this day")
    ap.add_argument("--ticket", help="only agents whose first prompt names this ticket")
    ap.add_argument("--model", help="substring filter, e.g. sonnet")
    ap.add_argument("--totals-only", action="store_true")
    args = ap.parse_args()

    dirs = [args.projects_dir.expanduser()] if args.projects_dir else sorted(base.glob(pattern))
    agents = [parse(p) for d in dirs for p in d.glob("**/agent-*.jsonl")]
    agents = [
        a
        for a in agents
        if a.turns
        and (not args.since or a.day >= args.since)
        and (not args.ticket or a.ticket == args.ticket)
        and (not args.model or args.model in a.model)
    ]
    agents.sort(key=lambda a: (a.day, a.total()))

    if not args.totals_only:
        print(
            f"{'day':10} {'agent':17} {'type':16} {'model':18} {'tkt':>5} {'turns':>5} "
            f"{'final ctx':>9} {'cum total':>9} {'cache rd':>9} {'cache wr':>9} {'output':>8}"
        )
        for a in agents:
            print(
                f"{a.day:10} {a.agent_id[:17]:17} {a.agent_type[:16]:16} {a.model[:18]:18} {a.ticket:>5} "
                f"{a.turns:>5} {fmt(a.final_context):>9} {fmt(a.total()):>9} "
                f"{fmt(a.total('cache_read_input_tokens')):>9} "
                f"{fmt(a.total('cache_creation_input_tokens')):>9} {fmt(a.total('output_tokens')):>8}"
            )
        print()

    per: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for a in agents:
        row = per[(a.day, a.model)]
        row[0] += 1
        row[1] += a.turns
        row[2] += a.total()
        row[3] += a.total("output_tokens")
    print(f"{'day':10} {'model':20} {'agents':>6} {'turns':>6} {'cum total':>10} {'output':>8}")
    for (day, model), (n, turns, total, out) in sorted(per.items()):
        print(f"{day:10} {model[:20]:20} {n:>6} {turns:>6} {fmt(total):>10} {fmt(out):>8}")


if __name__ == "__main__":
    main()
