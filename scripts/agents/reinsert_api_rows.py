#!/usr/bin/env python3
"""reinsert_api_rows.py <orig-sha>: re-apply a ticket's hand-written API_PLAN.md rows after a rebase.

Reads the diff of docs/product/API_PLAN.md between <orig-sha> and its merge-base with origin/dev,
keeps only table rows ("| `"), and applies each hunk to the working file: removed rows that still
exist are replaced by the added rows; otherwise the added rows go after the hunk's last context row.
Rows already present are skipped. Generated totals are left to `make api-coverage`.
"""

import subprocess
import sys
from pathlib import Path

P = Path("docs/product/API_PLAN.md")
sha = sys.argv[1]
base = subprocess.check_output(["git", "merge-base", sha, "origin/dev"], text=True).strip()  # noqa: S603, S607
diff = subprocess.check_output(["git", "diff", "-U3", base, sha, "--", str(P)], text=True)  # noqa: S603, S607
diff = diff.splitlines()

hunks, cur = [], None
for ln in diff:
    if ln.startswith("@@"):
        cur = {"ctx": None, "rm": [], "add": []}
        hunks.append(cur)
    elif cur is None or ln.startswith(("---", "+++")):
        continue
    elif ln.startswith("-| `"):
        cur["rm"].append(ln[1:])
    elif ln.startswith("+| `"):
        cur["add"].append(ln[1:])
    elif ln.startswith(" | `") and not cur["add"] and not cur["rm"]:
        cur["ctx"] = ln[1:]

GEN = ("| `main` ", "| `change` ", "| `new` ")
for h in hunks:
    h["rm"] = [r for r in h["rm"] if not r.startswith(GEN)]
    h["add"] = [a for a in h["add"] if not a.startswith(GEN)]

lines = P.read_text().split("\n")
changed = 0
for h in hunks:
    add = [a for a in h["add"] if a not in lines]
    if not add and not h["rm"]:
        continue
    rm = [r for r in h["rm"] if r in lines]
    if rm:
        i = lines.index(rm[0])
        for r in rm:
            lines.remove(r)
        lines[i:i] = add
    elif add:
        if h["ctx"] in lines:
            i = lines.index(h["ctx"]) + 1
            lines[i:i] = add
        else:
            print("NO ANCHOR for:", *add, sep="\n  ")
            continue
    changed += len(add)
    for a in add:
        print("row:", a[:110])
P.write_text("\n".join(lines))
print(f"{changed} row(s) re-inserted")
