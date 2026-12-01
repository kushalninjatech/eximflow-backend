"""`IdempotencyService` without a database: replay, refusal on another body, and the `reload` mode
that keeps secrets out of the store (ADR 0009 §5, ADR 0079)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import cast

import pytest
from pydantic import BaseModel

from app.core.exceptions import BadRequestError, ConflictError
from app.core.tenancy import TenantContext
from app.models.outbox import IdempotencyRecord
from app.repositories.reliability import IdempotencyRepository
from app.services.idempotency_service import IdempotencyService


class _Account(BaseModel):
    id: uuid.UUID
    account_number: str


class _Body(BaseModel):
    label: str


class _Records:
    def __init__(self) -> None:
        self.rows: dict[str, IdempotencyRecord] = {}

    async def find_live(self, key: str, *, now: datetime) -> IdempotencyRecord | None:
        row = self.rows.get(key)
        return row if row is not None and row.expires_at > now else None

    async def add(self, row: IdempotencyRecord) -> IdempotencyRecord:
        self.rows[row.key] = row
        return row


def _service(records: _Records, tenant_a: TenantContext) -> IdempotencyService:
    return IdempotencyService(tenant_a, cast(IdempotencyRepository, records))


class _Writer:
    def __init__(self) -> None:
        self.calls = 0
        self.id = uuid.uuid4()

    async def create(self) -> _Account:
        self.calls += 1
        return _Account(id=self.id, account_number="000123456789")

    async def reload(self, account_id: uuid.UUID) -> _Account:
        assert account_id == self.id
        return _Account(id=account_id, account_number="••••6789")


async def test_without_a_key_the_write_just_runs(tenant_a: TenantContext) -> None:
    records, writer = _Records(), _Writer()
    out = await _service(records, tenant_a).run(
        None, method="POST", path="/x", body=_Body(label="a"), status=201,
        call=writer.create, model=_Account,
    )  # fmt: skip
    assert out.account_number == "000123456789"
    assert records.rows == {}


async def test_same_key_same_body_replays_the_stored_response(tenant_a: TenantContext) -> None:
    records, writer = _Records(), _Writer()
    service = _service(records, tenant_a)
    first = await service.run(
        "k1", method="POST", path="/x", body=_Body(label="a"), status=201,
        call=writer.create, model=_Account,
    )  # fmt: skip
    again = await service.run(
        "k1", method="POST", path="/x", body=_Body(label="a"), status=201,
        call=writer.create, model=_Account,
    )  # fmt: skip
    assert again == first
    assert writer.calls == 1
    assert records.rows["k1"].response_body["account_number"] == "000123456789"


async def test_same_key_other_body_or_path_is_refused(tenant_a: TenantContext) -> None:
    records, writer = _Records(), _Writer()
    service = _service(records, tenant_a)
    await service.run(
        "k1", method="POST", path="/x", body=_Body(label="a"), status=201,
        call=writer.create, model=_Account,
    )  # fmt: skip
    with pytest.raises(ConflictError):
        await service.run(
            "k1", method="POST", path="/x", body=_Body(label="b"), status=201,
            call=writer.create, model=_Account,
        )  # fmt: skip
    with pytest.raises(ConflictError):
        await service.run(
            "k1", method="POST", path="/y", body=_Body(label="a"), status=201,
            call=writer.create, model=_Account,
        )  # fmt: skip
    assert writer.calls == 1


@pytest.mark.parametrize("key", ["", "   ", "k" * 201])
async def test_blank_or_long_keys_are_refused(tenant_a: TenantContext, key: str) -> None:
    with pytest.raises(BadRequestError):
        await _service(_Records(), tenant_a).run(
            key, method="POST", path="/x", body=None, status=201,
            call=_Writer().create, model=_Account,
        )  # fmt: skip


async def test_reload_stores_only_the_id_and_replays_by_reading_again(
    tenant_a: TenantContext,
) -> None:
    records, writer = _Records(), _Writer()
    service = _service(records, tenant_a)
    first = await service.run(
        "k1", method="POST", path="/x", body=_Body(label="a"), status=201,
        call=writer.create, model=_Account, reload=writer.reload,
    )  # fmt: skip
    assert first.account_number == "000123456789"
    assert records.rows["k1"].response_body == {"id": str(writer.id)}
    again = await service.run(
        "k1", method="POST", path="/x", body=_Body(label="a"), status=201,
        call=writer.create, model=_Account, reload=writer.reload,
    )  # fmt: skip
    assert writer.calls == 1
    # The replay is whatever a read returns now (here: masked).
    assert again == _Account(id=writer.id, account_number="••••6789")
