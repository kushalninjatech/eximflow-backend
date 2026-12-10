"""#668 alert kinds

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.alerts_feed import ALERT_FEED

ALERT_FEED.update(
    {
        "ebrc_missing": {
            "title": "Realisation certificate missing for {ref}",
            "message": "{amount} realised on {date} · no certificate filed yet",
        },
        "lc_shipment_date_near": {
            "title": "LC {lc} must ship by {date}",
            "message": "Nothing shipped yet · {when}",
        },
        "lc_presentation_closing": {
            "title": "Present documents under LC {lc} by {date}",
            "message": "Shipped on board {shipped} · {period}-day window · {when}",
        },
        "lc_amendment_pending": {
            "title": "LC {lc} amendment {number} needs your decision",
            "message": "Received {arrived} · accept or reject it",
        },
        "forward_cover_maturing": {
            "title": "Forward {ref} matures on {date}",
            "message": "{amount} still unused · {when}",
        },
        "incentive_not_credited": {
            "title": "{programme} for {shipment}: {amount} not credited",
            "message": "{state}",
        },
    }
)
