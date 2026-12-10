"""#685 REX statements on origin (ADR 0713)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.origin_certificates import ORIGIN_CERTIFICATES

ORIGIN_CERTIFICATES.update(
    {
        "rex_number_required": (
            "Add the company's REX number (company setup) before making a statement on origin."
        ),
        "origin_criterion_required": (
            "Line {line_no} needs its origin criterion: a statement on origin states one for"
            " every line."
        ),
    }
)
