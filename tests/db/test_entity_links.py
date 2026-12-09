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
from app.db.entities import linked_in_scope, scope_options
from app.models.document import Document, DocumentField
from app.models.freight import FreightQuote
from app.models.message import Message, MessageThread
from app.models.orders import PurchaseOrder, Quotation, SalesOrder
from app.models.shipment import Shipment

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
    # Without the options nothing is added (unrestricted sessions get no predicate).
    plain = " ".join(str(stmt.compile(dialect=postgresql.dialect())).split())
    assert "IS NULL OR" not in plain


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
