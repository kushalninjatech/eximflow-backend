"""Linked-scope models in the ADR 0130 listener (#618): documents, message threads (and messages
through their thread) and freight quotes are filtered by the records they link to (#613's rule)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import Select, or_, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import aliased

import app.models  # noqa: F401  (fills the registry)
from app.core.subjects import SubjectType
from app.db.entities import EntityScopedMixin, linked_in_scope, scope_options
from app.models.document import Document, DocumentField
from app.models.entity_links import ENTITY_SUBJECTS
from app.models.freight import FreightQuote
from app.models.message import Message, MessageAttachment, MessageThread
from app.models.messaging import OutboundMessage
from app.models.orders import PurchaseOrder, Quotation, SalesOrder
from app.models.shipment import Shipment
from app.repositories import subjects

A = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
B = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def _sql(stmt: Select[Any], allowed: tuple[uuid.UUID, ...]) -> str:
    scoped = stmt.options(*scope_options(allowed))
    compiled = scoped.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    return " ".join(str(compiled).split())


def _sub(table: str) -> str:
    # The subquery also gets the entity-scoped model's own criteria (an extra `AND ...`).
    return f"SELECT {table}.id FROM {table} WHERE {table}.entity_id IN ('{A}')"


DOC_LINKS = (
    ("shipment_id", "shipments"),
    ("sales_order_id", "sales_orders"),
    ("purchase_order_id", "purchase_orders"),
    ("quotation_id", "quotations"),
)
THREAD_LINKS = (("shipment_id", "shipments"), ("order_id", "sales_orders"))
QUOTE_LINKS = (("shipment_id", "shipments"),)

DOC_ALIAS = aliased(Document)

CASES: list[tuple[str, Select[Any], str, tuple[tuple[str, str], ...]]] = [
    ("document", select(Document), "documents", DOC_LINKS),
    ("document id", select(Document.id), "documents", DOC_LINKS),
    (
        "field join",
        select(DocumentField).join(Document, DocumentField.document_id == Document.id),
        "documents",
        DOC_LINKS,
    ),
    ("aliased document", select(DOC_ALIAS), "documents_1", DOC_LINKS),
    ("thread", select(MessageThread), "message_threads", THREAD_LINKS),
    (
        "message via thread",
        select(Message).join(MessageThread, MessageThread.id == Message.thread_id),
        "message_threads",
        THREAD_LINKS,
    ),
    ("freight quote", select(FreightQuote), "freight_quotes", QUOTE_LINKS),
]


@pytest.mark.parametrize(("name", "stmt", "alias", "links"), CASES, ids=[c[0] for c in CASES])
def test_every_linked_model_gets_the_link_predicates(
    name: str, stmt: Select[Any], alias: str, links: tuple[tuple[str, str], ...]
) -> None:
    sql = _sql(stmt, (A,))
    for column, table in links:
        assert f"{alias}.{column} IS NULL OR {alias}.{column} IN ({_sub(table)}" in sql, name


def test_a_second_scope_binds_its_own_entities() -> None:
    for _, stmt, _, _ in CASES:
        first = _sql(stmt, (A,))
        second = _sql(stmt, (B,))
        assert str(A) in first
        assert str(B) not in first
        assert str(B) in second
        assert str(A) not in second
        # Same cache key, different bound values: the cached SQL is reused, never the values.
        key_a = stmt.options(*scope_options((A,)))._generate_cache_key()
        key_b = stmt.options(*scope_options((B,)))._generate_cache_key()
        assert key_a is not None
        assert key_b is not None
        assert key_a.key == key_b.key
        values_a = [p.effective_value for p in key_a.bindparams]
        values_b = [p.effective_value for p in key_b.bindparams]
        assert (A,) in values_a
        assert (B,) not in values_a
        assert (B,) in values_b
        assert (A,) not in values_b


def test_linked_in_scope_is_the_purser_rule() -> None:
    allowed = [A, B]
    links = (
        (Document.shipment_id, Shipment),
        (Document.sales_order_id, SalesOrder),
        (Document.purchase_order_id, PurchaseOrder),
        (Document.quotation_id, Quotation),
    )
    # #613's predicate (PurserLookupRepository._linked_in_scope before #618), verbatim.
    expected = [
        or_(
            column.is_(None),
            column.in_(select(model.id).where(model.entity_id.in_(allowed))),
        )
        for column, model in links
    ]
    got = linked_in_scope(allowed, *links)
    dialect = postgresql.dialect()
    kw = {"literal_binds": True}
    assert [str(g.compile(dialect=dialect, compile_kwargs=kw)) for g in got] == [
        str(e.compile(dialect=dialect, compile_kwargs=kw)) for e in expected
    ]
    assert linked_in_scope(allowed) == []


THREAD_SUB = "IN (SELECT message_threads.id FROM message_threads WHERE"


@pytest.mark.parametrize(
    ("stmt", "table"),
    [(select(Message), "messages"), (select(MessageAttachment), "message_attachments")],
    ids=["message", "attachment"],
)
def test_messages_and_attachments_follow_their_thread(stmt: Select[Any], table: str) -> None:
    """A plain read of messages (no join to the thread) still carries the thread's link rule."""
    sql = _sql(stmt, (A,))
    assert f"{table}.thread_id {THREAD_SUB}" in sql
    for column, linked in THREAD_LINKS:
        assert f"message_threads.{column} IN ({_sub(linked)}" in sql
    assert str(B) not in sql
    assert str(B) in _sql(stmt, (B,))


def test_sent_messages_follow_their_thread_and_record() -> None:
    sql = _sql(select(OutboundMessage), (A,))
    assert f"outbound_messages.thread_id IS NULL OR outbound_messages.thread_id {THREAD_SUB}" in sql
    for kind, model in ENTITY_SUBJECTS.items():
        table = model.__table__.name
        assert (
            f"outbound_messages.subject_type = '{kind}' AND outbound_messages.subject_id IN "
            f"(SELECT {table}.id FROM {table} WHERE {table}.entity_id IN ('{A}')"
        ) in sql, kind
    assert "outbound_messages.subject_type = 'document' AND" in sql
    assert "outbound_messages.subject_type = 'message_thread' AND" in sql
    # Sent from a party (or any record without an entity): visible.
    assert "outbound_messages.subject_type NOT IN (" in sql


def test_entity_subjects_cover_every_entity_scoped_subject() -> None:
    """Every subject kind whose record has an entity is in ENTITY_SUBJECTS, with that model."""
    registered: dict[str, type[Any]] = {}
    for value in vars(subjects).values():
        if isinstance(value, dict) and value and all(hasattr(v, "model") for v in value.values()):
            for kind, k in value.items():
                registered[str(kind.value)] = k.model
    for kind, k in subjects._kinds().items():
        registered[kind.value] = k.model
    scoped = {
        kind: model for kind, model in registered.items() if issubclass(model, EntityScopedMixin)
    }
    assert scoped
    assert {k: v for k, v in ENTITY_SUBJECTS.items() if k in scoped} == scoped
    assert all(issubclass(m, EntityScopedMixin) for m in ENTITY_SUBJECTS.values())
    assert {SubjectType.DOCUMENT.value, SubjectType.MESSAGE_THREAD.value} <= set(registered)
