"""Finish a `git merge origin/dev` on a train branch when the conflicts are append-type.

Usage (inside the worktree, with the merge stopped on conflicts):
    python3 keep_both_merge.py

- Python/YAML/other text files: every conflict hunk becomes ours + theirs (both blocks kept).
- docs/product/API_PLAN.md: take ours, then re-insert each plan row that exists on origin/dev
  but not on our side, right after the row that precedes it on dev (rows are never dropped).
- docs/reference/VERIFY.md: take ours (regenerate with `make verify-report` afterwards).
Prints what it did; exits 1 if a conflict marker remains anywhere.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HUNK = re.compile(r"<<<<<<< [^\n]*\n(.*?)=======\n(.*?)>>>>>>> [^\n]*\n", re.S)


def git(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def plan_rows(text: str) -> list[str]:
    return [line for line in text.split("\n") if line.startswith("| `")]


def fix_api_plan(path: Path) -> None:
    git("checkout", "--ours", str(path))
    ours = path.read_text().split("\n")
    # Restore from the side being merged in (MERGE_HEAD), falling back to origin/dev.
    other = "MERGE_HEAD"
    if subprocess.run(
        ["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"],  # noqa: S607
        capture_output=True,
        check=False,
    ).returncode:
        other = "origin/dev"
    dev = git("show", f"{other}:{path}").split("\n")

    def key(line: str) -> str | None:
        # A plan row's identity is its route cell; status/totals cells are generated. Rows whose
        # first cell has no route (the totals table: `main`, `change`, ...) are never restored.
        if not line.startswith("| `"):
            return None
        first = line.split("|")[1].strip()
        return first if "/" in first else None

    have = {key(line) for line in ours} - {None}
    added = 0
    for i, line in enumerate(dev):
        k = key(line)
        if k is None or k in have:
            continue
        anchor = next(
            (dev[j] for j in range(i - 1, -1, -1) if key(dev[j]) in have and dev[j] in ours), None
        )
        at = ours.index(anchor) + 1 if anchor is not None else len(ours)
        ours.insert(at, line)
        have.add(k)
        added += 1
    path.write_text("\n".join(ours))
    print(f"{path}: ours + {added} dev rows restored")


def main() -> int:
    files = [f for f in git("diff", "--name-only", "--diff-filter=U").split("\n") if f]
    for f in files:
        p = Path(f)
        if p.name == "API_PLAN.md":
            fix_api_plan(p)
        elif p.name == "VERIFY.md":
            git("checkout", "--ours", f)
            print(f"{f}: ours (regenerate)")
        else:
            text = p.read_text()
            n = len(HUNK.findall(text))

            def pick(m: re.Match[str]) -> str:
                ours, theirs = m.group(1), m.group(2)
                if not theirs.strip() or theirs.strip() in ours:
                    return ours
                if not ours.strip() or ours.strip() in theirs:
                    return theirs
                return ours + "\n\n" + theirs

            p.write_text(HUNK.sub(pick, text))
            print(f"{f}: {n} hunk(s) kept both")
    left = [f for f in files if "<<<<<<< " in Path(f).read_text()]
    if left:
        print("markers remain:", left)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
