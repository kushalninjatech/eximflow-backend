"""Resolve merge conflicts left by merging `dev` into a merge-train branch.

Usage: python3 scripts/agents/train_resolve.py <conflicted files...>

A train branch carries the earlier train tickets' original commits; `dev` carries the same content
as squash commits. Appends at the end of shared files then conflict although `dev`'s side is a
prefix of the branch's side. A hunk is resolved to the branch side ("ours") only when `dev`'s side
is empty or contained in it, or the file is API_PLAN.md (statuses are generated: `make api-coverage`
after; since #797 it has no totals and VERIFY.md isn't committed).
Any other hunk is left in place and reported (exit 1): resolve it by hand.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

HUNK = re.compile(r"<<<<<<< [^\n]*\n(.*?)=======\n(.*?)>>>>>>> [^\n]*\n", re.S)
GENERATED = ("API_PLAN.md",)


def resolve(path: Path) -> int:
    unresolved = 0
    generated = path.name in GENERATED

    def pick(m: re.Match[str]) -> str:
        nonlocal unresolved
        ours, theirs = m.group(1), m.group(2)
        if generated or not theirs.strip() or theirs.strip() in ours:
            return ours
        unresolved += 1
        return m.group(0)

    path.write_text(HUNK.sub(pick, path.read_text()))
    return unresolved


def main() -> int:
    bad = sum(resolve(Path(p)) for p in sys.argv[1:])
    print("unresolved hunks:", bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
