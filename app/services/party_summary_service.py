"""One party at a glance across modules (PTY-03a, PTY-03g/h; ADR 0078): open quotations and
orders, shipments in transit, receivables and the last message exchanged. Money is shown only to
people who may see it (finance:read)."""

from __future__ import annotations

import uuid

from app.core import clock
from app.core.access_constants import BankVerificationStatus
from app.core.exceptions import NotFoundError
from app.repositories.party import PartyRepository
from app.repositories.party_bank import PartyBankAccountRepository
from app.repositories.party_summary import MoneyByCurrency, PartySummaryRepository
from app.schemas.party import MoneyTotal, PartySummary


def _totals(rows: list[MoneyByCurrency]) -> list[MoneyTotal]:
    return [
        MoneyTotal(
            currency=r.currency, count=r.count, amount=r.amount, overdue_amount=r.overdue_amount
        )
        for r in rows
    ]


class PartySummaryService:
    def __init__(
        self,
        parties: PartyRepository,
        figures: PartySummaryRepository,
        bank_accounts: PartyBankAccountRepository,
        *,
        money_visible: bool,
    ) -> None:
        self._parties = parties
        self._figures = figures
        self._bank_accounts = bank_accounts
        self._money_visible = money_visible

    async def summary(self, party_id: uuid.UUID) -> PartySummary:
        # Archived parties stay readable (ADR 0074 §4).
        if await self._parties.get(party_id) is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        f = await self._figures.figures(party_id, today=clock.now().date())
        accounts = await self._bank_accounts.for_party(party_id)
        return PartySummary(
            party_id=party_id,
            open_quotations=f.open_quotations,
            open_sales_orders=f.open_sales_orders,
            open_sales_order_value=_totals(f.open_sales_order_value) if self._money_visible else [],
            open_purchase_orders=f.open_purchase_orders,
            active_shipments=f.active_shipments,
            shipments_in_transit=f.shipments_in_transit,
            receivables=_totals(f.receivables) if self._money_visible else [],
            receivables_visible=self._money_visible,
            open_invoices=f.open_invoices,
            overdue_invoices=f.overdue_invoices,
            last_contact_at=f.last_contact_at,
            bank_accounts=len(accounts),
            unverified_bank_accounts=sum(
                1
                for a in accounts
                if a.verification_status != BankVerificationStatus.VERIFIED.value
            ),
        )
