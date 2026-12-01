"""Structured diffs of a person's edits to an AI draft (BUILD_PROMPT §10, §11.3). Pure.

{"body": {"from": "...", "to": "...", "ops": [{"op": "replace", "from": "Friday", "to": "Monday"}]}}
The word-level `ops` are what the learning loop clusters ("they always change X to Y").
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from difflib import SequenceMatcher
from typing import Any

_TOKENS = re.compile(r"\S+|\s+")


def word_ops(before: str, after: str) -> list[dict[str, str]]:
    a, b = _TOKENS.findall(before), _TOKENS.findall(after)
    ops: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        ops.append({"op": tag, "from": "".join(a[i1:i2]), "to": "".join(b[j1:j2])})
    return ops


def edit_diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """Changed fields only; an empty dict means nothing changed."""
    out: dict[str, Any] = {}
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        entry: dict[str, Any] = {"from": old, "to": new}
        if isinstance(old, str) and isinstance(new, str):
            entry["ops"] = word_ops(old, new)
        out[key] = entry
    return out
