"""Which data paths of a generated document's `master` block differ from master data today
(ADR 0711). Pure: both inputs are `master` JSON dicts; the paths use the data editor's format
(`app/services/compose/overrides.py` `PATH`): dotted, list indexes as segments."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.core.compose_constants import MAX_CHANGED_FIELDS

ROOT = "master"


def _same(before: Any, after: Any) -> bool:
    """Equal values; a bool is never a number (JSON has one number type, so 1 equals 1.0)."""
    if isinstance(before, bool) or isinstance(after, bool):
        return type(before) is type(after) and before == after
    return bool(before == after)


def _walk(before: Any, after: Any, path: str, out: set[str], ignore: frozenset[str]) -> None:
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        for key in set(before) | set(after):
            if path == ROOT and key in ignore:
                continue
            _walk(before.get(key), after.get(key), f"{path}.{key}", out, ignore)
        return
    if isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            out.add(path)
            return
        for index, (b, a) in enumerate(zip(before, after, strict=True)):
            _walk(b, a, f"{path}.{index}", out, ignore)
        return
    if not _same(before, after):
        out.add(path)


def changed_paths(
    before: Mapping[str, Any], after: Mapping[str, Any], *, ignore: Iterable[str]
) -> list[str]:
    """The `master.`-prefixed paths that differ, sorted, unique, at most `MAX_CHANGED_FIELDS`.

    A list whose length differs is reported as the list itself. `ignore` names top-level keys
    of `master` that are never compared."""
    out: set[str] = set()
    _walk(before, after, ROOT, out, frozenset(ignore))
    return sorted(out)[:MAX_CHANGED_FIELDS]
