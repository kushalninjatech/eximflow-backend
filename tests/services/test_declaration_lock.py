"""The declaration lock's pack switch (#650, ADR 0102): only a declaration type whose schema says
`locks_invoice` locks, an unknown type never does, and the earliest filed locking declaration is
the one named."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from app.packs.customs import GENERIC_EXPORT, GENERIC_IMPORT, declaration_type, schema_for
from app.packs.in_.customs import BILL_OF_ENTRY, SHIPPING_BILL
from app.packs.registry import declarations_of, get_pack
from app.repositories.customs import CustomsDeclarationRepository
from app.services import declaration_lock
from app.services.declaration_lock import lock_for_shipment

SHIPMENT = uuid.uuid4()


class _Row:
    def __init__(self, **kw: Any) -> None:
        self.id = kw.pop("id", uuid.uuid4())
        self.country = kw.pop("country", "IN")
        self.type_code = kw.pop("type_code", "SHIPPING_BILL")
        self.trade_direction = kw.pop("trade_direction", "export")
        self.status = kw.pop("status", "filed")
        self.number = kw.pop("number", "1234567")
        self.declaration_date = kw.pop("declaration_date", date(2026, 12, 1))
        self.created_at = kw.pop("created_at", datetime(2026, 12, 1, tzinfo=UTC))
        assert not kw


def _rows(monkeypatch: pytest.MonkeyPatch, *rows: _Row) -> None:
    async def for_shipment(self: object, shipment_id: uuid.UUID) -> list[_Row]:
        assert shipment_id == SHIPMENT
        return list(rows)

    monkeypatch.setattr(CustomsDeclarationRepository, "for_shipment", for_shipment)


async def _lock(monkeypatch: pytest.MonkeyPatch, *rows: _Row) -> Any:
    _rows(monkeypatch, *rows)
    return await lock_for_shipment(None, SHIPMENT)  # type: ignore[arg-type]


async def test_only_packs_that_say_so_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    assert SHIPPING_BILL.locks_invoice is True
    assert BILL_OF_ENTRY.locks_invoice is False
    assert GENERIC_EXPORT.locks_invoice is False
    assert GENERIC_IMPORT.locks_invoice is False
    # Every type of the packs other than India's shipping bill stays off (a product rule a pack
    # ticket may switch on later).
    for code in ("DE", "US", "AE", "_global"):
        for dtype in declarations_of(get_pack(code)):
            assert schema_for(dtype).locks_invoice is False, (code, dtype.code)
    assert declaration_type(get_pack("IN"), "NO_SUCH_TYPE") is None

    # A filed IN shipping bill locks; the same filing under a pack that doesn't say so doesn't.
    sb = _Row()
    lock = await _lock(monkeypatch, sb)
    assert lock is not None
    assert (lock.declaration_id, lock.number, lock.type_code, lock.status) == (
        sb.id,
        "1234567",
        "SHIPPING_BILL",
        "filed",
    )
    assert lock.shipment_id == SHIPMENT
    assert await _lock(monkeypatch, _Row(country="DE", type_code="EXPORT_DECLARATION")) is None
    # An unknown type never locks; nor an import, a draft or a cancelled declaration.
    assert await _lock(monkeypatch, _Row(type_code="NO_SUCH_TYPE")) is None
    assert await _lock(monkeypatch, _Row(trade_direction="import")) is None
    assert await _lock(monkeypatch, _Row(status="draft", number=None)) is None
    assert await _lock(monkeypatch, _Row(status="cancelled")) is None
    for live in ("cleared", "completed"):
        assert await _lock(monkeypatch, _Row(status=live)) is not None


async def test_the_earliest_filed_is_named_and_all_unlock(monkeypatch: pytest.MonkeyPatch) -> None:
    later = _Row(declaration_date=date(2026, 12, 5), number="2222222")
    earlier = _Row(
        declaration_date=date(2026, 12, 2),
        number="1111111",
        created_at=datetime(2026, 12, 6, tzinfo=UTC),
    )
    cancelled = _Row(declaration_date=date(2026, 11, 1), status="cancelled")
    lock = await _lock(monkeypatch, later, cancelled, earlier)
    assert (lock.declaration_id, lock.number) == (earlier.id, "1111111")
    assert set(lock.declaration_ids) == {earlier.id, later.id}


def test_locked_error_names_the_declaration() -> None:
    lock = declaration_lock.DeclarationLock(
        declaration_id=uuid.uuid4(),
        number="1234567",
        type_code="SHIPPING_BILL",
        status="filed",
        shipment_id=SHIPMENT,
    )
    err = declaration_lock.locked_error(lock)
    assert err.details == {
        "code": "invoice_locked_by_declaration",
        "declaration_id": str(lock.declaration_id),
        "declaration_number": "1234567",
    }
    assert err.message.startswith("Export declaration 1234567 is filed")
    doc = declaration_lock.locked_error(lock, declaration_lock.DOCUMENT_LOCKED)
    assert doc.details["code"] == "document_locked_by_declaration"
