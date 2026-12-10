"""#747 tally bridge holds

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import TIMER_KIND_LABELS

TIMER_KIND_LABELS.update({"tally.parked_result": "a Tally result saved during a hold"})
