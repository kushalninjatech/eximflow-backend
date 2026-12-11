"""#260 commissions payable: what sales representatives have earned, and settling it (ADR 0411).

The word for an AI program never appears here, and neither does the API's role value: a sales
representative reads as one."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

COMMISSION_PAYABLE: Final[dict[str, str]] = {
    "accrued": "Commission earned on invoice {invoice} of order {order}",
    "reversed": "Commission on invoice {invoice} of order {order} taken back",
    "in_settlement": "Commission put on a payment to the sales representative",
    "settled": "Commission settled: the payment to the sales representative was recorded",
    "released": "Commission owed again: the payment to the sales representative was cancelled",
    "settle_note": "Commission settlement of {count} items",
    "accrual_not_found": "We couldn't find one of those commission items.",
    "accrual_not_settleable": (
        "Only commission that is owed can be settled. Some of these items are already on a "
        "payment, settled or taken back."
    ),
    "agent_mismatch": "Settle one sales representative's commission at a time.",
    "currency_mismatch": "Settle commission in one currency at a time.",
    "settlement_not_positive": "These items add up to nothing to pay: choose more items.",
}
COMMISSION_STATUS_LINES: Final[dict[str, str]] = {
    "accrued": "Owed",
    "in_settlement": "On a payment",
    "settled": "Settled",
    "reversed": "Taken back",
}
COMMISSION_PAYABLE_EVENTS: Final[dict[str, str]] = {
    "commission.accrued": "Commission earned",
    "commission.reversed": "Commission taken back",
    "commission.in_settlement": "Commission put on a payment",
    "commission.settled": "Commission settled",
    "commission.released": "Commission owed again",
}
EVENT_LINES.update(COMMISSION_PAYABLE_EVENTS)
SUBJECT_LABELS.update({"commission_accrual": "Commission"})

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
