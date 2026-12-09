"""Records without a legal entity that are scoped through what they link to (ADR 0130 §3, #618).

A document, message thread (and so its messages) or freight quote is visible to a member limited
to some entities only when every record it links to is in those entities; unlinked rows stay
visible. Parties are workspace-wide (ADR 0130 §2), so a link to a party never hides a row.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, and_

from app.db.entities import linked_in_scope, register_linked_scope
from app.models.document import Document
from app.models.freight import FreightQuote
from app.models.message import MessageThread
from app.models.orders import PurchaseOrder, Quotation, SalesOrder
from app.models.shipment import Shipment


def _document(cls: Any, allowed: tuple[uuid.UUID, ...]) -> ColumnElement[bool]:
    return and_(
        *linked_in_scope(
            allowed,
            (cls.shipment_id, Shipment),
            (cls.sales_order_id, SalesOrder),
            (cls.purchase_order_id, PurchaseOrder),
            (cls.quotation_id, Quotation),
        )
    )


def _thread(cls: Any, allowed: tuple[uuid.UUID, ...]) -> ColumnElement[bool]:
    return and_(*linked_in_scope(allowed, (cls.shipment_id, Shipment), (cls.order_id, SalesOrder)))


def _freight_quote(cls: Any, allowed: tuple[uuid.UUID, ...]) -> ColumnElement[bool]:
    return and_(*linked_in_scope(allowed, (cls.shipment_id, Shipment)))


register_linked_scope(Document, _document)
register_linked_scope(MessageThread, _thread)
register_linked_scope(FreightQuote, _freight_quote)
