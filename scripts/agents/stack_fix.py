"""Resolve the expected conflicts when stacking pack-ticket branches into a merge train.

Usage (in the worktree with the conflicted merge): uv run python scripts/agents/stack_fix.py CC [CC ...]

- docs/reference/VERIFY.md: take ours, then `make verify-report` regenerates it.
- tests/packs/test_coverage.py: take ours, then set each listed country's EXPECTED row to the value
  computed from THIS branch's code (never hard-code a row for a pack whose ticket isn't here yet).
- docs/reference/verify_register.yaml: two tickets appended at the same spot; keep both, then check
  the YAML still loads.
- anything else: scripts/agents/train_resolve.py (prefix-append hunks), else stop for a person.
Then commits the merge. See docs/agents/LESSONS.md "Stacking branches of different tickets".
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import yaml

HUNK = re.compile(r"<<<<<<< [^\n]*\n(.*?)=======\n(.*?)>>>>>>> [^\n]*\n", re.S)


def sh(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout  # noqa: S603


def coverage_row(code: str) -> str:
    from tests.packs.test_coverage import depths

    return " ".join(depths(code).values())


def main(codes: list[str]) -> int:
    for name in sh("git", "diff", "--name-only", "--diff-filter=U").split():
        path = Path(name)
        if name == "docs/reference/VERIFY.md":
            sh("git", "checkout", "--ours", name)
        elif name == "tests/packs/test_coverage.py":
            sh("git", "checkout", "--ours", name)
            text = path.read_text()
            for code in codes:
                row = coverage_row(code)
                text = re.sub(
                    r'(\n    "' + re.escape(code) + r'": ")[a-z ]+(",)',
                    lambda m, row=row: m[1] + row + m[2],
                    text,
                )
            path.write_text(text)
        elif name == "docs/reference/verify_register.yaml":
            text = HUNK.sub(lambda m: m[1] + m[2], path.read_text())
            yaml.safe_load(text)
<<<<<<< HEAD
            ids = re.findall(r"^  - id: (\S+)", text, re.M)
            dup = sorted({i for i in ids if ids.count(i) > 1})
            if dup:
                print(f"MANUAL: duplicate register ids after keep-both: {dup} (keep dev's copy)")
                return 1
=======
>>>>>>> origin/dev
            path.write_text(text)
        elif subprocess.run(["python3", "scripts/agents/train_resolve.py", name]).returncode:  # noqa: S603, S607
            print(f"MANUAL: {name}")
            return 1
    subprocess.run(["make", "verify-report"], capture_output=True, check=False)  # noqa: S607
    sh("git", "add", "-A", "docs", "tests", "app")
    sh("git", "commit", "-q", "--no-edit")
    print("resolved", sh("git", "rev-parse", "--short", "HEAD").strip())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
