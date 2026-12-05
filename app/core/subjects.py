"""The subject registry: every kind of record that carries the shared sub-resources (files, tasks,
comments, history, interactions, notifications), with the permission needed to read and to write
its sub-resources (ADR 0075).

Generic endpoints take `subject_type` + `subject_id`. `SubjectAccess` (services) checks the
permission named here, then that the subject exists in the caller's tenant (RLS makes a record of
another workspace indistinguishable from a missing one: both are 404).

Values match the `subject_type` the owning module already writes to `audit_log` and
`domain_events`, so `GET /audit?subject_type=shipment&subject_id=…` and the record's history agree.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.core.permissions import Permission


class SubjectType(StrEnum):
    PARTY = "party"
    PRODUCT = "product"
    REQUIREMENT = "requirement"
    QUOTATION = "quotation"
    SALES_ORDER = "sales_order"
    PURCHASE_ORDER = "purchase_order"
    SHIPMENT = "shipment"
    DOCUMENT = "document"
    LETTER_OF_CREDIT = "letter_of_credit"
    INVOICE = "invoice"
    PAYMENT = "payment"
    MESSAGE_THREAD = "message_thread"
    # A task is itself a record (TSK-02 has comments and files); access follows its own subject.
    TASK = "task"
    # A company registration (IEC, LUT, AD code...): its renewal tasks, certificate files and
    # notes live on it (SET-03, ADR 0078 amendment A1).
    COMPANY_REGISTRATION = "company_registration"
    # Money (ADR 0102, 0104): credit and debit notes, inward remittances (IRMs) and realisation
    # certificates (e-BRCs) carry files, notes and tasks like any record.
    INVOICE_NOTE = "invoice_note"
    INWARD_REMITTANCE = "inward_remittance"
    REALISATION_CERTIFICATE = "realisation_certificate"
    # Customs declarations (shipping bill, bill of entry...) and bills lodged with a bank (C4,
    # ADRs 0098, 0100).
    CUSTOMS_DECLARATION = "customs_declaration"
    BANK_SUBMISSION = "bank_submission"
    # A price list (PRL-02): its notes, files and review tasks live on it (ADR 0083).
    PRICE_LIST = "price_list"
    # Money paid out to a supplier (ADR 0122): the bank's debit advice and notes live on it.
    OUTGOING_PAYMENT = "outgoing_payment"
    # A sample sent to a buyer (ADR 0137): courier receipts, feedback notes, reminder tasks.
    SAMPLE = "sample"
    # Buying and stock (ADRs 0139-0141): a goods receipt (delivery note, photos), a lot (its CoA,
    # expiry tasks) and a supplier bill (the supplier's invoice; finance only).
    GOODS_RECEIPT = "goods_receipt"
    LOT = "lot"
    VENDOR_BILL = "vendor_bill"
    # Product quality (ADRs 0134, 0135): a certificate's renewal tasks and notes; an inspection's
    # reports, photos and comments.
    PRODUCT_CERTIFICATE = "product_certificate"
    INSPECTION = "inspection"
    # --- #236 fx contracts: a forward contract booked with a bank (ADR 0373), finance only.
    FX_CONTRACT = "fx_contract"
    # --- #315 scrips: a duty-credit scrip (ADR 0377): its expiry tasks and notes, finance only.
    SCRIP = "scrip"
    # --- #255 commissions: a commission agreement with a sales representative (ADR 0411).
    COMMISSION_AGREEMENT = "commission_agreement"

    # --- #318 claims: a claim received from a buyer or filed by us (ADR 0378).
    CLAIM = "claim"

    # --- #235 supplier rfqs: a request for quotation sent to suppliers.
    SUPPLIER_RFQ = "supplier_rfq"

    # --- #294 returns: goods the buyer rejected, their credit note and re-import (ADR 0413).
    RETURN = "return"

    # --- #308 cases: a complaint or request from a buyer or supplier.
    CASE = "case"

    # --- #284 guarantees: a bank guarantee or standby LC, issued or received (finance only).
    BANK_GUARANTEE = "bank_guarantee"

    # --- #301 job work: material sent to a job worker and what came back (ADR 0414).
    JOB_WORK_ORDER = "job_work_order"


@dataclass(frozen=True, slots=True)
class SubjectSpec:
    type: SubjectType
    read: Permission
    write: Permission
    # Access is decided by the record this one belongs to (a task by its subject).
    inherits_access: bool = False


SUBJECTS: dict[SubjectType, SubjectSpec] = {
    spec.type: spec
    for spec in (
        SubjectSpec(SubjectType.PARTY, Permission.MASTER_READ, Permission.MASTER_WRITE),
        SubjectSpec(SubjectType.PRODUCT, Permission.MASTER_READ, Permission.MASTER_WRITE),
        SubjectSpec(SubjectType.REQUIREMENT, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.QUOTATION, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.SALES_ORDER, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.PURCHASE_ORDER, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.SHIPMENT, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.DOCUMENT, Permission.TRADE_READ, Permission.DOCUMENTS_WRITE),
        SubjectSpec(SubjectType.LETTER_OF_CREDIT, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.INVOICE, Permission.FINANCE_READ, Permission.FINANCE_WRITE),
        SubjectSpec(SubjectType.PAYMENT, Permission.FINANCE_READ, Permission.FINANCE_WRITE),
        SubjectSpec(SubjectType.MESSAGE_THREAD, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(
            SubjectType.TASK, Permission.TRADE_READ, Permission.TRADE_WRITE, inherits_access=True
        ),
        SubjectSpec(
            SubjectType.COMPANY_REGISTRATION, Permission.TENANT_READ, Permission.SETTINGS_MANAGE
        ),
        SubjectSpec(SubjectType.INVOICE_NOTE, Permission.FINANCE_READ, Permission.FINANCE_WRITE),
        SubjectSpec(
            SubjectType.INWARD_REMITTANCE, Permission.FINANCE_READ, Permission.FINANCE_WRITE
        ),
        SubjectSpec(
            SubjectType.REALISATION_CERTIFICATE, Permission.FINANCE_READ, Permission.FINANCE_WRITE
        ),
        SubjectSpec(SubjectType.CUSTOMS_DECLARATION, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.BANK_SUBMISSION, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.PRICE_LIST, Permission.MASTER_READ, Permission.MASTER_WRITE),
        SubjectSpec(
            SubjectType.OUTGOING_PAYMENT, Permission.FINANCE_READ, Permission.FINANCE_WRITE
        ),
        SubjectSpec(SubjectType.SAMPLE, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.GOODS_RECEIPT, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.LOT, Permission.TRADE_READ, Permission.TRADE_WRITE),
        SubjectSpec(SubjectType.VENDOR_BILL, Permission.FINANCE_READ, Permission.FINANCE_WRITE),
        SubjectSpec(
            SubjectType.PRODUCT_CERTIFICATE, Permission.MASTER_READ, Permission.MASTER_WRITE
        ),
        SubjectSpec(SubjectType.INSPECTION, Permission.TRADE_READ, Permission.TRADE_WRITE),
    )
}

# --- #236 fx contracts
SUBJECTS[SubjectType.FX_CONTRACT] = SubjectSpec(
    SubjectType.FX_CONTRACT, Permission.FINANCE_READ, Permission.FINANCE_WRITE
)
# --- #315 scrips
SUBJECTS[SubjectType.SCRIP] = SubjectSpec(
    SubjectType.SCRIP, Permission.FINANCE_READ, Permission.FINANCE_WRITE
)
# --- #255 commissions: master data (ADR 0411)
SUBJECTS[SubjectType.COMMISSION_AGREEMENT] = SubjectSpec(
    SubjectType.COMMISSION_AGREEMENT, Permission.MASTER_READ, Permission.MASTER_WRITE
)

# --- #318 claims (ADR 0378): trade records; received-claim amounts follow the margin rule.
SUBJECTS[SubjectType.CLAIM] = SubjectSpec(
    SubjectType.CLAIM, Permission.TRADE_READ, Permission.TRADE_WRITE
)

# --- #235 supplier rfqs: trade records.
SUBJECTS[SubjectType.SUPPLIER_RFQ] = SubjectSpec(
    SubjectType.SUPPLIER_RFQ, Permission.TRADE_READ, Permission.TRADE_WRITE
)

# --- #294 returns: trade records (agreeing a credit note also needs finance:write).
SUBJECTS[SubjectType.RETURN] = SubjectSpec(
    SubjectType.RETURN, Permission.TRADE_READ, Permission.TRADE_WRITE
)
# --- end #294


# --- #308 cases: trade records.
SUBJECTS[SubjectType.CASE] = SubjectSpec(
    SubjectType.CASE, Permission.TRADE_READ, Permission.TRADE_WRITE
)

# --- #284 guarantees: finance records.
SUBJECTS[SubjectType.BANK_GUARANTEE] = SubjectSpec(
    SubjectType.BANK_GUARANTEE, Permission.FINANCE_READ, Permission.FINANCE_WRITE
)

# --- #301 job work: trade records.
SUBJECTS[SubjectType.JOB_WORK_ORDER] = SubjectSpec(
    SubjectType.JOB_WORK_ORDER, Permission.TRADE_READ, Permission.TRADE_WRITE
)
# --- end #301

# Records a task can be about (a task on a task is not a thing).
TASK_SUBJECTS = frozenset(SubjectType) - {SubjectType.TASK}


def spec_for(subject_type: SubjectType) -> SubjectSpec:
    return SUBJECTS[subject_type]


def readable_types(permissions: frozenset[Permission] | set[Permission]) -> list[SubjectType]:
    """Subject kinds whose records this role may read (search, lookup, notifications)."""
    return [t for t, s in SUBJECTS.items() if not s.inherits_access and s.read in permissions]
