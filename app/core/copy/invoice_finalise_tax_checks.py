"""#60 invoice finalise tax checks (ADR 0281 amendment)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PAYMENTS

PAYMENTS.update(
    {
        "invoice_tax_requirements_unmet": (
            "This invoice can't be issued under its tax treatment yet. Fix each problem listed "
            "(the treatment, a registration or the buyer's tax id) and issue it again."
        ),
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
