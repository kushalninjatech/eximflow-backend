"""Refund account status on company bank accounts and the packs' payout account rules (#880)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import BaseModel, Field

from app.core.refund_account_constants import RefundAccountStatus
from app.schemas.common import StrictModel


class RefundAccountStatusUpdate(StrictModel):
    """What the person saw on the authority's portal (IN: ICEGATE, PFMS validation)."""

    status: RefundAccountStatus
    # Not after the workspace's today (422 `refund_account_checked_on`).
    checked_on: date | None = None
    note: Annotated[str, Field(max_length=500)] | None = None


class PayoutAccountRuleRead(BaseModel):
    """A programme whose refund is paid only into a registered, validated account."""

    programme_code: str
    programme_name: str
    label: str
    authority: str
    where_to_check: str
    currency: str | None
    sources: list[str]
    accessed_on: date
    verified: bool
    verify: str | None
