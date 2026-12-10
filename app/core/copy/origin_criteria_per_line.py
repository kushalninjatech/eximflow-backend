"""#686 origin criteria per line (ADR 0713 "Draft print and criteria")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.origin_certificates import ORIGIN_CERTIFICATES

ORIGIN_CERTIFICATES["origin_criterion_unknown"] = (
    "Line {line_no}: '{criterion}' isn't an origin criterion of this form. Choose one of:"
    " {allowed}."
)
