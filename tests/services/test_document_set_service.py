"""Document sets, hermetic (ADR 0357): positions, the item rules (duplicates, other shipments'
documents), merge (cover first, items in order, the set's own lineage, staleness), the bank
presentation rule, send through `MessageService` and its guards, archive order, the cover page and
the request schemas. Repositories, storage, renderers and messages are in-memory stand-ins."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.clients.pdf.base import PdfRenderError, RenderedFile
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.rendering.fake import BROKEN_MARKER, FakeRenderer, split_merged
from app.core import clock
from app.core.constants import ActorType
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
    UpstreamUnavailableError,
)
from app.core.message_constants import MessageChannel
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.document import Document
from app.models.document_set import DocumentSet, DocumentSetItem
from app.repositories.document_set import ItemRow
from app.schemas.document import GeneratedFile
from app.schemas.document_set import (
    MAX_ITEMS,
    DocumentSetCreate,
    DocumentSetItemIn,
    DocumentSetPurpose,
    DocumentSetSend,
    DocumentSetStatus,
    DocumentSetUpdate,
)
from app.schemas.messaging import MessageCreate
from app.services.document_set_service import (
    DOCUMENT_SET_TYPE,
    CoverRow,
    DocumentSetRepositories,
    DocumentSetService,
    cover_html,
    merged_filename,
)

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
COVER_PDF = b"%PDF-cover"


def ctx() -> TenantContext:
    return TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())


# ---------------------------------------------------------------- stand-ins


@dataclass
class Store:
    tenant_id: uuid.UUID
    shipments: dict[uuid.UUID, str] = field(default_factory=dict)
    documents: dict[uuid.UUID, Document] = field(default_factory=dict)
    sets: dict[uuid.UUID, DocumentSet] = field(default_factory=dict)
    items: dict[uuid.UUID, list[DocumentSetItem]] = field(default_factory=dict)
    parties: dict[uuid.UUID, str] = field(default_factory=dict)
    lcs: dict[uuid.UUID, str] = field(default_factory=dict)
    # Documents attached to a purchase order or supplier bill (a file link, ADR 0025).
    cost_linked: set[uuid.UUID] = field(default_factory=set)
    lookups: int = 0


class FakeSets:
    def __init__(self, store: Store) -> None:
        self.s = store

    async def get_one(self, set_id: uuid.UUID, *, lock: bool = False) -> DocumentSet | None:
        return self.s.sets.get(set_id)

    async def add(self, obj: DocumentSet) -> DocumentSet:
        self.s.sets[obj.id] = obj
        return obj

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: DocumentSet) -> None:
        obj.created_at = obj.created_at or NOW
        obj.updated_at = NOW

    async def items(self, set_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[ItemRow]]:
        return {
            sid: [
                ItemRow(i, self.s.documents[i.document_id])
                for i in sorted(self.s.items.get(sid, []), key=lambda i: i.position)
            ]
            for sid in set_ids
        }

    async def replace_items(self, set_id: uuid.UUID, rows: Sequence[DocumentSetItem]) -> None:
        self.s.items[set_id] = list(rows)

    async def documents(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Document]:
        self.s.lookups += 1
        return {i: self.s.documents[i] for i in ids if i in self.s.documents}

    async def cost_bearing(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """`cost_bearing()` in memory: a supplier PO, a PO's document, or a file-linked one."""
        out = set()
        for i in ids:
            doc = self.s.documents.get(i)
            if doc is not None and (
                doc.document_type_code == "SUPPLIER_PO"
                or doc.purchase_order_id is not None
                or i in self.s.cost_linked
            ):
                out.add(i)
        return out

    async def live_shipment(self, shipment_id: uuid.UUID) -> Any:
        ref = self.s.shipments.get(shipment_id)
        return SimpleNamespace(id=shipment_id, ref=ref) if ref else None

    async def shipment_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {i: self.s.shipments[i] for i in ids if i in self.s.shipments}

    async def staleness_flags(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[bool, list[str]]]:
        return {}

    async def party_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {i: self.s.parties[i] for i in ids if i in self.s.parties}

    async def live_party(self, party_id: uuid.UUID) -> Any:
        return SimpleNamespace(id=party_id) if party_id in self.s.parties else None

    async def lc(self, lc_id: uuid.UUID) -> Any:
        number = self.s.lcs.get(lc_id)
        return SimpleNamespace(id=lc_id, lc_number=number) if number else None


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record(self, _ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, _ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)


class FakeDocuments:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.stored: list[GeneratedFile] = []

    async def store_generated(self, data: GeneratedFile) -> Any:
        """Only what the service reads back: `result.document.id`."""
        self.stored.append(data)
        doc = document(self.store, shipment_id=data.shipment_id, code=data.document_type_code)
        doc.storage_key = f"merged/{len(self.stored)}"
        return SimpleNamespace(document=SimpleNamespace(id=doc.id), created=True)


class FakeFiles:
    async def get(self, _ctx: TenantContext, key: str) -> bytes:
        return f"%PDF-{key}".encode()


class PdfCover:
    def __init__(self) -> None:
        self.html: list[str] = []

    async def render(self, html: str) -> RenderedFile:
        self.html.append(html)
        return RenderedFile(data=COVER_PDF, mime_type="application/pdf", extension=".pdf")


class BrokenPdf:
    async def render(self, html: str) -> RenderedFile:
        raise PdfRenderError("no fonts")


class FakeMessages:
    def __init__(self) -> None:
        self.sent: list[MessageCreate] = []
        self.approval_id = uuid.uuid4()

    async def send(self, data: MessageCreate) -> Any:
        self.sent.append(data)
        return SimpleNamespace(
            id=uuid.uuid4(), approval_id=self.approval_id, party_name="Synthetic Bank"
        )


def document(
    store: Store,
    *,
    shipment_id: uuid.UUID | None,
    code: str = "CI",
    number: str | None = None,
    final: bool = False,
    pages: int | None = 1,
    mime: str = "application/pdf",
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=store.tenant_id,
        document_type_code=code,
        shipment_id=shipment_id,
        doc_number=number,
        page_count=pages,
        locked_at=NOW if final else None,
        archived_at=None,
        is_current=True,
        mime_type=mime,
        storage_key=f"docs/{code}",
    )
    store.documents[doc.id] = doc
    return doc


@dataclass
class World:
    ctx: TenantContext
    store: Store
    service: DocumentSetService
    documents: FakeDocuments
    messages: FakeMessages
    audit: Recorder
    events: Recorder
    shipment_id: uuid.UUID


def world(*, pdf: Any = None, costs_visible: bool = True) -> World:
    c = ctx()
    store = Store(tenant_id=c.tenant_id)
    shipment_id = uuid.uuid4()
    store.shipments[shipment_id] = "EXP-2026-0042"
    documents = FakeDocuments(store)
    messages = FakeMessages()
    audit, events = Recorder(), Recorder()
    service = DocumentSetService(
        c,
        DocumentSetRepositories(
            sets=cast(Any, FakeSets(store)), audit=cast(Any, audit), events=cast(Any, events)
        ),
        documents=cast(Any, documents),
        storage=cast(Any, FakeFiles()),
        renderer=FakeRenderer(),
        pdf=pdf or PdfCover(),
        messages=cast(Any, messages),
        costs_visible=costs_visible,
    )
    return World(c, store, service, documents, messages, audit, events, shipment_id)


def create_body(w: World, docs: Sequence[Document], **kw: Any) -> DocumentSetCreate:
    return DocumentSetCreate.model_validate(
        {
            "name": "LC presentation",
            "shipment_id": w.shipment_id,
            "purpose": "buyer",
            "items": [{"document_id": d.id, "originals": 3, "copies": 2} for d in docs],
            **kw,
        }
    )


# ---------------------------------------------------------------- create (AC1, AC2)


async def test_create_numbers_positions_in_the_order_given_and_starts_as_draft() -> None:
    w = world()
    ci = document(w.store, shipment_id=w.shipment_id, code="CI", number="INV-1", final=True)
    pl = document(w.store, shipment_id=w.shipment_id, code="PL", number="PL-1", pages=2)
    bl = document(w.store, shipment_id=w.shipment_id, code="BL", pages=None)
    read = await w.service.create(create_body(w, [bl, ci, pl]))
    assert read.status is DocumentSetStatus.DRAFT
    assert read.shipment_ref == "EXP-2026-0042"
    assert [(i.position, i.document_type_code) for i in read.items] == [
        (1, "BL"),
        (2, "CI"),
        (3, "PL"),
    ]
    assert [i.final for i in read.items] == [False, True, False]
    assert [i.page_count for i in read.items] == [None, 1, 2]
    assert read.version == 1
    assert read.merged_document_id is None
    assert [e["type"] for e in w.events.calls] == ["document_set.created"]
    assert w.audit.calls[0]["subject_type"] == "document_set"


async def test_duplicate_items_are_refused_before_any_lookup() -> None:
    w = world()
    ci = document(w.store, shipment_id=w.shipment_id)
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(create_body(w, [ci, ci]))
    assert err.value.details == {"code": "set_item_duplicate", "document_ids": [str(ci.id)]}
    assert w.store.lookups == 0
    assert w.store.sets == {}


@pytest.mark.parametrize("kind", ["other_shipment", "unknown", "archived", "unattached"])
async def test_documents_that_arent_the_shipments_own_are_foreign(kind: str) -> None:
    w = world()
    ok = document(w.store, shipment_id=w.shipment_id)
    bad = document(w.store, shipment_id=uuid.uuid4() if kind == "other_shipment" else w.shipment_id)
    if kind == "unknown":
        del w.store.documents[bad.id]
    elif kind == "archived":
        bad.archived_at = NOW
    elif kind == "unattached":
        bad.shipment_id = None
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(create_body(w, [ok, bad]))
    assert err.value.details == {"code": "set_document_foreign", "document_ids": [str(bad.id)]}


@pytest.mark.parametrize("kind", ["superseded", "merged_set"])
async def test_superseded_versions_and_merged_sets_are_not_items(kind: str) -> None:
    w = world()
    ok = document(w.store, shipment_id=w.shipment_id)
    bad = document(
        w.store,
        shipment_id=w.shipment_id,
        code=DOCUMENT_SET_TYPE if kind == "merged_set" else "CI",
    )
    if kind == "superseded":
        bad.is_current = False
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(create_body(w, [ok, bad]))
    assert err.value.details == {"code": "set_document_foreign", "document_ids": [str(bad.id)]}


@pytest.mark.parametrize("kind", ["supplier_po", "purchase_order", "file_linked"])
async def test_documents_that_show_supplier_costs_are_never_items(kind: str) -> None:
    w = world()
    ok = document(w.store, shipment_id=w.shipment_id)
    costly = document(
        w.store, shipment_id=w.shipment_id, code="SUPPLIER_PO" if kind == "supplier_po" else "CI"
    )
    if kind == "purchase_order":
        costly.purchase_order_id = uuid.uuid4()
    elif kind == "file_linked":
        w.store.cost_linked.add(costly.id)
    expected = {"code": "set_document_cost_bearing", "document_ids": [str(costly.id)]}
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(create_body(w, [ok, costly]))
    assert err.value.details == expected
    assert w.store.sets == {}
    read = await w.service.create(create_body(w, [ok]))
    with pytest.raises(UnprocessableError) as err:
        await w.service.update(
            read.id,
            DocumentSetUpdate(items=[DocumentSetItemIn(document_id=costly.id)]),
            expected_version=1,
        )
    assert err.value.details == expected


async def test_an_item_that_starts_showing_costs_blocks_merge_and_send_and_is_hidden() -> None:
    w, docs, set_id = await merged_world()
    await w.service.merge(set_id, expected_version=1)
    # The packing list is attached to a supplier bill after it was added and merged.
    w.store.cost_linked.add(docs[1].id)
    expected = {"code": "set_document_cost_bearing", "document_ids": [str(docs[1].id)]}
    with pytest.raises(UnprocessableError) as err:
        await w.service.send(set_id, send_body())
    assert err.value.details == expected
    assert w.messages.sent == []
    with pytest.raises(UnprocessableError) as err:
        await w.service.merge(set_id, expected_version=2)
    assert err.value.details == expected
    assert len(w.documents.stored) == 1
    # Whoever may see costs sees every item; a reader who may not sees the others only.
    assert [i.document_id for i in (await w.service.get(set_id)).items] == [d.id for d in docs]
    w.service._costs_visible = False
    hidden = await w.service.get(set_id)
    assert [i.document_id for i in hidden.items] == [docs[0].id, docs[2].id]


async def test_unknown_shipment_lc_or_recipient_are_refused() -> None:
    w = world()
    ci = document(w.store, shipment_id=w.shipment_id)
    body = create_body(w, [ci]).model_copy(update={"shipment_id": uuid.uuid4()})
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(body)
    assert err.value.details is not None
    assert err.value.details["code"] == "shipment_not_found"
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(create_body(w, [ci], lc_id=str(uuid.uuid4())))
    assert err.value.details is not None
    assert err.value.details["code"] == "set_lc_not_found"
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(create_body(w, [ci], recipient_party_id=str(uuid.uuid4())))
    assert err.value.details is not None
    assert err.value.details["code"] == "recipient_not_found"


# ---------------------------------------------------------------- merge (AC3, AC4)


async def merged_world(
    purpose: str = "buyer", *, final: bool = True
) -> tuple[World, list[Document], uuid.UUID]:
    w = world()
    lc_id, bank = uuid.uuid4(), uuid.uuid4()
    w.store.lcs[lc_id] = "LC/SYN/001"
    w.store.parties[bank] = "Synthetic Bank <Mumbai> & Co"
    docs = [
        document(w.store, shipment_id=w.shipment_id, code=c, number=f"{c}-1", final=final)
        for c in ("CI", "PL", "BL")
    ]
    read = await w.service.create(
        create_body(w, docs, purpose=purpose, lc_id=str(lc_id), recipient_party_id=str(bank))
    )
    return w, docs, read.id


async def test_merge_puts_the_cover_first_then_the_items_in_order() -> None:
    w, docs, set_id = await merged_world()
    with clock.frozen_at(NOW):
        read = await w.service.merge(set_id, expected_version=1)
    assert read.status is DocumentSetStatus.MERGED
    assert read.merged_at == NOW
    assert read.version == 2
    (stored,) = w.documents.stored
    assert read.merged_document_id is not None
    assert stored.document_type_code == DOCUMENT_SET_TYPE == "DOCUMENT_SET"
    assert stored.mime_type == "application/pdf"
    assert stored.shipment_id == w.shipment_id
    assert stored.own_lineage
    assert stored.lineage_document_id is None
    assert stored.filename == "lc-presentation.pdf"
    files = split_merged(stored.data)
    assert files == [COVER_PDF, *[f"%PDF-docs/{d.document_type_code}".encode() for d in docs]]
    assert w.events.calls[-1]["type"] == "document_set.merged"


async def test_a_second_merge_continues_the_sets_own_lineage() -> None:
    w, _, set_id = await merged_world()
    first = await w.service.merge(set_id, expected_version=1)
    await w.service.merge(set_id, expected_version=2)
    assert w.documents.stored[1].lineage_document_id == first.merged_document_id


async def test_changing_what_the_file_shows_puts_a_merged_set_back_to_draft() -> None:
    w, docs, set_id = await merged_world()
    merged = await w.service.merge(set_id, expected_version=1)
    # The note isn't on the merged file: still merged.
    read = await w.service.update(
        set_id, DocumentSetUpdate(note="Courier on Monday"), expected_version=2
    )
    assert read.status is DocumentSetStatus.MERGED
    assert read.version == 3
    # Reordering the items is.
    reordered = [DocumentSetItemIn(document_id=d.id) for d in reversed(docs)]
    read = await w.service.update(set_id, DocumentSetUpdate(items=reordered), expected_version=3)
    assert read.status is DocumentSetStatus.DRAFT
    assert read.merged_document_id == merged.merged_document_id  # history kept
    assert [i.document_id for i in read.items] == [d.id for d in reversed(docs)]
    assert [i.position for i in read.items] == [1, 2, 3]
    assert w.audit.calls[-1]["changes"]["status"] == {"from": "merged", "to": "draft"}


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Second presentation"},
        {"purpose": "insurer"},
        {"lc_id": None},
        {"items": "copies"},
    ],
)
async def test_each_cover_field_makes_the_merge_stale(change: dict[str, Any]) -> None:
    w, docs, set_id = await merged_world()
    await w.service.merge(set_id, expected_version=1)
    if change.get("items") == "copies":
        change = {"items": [{"document_id": str(d.id), "originals": 3, "copies": 1} for d in docs]}
    read = await w.service.update(
        set_id, DocumentSetUpdate.model_validate(change), expected_version=2
    )
    assert read.status is DocumentSetStatus.DRAFT


async def test_an_update_that_changes_nothing_keeps_the_version() -> None:
    w, _, set_id = await merged_world()
    read = await w.service.update(
        set_id, DocumentSetUpdate(name="LC presentation"), expected_version=1
    )
    assert read.version == 1
    assert [e["type"] for e in w.events.calls] == ["document_set.created"]


async def test_bank_presentation_needs_final_documents() -> None:
    w, docs, set_id = await merged_world("bank_presentation", final=False)
    docs[0].locked_at = NOW
    with pytest.raises(ConflictError) as err:
        await w.service.merge(set_id, expected_version=1)
    assert err.value.details == {
        "code": "set_has_drafts",
        "document_ids": [str(docs[1].id), str(docs[2].id)],
    }
    assert w.documents.stored == []
    # Other purposes take drafts.
    w2, _, other = await merged_world("buyer", final=False)
    assert (await w2.service.merge(other, expected_version=1)).status is DocumentSetStatus.MERGED


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"is_current": False}, "set_item_outdated"),
        ({"archived_at": NOW}, "set_item_outdated"),
        ({"mime_type": "image/png"}, "set_item_not_pdf"),
    ],
)
async def test_outdated_or_non_pdf_items_are_not_merged(change: dict[str, Any], code: str) -> None:
    w, docs, set_id = await merged_world()
    for key, value in change.items():
        setattr(docs[1], key, value)
    with pytest.raises(ConflictError) as err:
        await w.service.merge(set_id, expected_version=1)
    assert err.value.details == {"code": code, "document_ids": [str(docs[1].id)]}


@pytest.mark.parametrize("pdf", [HtmlOnlyRenderer(), BrokenPdf()], ids=["html-only", "error"])
async def test_no_pdf_cover_is_a_503(pdf: Any) -> None:
    w = world(pdf=pdf)
    ci = document(w.store, shipment_id=w.shipment_id)
    read = await w.service.create(create_body(w, [ci]))
    with pytest.raises(UpstreamUnavailableError) as err:
        await w.service.merge(read.id, expected_version=1)
    assert err.value.details == {"code": "pdf_unavailable"}


async def test_an_unreadable_item_file_is_a_422() -> None:
    w, _docs, set_id = await merged_world()

    class Broken(FakeFiles):
        async def get(self, _ctx: TenantContext, key: str) -> bytes:
            return BROKEN_MARKER

    w.service._storage = cast(Any, Broken())
    with pytest.raises(UnprocessableError) as err:
        await w.service.merge(set_id, expected_version=1)
    assert err.value.details == {"code": "set_merge_failed"}


async def test_stale_version_and_missing_set() -> None:
    w, _, set_id = await merged_world()
    with pytest.raises(PreconditionFailedError):
        await w.service.merge(set_id, expected_version=7)
    with pytest.raises(NotFoundError):
        await w.service.merge(uuid.uuid4(), expected_version=1)
    with pytest.raises(NotFoundError):
        await w.service.get(uuid.uuid4())


async def test_an_archived_set_answers_409_before_checking_the_version() -> None:
    w, _, set_id = await merged_world()
    await w.service.archive(set_id, expected_version=1)
    assert w.events.calls[-1]["type"] == "document_set.archived"
    for call in (
        w.service.merge(set_id, expected_version=1),
        w.service.update(set_id, DocumentSetUpdate(note="x"), expected_version=1),
        w.service.archive(set_id, expected_version=1),
        w.service.send(set_id, send_body()),
    ):
        with pytest.raises(ConflictError) as err:
            await call
        assert err.value.details == {"code": "set_archived"}


# ---------------------------------------------------------------- send (AC5)


def send_body(**kw: Any) -> DocumentSetSend:
    return DocumentSetSend.model_validate(
        {
            "recipient_party_id": str(uuid.uuid4()),
            "recipient_contact_ids": [str(uuid.uuid4())],
            **kw,
        }
    )


async def test_send_goes_through_messages_with_the_merged_file() -> None:
    w, _, set_id = await merged_world()
    merged = await w.service.merge(set_id, expected_version=1)
    body = send_body(note="Originals follow by courier.", confirm_first_contact=True)
    await w.service.send(set_id, body)
    (message,) = w.messages.sent
    assert message.subject_type is SubjectType.SHIPMENT
    assert message.subject_id == w.shipment_id
    assert message.channel is MessageChannel.EMAIL
    assert message.party_id == body.recipient_party_id
    assert message.contact_ids == body.recipient_contact_ids
    assert message.document_ids == [merged.merged_document_id]
    assert message.confirm_first_contact is True
    assert message.subject == "LC presentation - shipment EXP-2026-0042"
    assert message.body is not None
    assert "Commercial invoice, Packing list" in message.body
    assert message.body.endswith("Originals follow by courier.")
    read = await w.service.get(set_id)
    assert read.status is DocumentSetStatus.SENT
    assert read.approval_id == w.messages.approval_id
    assert read.recipient_party_id == body.recipient_party_id
    assert w.events.calls[-1]["type"] == "document_set.sent"
    assert w.audit.calls[-1]["action"] == "send"


async def test_send_needs_a_current_merge() -> None:
    w, docs, set_id = await merged_world()
    with pytest.raises(ConflictError) as err:
        await w.service.send(set_id, send_body())
    assert err.value.details == {"code": "set_not_merged"}
    merged = await w.service.merge(set_id, expected_version=1)
    # The merged document was archived or replaced since.
    assert merged.merged_document_id is not None
    w.store.documents[merged.merged_document_id].is_current = False
    with pytest.raises(ConflictError):
        await w.service.send(set_id, send_body())
    w.store.documents[merged.merged_document_id].is_current = True
    # Stale: the items changed after the merge.
    await w.service.update(
        set_id,
        DocumentSetUpdate(items=[DocumentSetItemIn(document_id=docs[0].id)]),
        expected_version=2,
    )
    with pytest.raises(ConflictError) as err:
        await w.service.send(set_id, send_body())
    assert err.value.details == {"code": "set_not_merged"}
    assert w.messages.sent == []


@pytest.mark.parametrize("change", [{"is_current": False}, {"archived_at": NOW}])
async def test_send_refuses_a_merge_whose_items_were_replaced_since(change: dict[str, Any]) -> None:
    w, docs, set_id = await merged_world()
    await w.service.merge(set_id, expected_version=1)
    # The commercial invoice was revised (or archived) after the merge: the merged file shows the
    # old version, so the set has to be updated and merged again.
    for key, value in change.items():
        setattr(docs[0], key, value)
    with pytest.raises(ConflictError) as err:
        await w.service.send(set_id, send_body())
    assert err.value.details == {"code": "set_not_merged"}
    assert w.messages.sent == []


async def test_portal_is_not_a_channel_yet() -> None:
    w, _, set_id = await merged_world()
    await w.service.merge(set_id, expected_version=1)
    with pytest.raises(UnprocessableError) as err:
        await w.service.send(set_id, send_body(channel="portal"))
    assert err.value.details == {"code": "channel_unavailable", "field": "channel"}
    assert w.messages.sent == []


async def test_whatsapp_sends_without_a_subject() -> None:
    w, _, set_id = await merged_world()
    await w.service.merge(set_id, expected_version=1)
    await w.service.send(set_id, send_body(channel="whatsapp"))
    assert w.messages.sent[0].channel is MessageChannel.WHATSAPP
    assert w.messages.sent[0].subject is None


# ---------------------------------------------------------------- cover page and schemas


def test_cover_lists_items_and_escapes_text() -> None:
    html = cover_html(
        name="Set <one> & two",
        shipment_ref="EXP-1",
        purpose=DocumentSetPurpose.BANK_PRESENTATION,
        lc_number="LC/1",
        recipient=None,
        rows=[
            CoverRow(1, "Commercial invoice", "<INV&1>", 3, 2, "2"),
            CoverRow(2, "Bill of lading", "", 3, 0, ""),
        ],
    )
    assert "Set &lt;one&gt; &amp; two" in html
    assert "&lt;INV&amp;1&gt;" in html
    assert "Bank presentation" in html
    assert "LC/1" in html
    assert html.index("Commercial invoice") < html.index("Bill of lading")
    assert "Print the originals and copies" in html


def test_merged_filename_is_a_safe_slug() -> None:
    assert merged_filename("LC presentation / Bank of X") == "lc-presentation-bank-of-x.pdf"
    assert merged_filename("***") == "document-set.pdf"


def test_create_schema_limits() -> None:
    sid = str(uuid.uuid4())
    base = {"name": "Set", "shipment_id": sid, "purpose": "buyer"}
    with pytest.raises(ValidationError):
        DocumentSetCreate.model_validate({**base, "items": []})
    too_many = [{"document_id": str(uuid.uuid4())} for _ in range(MAX_ITEMS + 1)]
    with pytest.raises(ValidationError):
        DocumentSetCreate.model_validate({**base, "items": too_many})
    with pytest.raises(ValidationError):
        DocumentSetCreate.model_validate({**base, "items": [{"document_id": sid, "originals": -1}]})
    with pytest.raises(ValidationError):
        DocumentSetCreate.model_validate({**base, "purpose": "courier", "items": too_many[:1]})
    body = DocumentSetCreate.model_validate({**base, "items": too_many[:1]})
    assert (body.items[0].originals, body.items[0].copies) == (1, 0)
    send = DocumentSetSend.model_validate(
        {"recipient_party_id": sid, "recipient_contact_ids": [sid]}
    )
    assert send.channel.value == "email"
    with pytest.raises(ValidationError):
        DocumentSetSend.model_validate({"recipient_party_id": sid, "recipient_contact_ids": []})
