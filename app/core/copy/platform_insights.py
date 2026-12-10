"""#708 platform insights (ADR 0703)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.platform_operators import OPS

OPS["insights_range"] = "Choose a date range of at most {days} days, with the start before the end."
OPS["insights_workspace_not_found"] = "No such workspace."
