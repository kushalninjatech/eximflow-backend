"""The documentation desk's snapshot: one read per source, every fact typed with provenance
(ADR 0210 §4.2 step 1, ADR 0456 "Documentation desk (#80)").

Sources, each through its repository on the turn's (or the Next steps request's) transaction:
the shipment and its current booking; the required documents (`shipment_doc_requirements`); the
shipment's transport documents; open document-check findings (`discrepancies`); the letter of
credit, the documents it asks for and the drawings under it; the current documents; the
shipment's invoices and whether this desk already handed each to Collections; the master-data
contacts of the forwarder, carrier, supplier and bank.

Facts are flat keys (`req.<code>.due_at`, `finding.<n>.field` ...); per-record lists are capped
here, oldest first, so the plan stays inside the selector's limits (`MAX_ITEMS`,
`MAX_CANDIDATES`). A finding's value read off a document from outside the company is
`ai_untrusted_input` (codes only; a value that isn't a code is left out); the check engine's
output and our records' values are trusted.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime

from app.ai.desks.base import CaseRef, DeskScope
from app.ai.desks.snapshot import CODE, Fact, RecordVersion, Snapshot, fact
from app.core.constants import TradeDirection
from app.core.desk_constants import HANDOFF_EVENT, DeskKey, Provenance
from app.core.document_constants import DocumentStatus
from app.core.payment_constants import InvoiceStatus
from app.core.rules_constants import DiscrepancyStatus, RequirementKind
from app.core.shipment_constants import RequiredDocStatus
from app.core.subjects import SubjectType
from app.models.letter_of_credit import LetterOfCredit
from app.models.payments import Invoice
from app.models.shipment import Shipment
from app.models.shipment_execution import TransportDocument
from app.repositories.activity import EventRepository
from app.repositories.check import DiscrepancyRepository
from app.repositories.document import DocumentRepository
from app.repositories.letter_of_credit import (
    LCRequiredDocumentRepository,
    LCTradeRepository,
    LetterOfCreditRepository,
)
from app.repositories.party import ContactRepository
from app.repositories.payments import InvoiceFilters, InvoiceRepository
from app.repositories.shipment import BookingRepository, ShipmentRepository
from app.repositories.shipment_execution import TransportDocumentRepository
from app.repositories.shipment_requirement import ShipmentDocRequirementRepository

# Caps per record list (oldest first): 16 documents, 8 findings, 5 invoices keep a turn at most
# 33 items and 50 candidates (ADR 0456 "Documentation desk (#80)").
MAX_REQUIREMENTS = 16
MAX_FINDINGS = 8
MAX_INVOICES = 5
MAX_BANK_SET = 20
# Invoices read per page (all are read; the oldest not yet handed over come first).
INVOICE_PAGE = 200
# Finding sources that are our own records; any other source is a document read from outside.
OUR_RECORDS = frozenset({"MASTER", "BOOKING", "LC", "PRESENTATION", "EXPORT_DECL"})

TRANSPORT_CODES = frozenset({"BL", "BL_DRAFT", "SWB", "AWB", "CMR", "CIM"})
FINAL_DOCUMENT = frozenset(
    {
        DocumentStatus.APPROVED.value,
        DocumentStatus.ISSUED.value,
        DocumentStatus.SUBMITTED.value,
        DocumentStatus.ACCEPTED.value,
    }
)
ISSUED_TRANSPORT = frozenset({"issued", "released"})
HANDOFF_TARGET = DeskKey.COLLECTIONS.value

P = Provenance


def code_key(code: str) -> str:
    """A document type code as a fact-key segment (`COO_PREF` -> `coo_pref`)."""
    return "".join(ch if ch.isalnum() else "_" for ch in code.lower())[:32] or "x"


def coded(value: object) -> str | None:
    """A value read from a document, kept only when it is a short code (no prose)."""
    if value is None:
        return None
    text = str(value).strip()
    return text if CODE.fullmatch(text) else None


async def _party(
    scope: DeskScope,
    facts: dict[str, Fact],
    role: str,
    party_id: uuid.UUID | None,
    names: dict[uuid.UUID, str],
) -> None:
    """`party.<role>.id/name/contact`: the party and its first contact with an email address
    (primary first), from master data."""
    if party_id is None:
        return
    source = f"party:{party_id}"
    contact: str | None = None
    for c in await scope.repo(ContactRepository).for_party(party_id):
        if c.email:
            contact = str(c.id)
            break
    facts[f"party.{role}.id"] = fact(str(party_id), P.MASTER_DATA, source)
    facts[f"party.{role}.name"] = fact(names.get(party_id, "")[:300] or None, P.MASTER_DATA, source)
    facts[f"party.{role}.contact"] = fact(contact, P.MASTER_DATA, source)


def _primary_transport(docs: Sequence[TransportDocument]) -> TransportDocument | None:
    """The shipment's transport document the desk follows: the newest recorded."""
    return docs[-1] if docs else None


async def read_snapshot(scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
    shipment_id = case.subject_id
    shipment = await scope.repo(ShipmentRepository).get(shipment_id)
    facts: dict[str, Fact] = {}
    versions: list[RecordVersion] = []
    if shipment is None:
        return Snapshot(
            desk=DeskKey.DOCUMENTATION,
            subject_type=SubjectType.SHIPMENT.value,
            subject_id=shipment_id,
            taken_at=now,
        )
    src = f"shipment:{shipment.id}"
    versions.append(
        RecordVersion(subject_type="shipment", subject_id=shipment.id, version=shipment.version)
    )
    facts["shipment.status"] = fact(shipment.status, P.DETERMINISTIC, src)
    facts["shipment.ref"] = fact(shipment.ref, P.PERSON, src)
    facts["shipment.etd"] = fact(shipment.etd, P.PERSON, src)

    booking = await scope.repo(BookingRepository).current_for(shipment.id)
    if booking is not None:
        bsrc = f"booking:{booking.id}"
        facts["booking.status"] = fact(booking.status, P.PERSON, bsrc)
        facts["booking.doc_cutoff"] = fact(booking.doc_cutoff, P.PERSON, bsrc)
        facts["booking.etd"] = fact(booking.etd, P.PERSON, bsrc)

    await _requirements(scope, shipment, facts)
    transport = _primary_transport(
        await scope.repo(TransportDocumentRepository).for_shipment(shipment.id)
    )
    await _transport(scope, transport, facts)
    await _findings(scope, shipment, transport, facts)
    lc = await _lc(scope, shipment, facts, versions)
    await _invoices(scope, shipment, facts, versions)

    # Who to write to: master data only (CLAUDE.md rule 3).
    forwarder = shipment.forwarder_id or (booking.forwarder_id if booking else None)
    carrier = (booking.carrier_id if booking else None) or (
        transport.issuer_id if transport else None
    )
    supplier = shipment.shipper_id if shipment.trade_direction == TradeDirection.IMPORT else None
    bank = await _bank(scope, lc)
    wanted = [p for p in (forwarder, carrier, supplier, bank) if p is not None]
    names = await scope.repo(ShipmentRepository).party_names(wanted) if wanted else {}
    await _party(scope, facts, "forwarder", forwarder, names)
    await _party(scope, facts, "carrier", carrier, names)
    await _party(scope, facts, "supplier", supplier, names)
    await _party(scope, facts, "bank", bank, names)
    return Snapshot(
        desk=DeskKey.DOCUMENTATION,
        subject_type=SubjectType.SHIPMENT.value,
        subject_id=shipment.id,
        taken_at=now,
        facts=facts,
        versions=tuple(versions),
    )


async def _requirements(scope: DeskScope, shipment: Shipment, facts: dict[str, Fact]) -> None:
    rows = await scope.repo(ShipmentDocRequirementRepository).for_shipment(
        shipment.id, only_required=True
    )
    facts["req.total"] = fact(len(rows), P.DETERMINISTIC, f"shipment:{shipment.id}")
    missing = sorted(
        (
            r
            for r in rows
            if r.requirement_kind == RequirementKind.DOCUMENT.value
            and r.status == RequiredDocStatus.MISSING.value
            and r.waived_reason is None
            and r.document_type_code not in TRANSPORT_CODES
        ),
        key=lambda r: (r.created_at, r.document_type_code),
    )[:MAX_REQUIREMENTS]
    codes: list[str] = []
    for r in missing:
        key = code_key(r.document_type_code)
        if any(code_key(c) == key for c in codes):
            continue
        codes.append(r.document_type_code)
        src = f"requirement:{r.id}"
        facts[f"req.{key}.name"] = fact(r.name[:300], P.DETERMINISTIC, src)
        facts[f"req.{key}.due_at"] = fact(r.due_at, P.PERSON, src)
        facts[f"req.{key}.provider"] = fact(r.provider, P.DETERMINISTIC, src)
    facts["req.missing"] = fact(codes, P.DETERMINISTIC, f"shipment:{shipment.id}")


async def _transport(
    scope: DeskScope, transport: TransportDocument | None, facts: dict[str, Fact]
) -> None:
    facts["td.present"] = fact(transport is not None, P.PERSON)
    if transport is None:
        return
    src = f"transport_document:{transport.id}"
    version = 1
    if transport.draft_document_id is not None:
        draft = await scope.repo(DocumentRepository).get(transport.draft_document_id)
        if draft is not None:
            version = draft.version
    shipped: date | None = transport.on_board_date or transport.issue_date
    if shipped is None and transport.issued_at is not None:
        shipped = transport.issued_at.date()
    facts["td.id"] = fact(str(transport.id), P.PERSON, src)
    facts["td.type"] = fact(transport.document_type_code, P.PERSON, src)
    facts["td.status"] = fact(transport.status, P.PERSON, src)
    facts["td.version"] = fact(version, P.PERSON, src)
    facts["td.draft_document"] = fact(
        str(transport.draft_document_id) if transport.draft_document_id else None, P.PERSON, src
    )
    facts["td.issued_at"] = fact(transport.issued_at, P.PERSON, src)
    facts["td.shipped_on"] = fact(shipped, P.PERSON, src)


def _draft_finding(source: str, document_id: uuid.UUID | None, draft: uuid.UUID | None) -> bool:
    """A finding is on the current draft when it names the draft's document; one without a
    document id falls back to its source (`BL_DRAFT`)."""
    if document_id is not None:
        return draft is not None and document_id == draft
    return source == "BL_DRAFT"


def _superseded(source: str, document_id: uuid.UUID | None, draft: uuid.UUID | None) -> bool:
    """A finding on an earlier draft than the one recorded now: the new draft replaced it."""
    return source == "BL_DRAFT" and document_id is not None and document_id != draft


async def _findings(
    scope: DeskScope,
    shipment: Shipment,
    transport: TransportDocument | None,
    facts: dict[str, Fact],
) -> None:
    """Open findings, oldest first. The check engine and our records are trusted; the value a
    finding found on a document (a forwarder's BL draft, a received invoice) was read from
    outside the company, so it is `ai_untrusted_input` and anything it triggers goes to a person
    (`untrusted_context`)."""
    draft_doc = transport.draft_document_id if transport else None
    rows = await scope.repo(DiscrepancyRepository).for_shipment(shipment.id)
    open_rows = sorted(
        (
            d
            for d in rows
            if d.status == DiscrepancyStatus.OPEN.value
            and not _superseded(
                (d.subject_source or "").split("#", 1)[0], d.subject_document_id, draft_doc
            )
        ),
        key=lambda d: (d.created_at, d.id),
    )[:MAX_FINDINGS]
    facts["finding.count"] = fact(len(open_rows), P.DETERMINISTIC, f"shipment:{shipment.id}")
    for n, d in enumerate(open_rows):
        src = f"discrepancy:{d.id}"
        source = (d.subject_source or "").split("#", 1)[0]
        on_draft = _draft_finding(source, d.subject_document_id, draft_doc)
        reference: str | None = None
        expected: str | None = None
        found: str | None = None
        for s in d.sources or []:
            role = str(s.get("role") or "")
            if role == "subject" and found is None:
                found = coded(s.get("value"))
            elif role != "subject" and reference is None:
                reference = coded(str(s.get("source") or "").split("#", 1)[0])
                expected = coded(s.get("value"))
        read = P.PERSON if source in OUR_RECORDS else P.AI_UNTRUSTED_INPUT
        facts[f"finding.{n}.id"] = fact(str(d.id), P.DETERMINISTIC, src)
        facts[f"finding.{n}.field"] = fact(coded(d.field_key), P.DETERMINISTIC, src)
        facts[f"finding.{n}.rule"] = fact(coded(d.rule_key), P.DETERMINISTIC, src)
        facts[f"finding.{n}.source"] = fact(coded(source), P.DETERMINISTIC, src)
        facts[f"finding.{n}.on_draft"] = fact(on_draft, P.DETERMINISTIC, src)
        facts[f"finding.{n}.reference"] = fact(reference, P.PERSON, src)
        facts[f"finding.{n}.expected"] = fact(expected, P.PERSON, src)
        facts[f"finding.{n}.found"] = fact(found, read, src)


async def _lc(
    scope: DeskScope,
    shipment: Shipment,
    facts: dict[str, Fact],
    versions: list[RecordVersion],
) -> LetterOfCredit | None:
    facts["lc.present"] = fact(shipment.lc_id is not None, P.PERSON, f"shipment:{shipment.id}")
    if shipment.lc_id is None:
        return None
    lc = await scope.repo(LetterOfCreditRepository).get(shipment.lc_id)
    if lc is None:
        facts["lc.present"] = fact(False, P.PERSON, f"shipment:{shipment.id}")
        return None
    src = f"letter_of_credit:{lc.id}"
    versions.append(
        RecordVersion(subject_type="letter_of_credit", subject_id=lc.id, version=lc.version)
    )
    required = [
        r.document_type_code for r in await scope.repo(LCRequiredDocumentRepository).for_lc(lc.id)
    ]
    presented = await scope.repo(LCTradeRepository).drawings_covering(lc.id, shipment.id)
    facts["lc.id"] = fact(str(lc.id), P.PERSON, src)
    facts["lc.number"] = fact(lc.lc_number, P.PERSON, src)
    facts["lc.expiry"] = fact(lc.expiry_date, P.PERSON, src)
    facts["lc.presentation_days"] = fact(lc.presentation_days, P.PERSON, src)
    facts["lc.required"] = fact(sorted(set(required)), P.PERSON, src)
    facts["lc.presented"] = fact(bool(presented), P.DETERMINISTIC, src)
    # The bank set: the current final document of each type the LC asks for.
    documents = await scope.repo(ShipmentDocRequirementRepository).current_documents(shipment.id)
    final: dict[str, str] = {}
    for d in documents:
        if d.status in FINAL_DOCUMENT:
            final[d.document_type_code] = str(d.id)
    transport = facts.get("td.status")
    if transport is not None and transport.value in ISSUED_TRANSPORT:
        ttype = facts["td.type"].value
        if isinstance(ttype, str):
            final.setdefault(ttype, "")
    facts["docs.final"] = fact(sorted(final), P.DETERMINISTIC, f"shipment:{shipment.id}")
    bank_set = [final[c] for c in sorted(set(required)) if final.get(c)][:MAX_BANK_SET]
    facts["lc.bank_set"] = fact(bank_set, P.DETERMINISTIC, f"shipment:{shipment.id}")
    return lc


async def _bank(scope: DeskScope, lc: LetterOfCredit | None) -> uuid.UUID | None:
    """The bank documents under this LC went to before (its newest drawing), if any."""
    if lc is None:
        return None
    drawings = await scope.repo(LCTradeRepository).drawings(lc.id)
    return drawings[-1].bank_id if drawings else None


async def _all_invoices(
    scope: DeskScope, shipment_id: uuid.UUID, statuses: tuple[str, ...] | None = None
) -> list[Invoice]:
    """Every invoice of the shipment, oldest first (the search pages newest first)."""
    repo = scope.repo(InvoiceRepository)
    out: list[Invoice] = []
    cursor: str | None = None
    while True:
        rows, cursor = await repo.search(
            InvoiceFilters(shipment_id=shipment_id, statuses=statuses),
            cursor=cursor,
            limit=INVOICE_PAGE,
        )
        out += rows
        if cursor is None or not rows:
            break
    return sorted(out, key=lambda i: (i.created_at, i.id))


async def _invoices(
    scope: DeskScope,
    shipment: Shipment,
    facts: dict[str, Fact],
    versions: list[RecordVersion],
) -> None:
    """The oldest invoices not yet handed to Collections (at most `MAX_INVOICES` a turn; the
    next turn takes the next ones)."""
    issued = tuple(
        s.value for s in InvoiceStatus if s not in (InvoiceStatus.DRAFT, InvoiceStatus.CANCELLED)
    )
    invoices = await _all_invoices(scope, shipment.id, issued)
    handed = await scope.repo(EventRepository).subjects_with(
        HANDOFF_EVENT,
        SubjectType.INVOICE.value,
        [i.id for i in invoices],
        payload={"to_desk": HANDOFF_TARGET, "from_desk": DeskKey.DOCUMENTATION.value},
    )
    waiting = [i for i in invoices if i.id not in handed][:MAX_INVOICES]
    facts["invoice.count"] = fact(len(waiting), P.PERSON, f"shipment:{shipment.id}")
    facts["invoice.handed"] = fact(len(handed), P.DETERMINISTIC, f"shipment:{shipment.id}")
    for n, inv in enumerate(waiting):
        src = f"invoice:{inv.id}"
        versions.append(
            RecordVersion(subject_type="invoice", subject_id=inv.id, version=inv.version)
        )
        facts[f"invoice.{n}.id"] = fact(str(inv.id), P.PERSON, src)
        facts[f"invoice.{n}.ref"] = fact(inv.ref, P.PERSON, src)
        facts[f"invoice.{n}.handed"] = fact(False, P.DETERMINISTIC, src)


async def linked_records(scope: DeskScope, case: CaseRef) -> list[tuple[str, uuid.UUID]]:
    """The shipment's LC and all its invoices (their changes wake the case)."""
    shipment = await scope.repo(ShipmentRepository).get(case.subject_id)
    if shipment is None:
        return []
    out: list[tuple[str, uuid.UUID]] = []
    if shipment.lc_id is not None:
        out.append((SubjectType.LETTER_OF_CREDIT.value, shipment.lc_id))
    out += [(SubjectType.INVOICE.value, i.id) for i in await _all_invoices(scope, shipment.id)]
    return out
