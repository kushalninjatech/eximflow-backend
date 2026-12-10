"""#46 compliance calendar (CMP-01)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

COMPLIANCE: Final[dict[str, str]] = {
    "registration_renewal": "Registration renewal",
    "certificate_expiry": "Certificate expiry",
    "claim_deadline": "Incentive claim deadline",
    "realisation_deadline": "Export proceeds deadline",
    "licence_expiry": "Licence expiry",
    "eo_due": "Export obligation due",
    "scrip_expiry": "Scrip expiry",
    "calendar_range_invalid": "The calendar can't start after the day it ends.",
    "calendar_range_too_long": "Choose a range of at most {max_days} days.",
    "registration_title": "{type} {number} expires",
    "certificate_title": "{certificate} for {product} expires",
    "kyc_title": "{kind} of {party} expires",
    "claim_title": "{programme} claim {reference} is due",
    "claim_title_no_reference": "{programme} claim is due",
    "realisation_title": "Proceeds of invoice {invoice} are due",
    "realisation_title_no_invoice": "Export proceeds are due",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
