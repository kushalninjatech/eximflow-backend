"""The steps a desk has finished on a case (ADR 0451).

The plan (`desk_cases.open_items`) is recomputed from Postgres every turn, so a step that is done
simply disappears from it. `done_after` keeps that history: a step in the previous plan and not
in the new one is done as of the turn that dropped it. Pure: the runtime calls it once, where a
turn replaces the plan (`DeskRuntime._append`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.core.desk_constants import MAX_DONE_ITEMS


def _done_at(item: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(item["done_at"]))


def done_after(
    *,
    previous: Sequence[dict[str, Any]],
    current: Sequence[dict[str, Any]],
    done: Sequence[dict[str, Any]],
    at: datetime,
    turn_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """The finished steps after a turn replaced `previous` with `current`.

    Keys in `previous` and not in `current` are prepended as done at `at` by `turn_id`; keys in
    `current` leave `done` (a step that comes back is open again). Returns a new list, the newest
    `MAX_DONE_ITEMS` by `done_at`; the inputs are not changed.
    """
    current_keys = {str(i["key"]) for i in current}
    finished = [
        {**item, "done_at": at.isoformat(), "done_turn_id": str(turn_id)}
        for item in previous
        if str(item["key"]) not in current_keys
    ]
    finished_keys = {str(i["key"]) for i in finished}
    kept = [
        dict(item)
        for item in done
        if str(item["key"]) not in current_keys and str(item["key"]) not in finished_keys
    ]
    # Stable: among steps done at the same time, the order they were in stays.
    merged = sorted([*finished, *kept], key=_done_at, reverse=True)
    return merged[:MAX_DONE_ITEMS]
