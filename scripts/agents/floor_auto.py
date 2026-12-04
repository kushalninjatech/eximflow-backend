"""Raise tests/packs/pack_baseline.py ROW_FLOOR[code] to the pack's computed tier rows (never lowers).

Usage (orchestrator, on a pack ticket's branch): uv run python scripts/agents/floor_auto.py CC ISSUE
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from app.packs.coverage import Depth
from app.packs.registry import get_pack
from app.services.country_pack_service import tier_of
from tests.packs.pack_baseline import ROW_FLOOR

ORDER = {Depth.BASIC: 0, Depth.STANDARD: 1, Depth.DEEP: 2}


def main(code: str, issue: str) -> int:
    floor = ROW_FLOOR.get(code, {})
    rise = {
        r.row.name: ("D" if r.depth is Depth.DEEP else "S")
        for r in tier_of(get_pack(code)).rows
        if ORDER[r.depth] > ORDER[floor.get(r.row, Depth.BASIC)]
    }
    if not rise:
        print(code, "floor already current")
        return 0
    path = Path("tests/packs/pack_baseline.py")
    text = path.read_text()
    m = re.search(r'\n    "' + re.escape(code) + r'": \{\n(.*?)\n    \},\n', text, re.S)
    if m is None:
        print(f"{code} has no ROW_FLOOR entry: add one by hand")
        return 1
    body, add = m[1], []
    for row, depth in rise.items():
        if re.search(rf"TierRow\.{row}: [DS]\b", body):
            body = re.sub(rf"(TierRow\.{row}: )[DS]\b", r"\g<1>" + depth, body)
        else:
            add.append(f"TierRow.{row}: {depth},")
    if add:
        body += "\n        " + " ".join(add) + "  # #" + issue
    path.write_text(text[: m.start(1)] + body + text[m.end(1) :])
    print(code, "raised", rise)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
