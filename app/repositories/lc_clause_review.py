"""Reads and one write for the LC clause review (#200). RLS scopes every query to the workspace.

`facts` reads the order and shipment an LC is reviewed against, as plain `key: value` strings for
the reader's records block (no model objects leave this module). `supersede_job` marks the open
suggestions an earlier review left on the LC superseded, so a re-run replaces them as a whole.
"""

from __future__ import annotations

import builtins
import uuid
from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_suggestion import AISuggestion, AISuggestionStatus
from app.models.orders import PurchaseOrder, SalesOrder
from app.models.shipment import Shipment


def _amount(value: Decimal | None) -> str:
    return "" if value is None else format(value.normalize(), "f")


class LcClauseReviewRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def sales_order_facts(self, order_id: uuid.UUID) -> dict[str, str]:
        so = await self.db.get(SalesOrder, order_id)
        if so is None:
            return {}
        return {
            "order.ref": so.ref,
            "order.currency": so.currency,
            "order.total_amount": _amount(so.total_amount),
            "order.incoterm": " ".join(p for p in (so.incoterm, so.incoterm_place) if p),
            "order.payment_terms": so.payment_terms or "",
            "order.latest_ship_date": so.latest_ship_date.isoformat()
            if so.latest_ship_date
            else "",
        }

    async def purchase_order_facts(self, order_id: uuid.UUID) -> dict[str, str]:
        po = await self.db.get(PurchaseOrder, order_id)
        if po is None:
            return {}
        return {
            "order.ref": po.ref,
            "order.currency": po.currency,
            "order.total_amount": _amount(po.total_amount),
            "order.incoterm": " ".join(p for p in (po.incoterm, po.incoterm_place) if p),
            "order.payment_terms": po.payment_terms or "",
            "order.cargo_ready_date": po.cargo_ready_date.isoformat()
            if po.cargo_ready_date
            else "",
            "order.port_of_loading": po.port_of_loading or "",
            "order.port_of_discharge": po.port_of_discharge or "",
        }

    async def shipment_facts(self, shipment_id: uuid.UUID) -> dict[str, str]:
        sh = await self.db.get(Shipment, shipment_id)
        if sh is None:
            return {}
        return {
            "shipment.ref": sh.ref,
            "shipment.mode": sh.mode,
            "shipment.port_of_loading": sh.pol or "",
            "shipment.port_of_discharge": sh.pod or "",
            "shipment.incoterm": " ".join(p for p in (sh.incoterm, sh.incoterm_place) if p),
            "shipment.etd": sh.etd.date().isoformat() if sh.etd else "",
        }

    async def supersede_job(
        self, *, subject_type: str, subject_id: uuid.UUID, job: str
    ) -> builtins.list[uuid.UUID]:
        stmt = (
            update(AISuggestion)
            .where(
                AISuggestion.subject_type == subject_type,
                AISuggestion.subject_id == subject_id,
                AISuggestion.job == job,
                AISuggestion.status == AISuggestionStatus.OPEN.value,
            )
            .values(status=AISuggestionStatus.SUPERSEDED.value)
            .returning(AISuggestion.id)
        )
        return list((await self.db.execute(stmt)).scalars())
