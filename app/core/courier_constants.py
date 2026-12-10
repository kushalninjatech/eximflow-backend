"""Courier dispatches of original documents (ADR 0357, DOC-11): the couriers, the statuses and the
static tracking-link templates. A link is built from the AWB with `str.format`; nothing calls a
courier (no live tracking, no booking)."""

from __future__ import annotations

from enum import StrEnum
from typing import Final
from urllib.parse import quote


class Courier(StrEnum):
    DHL = "dhl"
    FEDEX = "fedex"
    UPS = "ups"
    ARAMEX = "aramex"
    TNT = "tnt"
    BLUEDART = "bluedart"
    OTHER = "other"


class DispatchStatus(StrEnum):
    """prepared -> sent -> delivered | returned. Nothing goes back."""

    PREPARED = "prepared"
    SENT = "sent"
    DELIVERED = "delivered"
    RETURNED = "returned"


# The statuses one may move to from each status; the same status is not a move.
TRANSITIONS: Final[dict[DispatchStatus, frozenset[DispatchStatus]]] = {
    DispatchStatus.PREPARED: frozenset({DispatchStatus.SENT}),
    DispatchStatus.SENT: frozenset({DispatchStatus.DELIVERED, DispatchStatus.RETURNED}),
    DispatchStatus.DELIVERED: frozenset(),
    DispatchStatus.RETURNED: frozenset(),
}

# Public tracking pages, `{awb}` replaced by the URL-quoted air waybill / consignment number. Each
# is the courier's own public tracking page as we know it, not yet checked against the courier's
# site (register entries COURIER-TRACKING-*); a courier whose format can't be confirmed gets None
# and no link.
TRACKING_URL_TEMPLATES: Final[dict[Courier, str | None]] = {
    # TODO(verify): DHL Express tracking page URL and its parameter name
    Courier.DHL: (
        "https://www.dhl.com/global-en/home/tracking/tracking-express.html"
        "?submit=1&tracking-id={awb}"
    ),
    # TODO(verify): FedEx tracking page URL and its parameter name
    Courier.FEDEX: "https://www.fedex.com/fedextrack/?trknbr={awb}",
    # TODO(verify): UPS tracking page URL and its parameter name
    Courier.UPS: "https://www.ups.com/track?tracknum={awb}",
    # TODO(verify): Aramex tracking page URL and its parameter name
    Courier.ARAMEX: "https://www.aramex.com/track/results?ShipmentNumber={awb}",
    # TODO(verify): TNT tracking page URL (TNT Express is part of FedEx) and its parameters
    Courier.TNT: (
        "https://www.tnt.com/express/en_gb/site/shipping-tools/tracking.html"
        "?searchType=con&cons={awb}"
    ),
    # TODO(verify): Blue Dart tracking page URL and its parameter names
    Courier.BLUEDART: "https://www.bluedart.com/tracking?trackFor=0&trackNo={awb}",
    Courier.OTHER: None,
}

MAX_CONTENT_ROWS: Final = 40
MAX_COUNT: Final = 99


def tracking_url(courier: str, awb: str) -> str | None:
    """The courier's public tracking link for `awb`, or None (other couriers, no template)."""
    template = TRACKING_URL_TEMPLATES.get(Courier(courier))
    return template.format(awb=quote(awb, safe="")) if template else None
