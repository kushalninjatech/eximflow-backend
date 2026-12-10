"""Records without a legal entity that are scoped through what they link to (ADR 0130 §3, #618).

A document, message thread (its messages and attachments follow it), freight quote or sent message
is visible to a member limited to some entities only when every record it links to is in those
entities; unlinked rows stay visible. Parties are workspace-wide (ADR 0130 §2), so a link to a
party never hides a row.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, and_, or_, select

from app.db.entities import linked_in_scope, register_linked_scope
from app.models.bank_guarantee import BankGuarantee
from app.models.bank_submission import BankSubmission
from app.models.buying import GoodsReceipt, Lot, VendorBill
from app.models.case import Case
from app.models.company import CompanyRegistration
from app.models.customs import CustomsDeclaration
from app.models.document import Document
from app.models.freight import FreightQuote
from app.models.job_work import JobWorkOrder
from app.models.letter_of_credit import LetterOfCredit
from app.models.message import Message, MessageAttachment, MessageThread
from app.models.messaging import OutboundMessage
from app.models.money import OutgoingPayment
from app.models.orders import PurchaseOrder, Quotation, Requirement, SalesOrder
from app.models.payments import Invoice, InvoiceNote, InwardRemittance, PaymentReceived
from app.models.sample import Sample
from app.models.shipment import Shipment
from app.models.supplier_rfq import SupplierRfq
from app.models.trade_return import TradeReturn

# `subject_type` values (app.core.subjects.SubjectType) whose record carries an entity: a sent
# message on one of them follows that record's entity. Kept in step with the subject registry by
# tests/db/test_entity_links.py.
ENTITY_SUBJECTS: dict[str, type[Any]] = {
    "requirement": Requirement,
    "quotation": Quotation,
    "sales_order": SalesOrder,
    "purchase_order": PurchaseOrder,
    "shipment": Shipment,
    "letter_of_credit": LetterOfCredit,
    "invoice": Invoice,
    "payment": PaymentReceived,
    "company_registration": CompanyRegistration,
    "invoice_note": InvoiceNote,
    "inward_remittance": InwardRemittance,
    "customs_declaration": CustomsDeclaration,
    "bank_submission": BankSubmission,
    "outgoing_payment": OutgoingPayment,
    "sample": Sample,
    "goods_receipt": GoodsReceipt,
    "lot": Lot,
    "vendor_bill": VendorBill,
    "supplier_rfq": SupplierRfq,
    "case": Case,
    "bank_guarantee": BankGuarantee,
    "return": TradeReturn,
    "job_work_order": JobWorkOrder,
}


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


def _visible_threads(allowed: tuple[uuid.UUID, ...]) -> Any:
    return select(MessageThread.id).where(_thread(MessageThread, allowed))


def _in_thread(cls: Any, allowed: tuple[uuid.UUID, ...]) -> ColumnElement[bool]:
    """Messages and their attachments follow their thread."""
    column: ColumnElement[uuid.UUID] = cls.thread_id
    return column.in_(_visible_threads(allowed))


def _outbound(cls: Any, allowed: tuple[uuid.UUID, ...]) -> ColumnElement[bool]:
    """A sent message: its thread (if any) and the record it was sent from (if that record has an
    entity, or is a document or thread) must be in scope; one sent from a party stays visible."""
    subject = [
        and_(
            cls.subject_type == kind,
            cls.subject_id.in_(select(model.id).where(model.entity_id.in_(allowed))),
        )
        for kind, model in ENTITY_SUBJECTS.items()
    ]
    subject.append(
        and_(
            cls.subject_type == "document",
            cls.subject_id.in_(select(Document.id).where(_document(Document, allowed))),
        )
    )
    subject.append(
        and_(cls.subject_type == "message_thread", cls.subject_id.in_(_visible_threads(allowed)))
    )
    scoped_kinds = [*ENTITY_SUBJECTS, "document", "message_thread"]
    return and_(
        or_(cls.thread_id.is_(None), cls.thread_id.in_(_visible_threads(allowed))),
        or_(cls.subject_type.not_in(scoped_kinds), *subject),
    )


register_linked_scope(Document, _document)
register_linked_scope(MessageThread, _thread)
register_linked_scope(FreightQuote, _freight_quote)
register_linked_scope(Message, _in_thread)
register_linked_scope(MessageAttachment, _in_thread)
register_linked_scope(OutboundMessage, _outbound)


# --- #631 approvals: an approval about another entity's record is hidden; one that belongs to no
# entity (rules, memory, settings) stays visible to every member.
from app.models.approval import Approval  # noqa: E402


def _approval(cls: Any, allowed: tuple[uuid.UUID, ...]) -> ColumnElement[bool]:
    column: ColumnElement[uuid.UUID | None] = cls.entity_id
    return or_(column.is_(None), column.in_(allowed))


register_linked_scope(Approval, _approval)
# --- end #631
