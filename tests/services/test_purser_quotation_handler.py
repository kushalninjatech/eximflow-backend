"""Purser quotation handler (#632), without a database: a failure resolving the default entity
refuses the item (`quotation_draft_invalid`) instead of leaving it to retry forever, and a scope
refusal keeps its own code."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.constants import ActorType
from app.core.exceptions import ConflictError
from app.core.tenancy import TenantContext
from app.models.outbox import OutboxItem
from app.services.purser import quotation_handler as handler

APPROVAL = uuid.uuid4()
TENANT = uuid.uuid4()


class _Approvals:
    async def get(self, approval_id: uuid.UUID) -> Any:
        assert approval_id == APPROVAL
        return SimpleNamespace(id=APPROVAL, entity_id=None, decided_by=uuid.uuid4())


class _NoQuotation:
    def __init__(self, _: Any) -> None:
        pass

    async def by_source_approval(self, _: uuid.UUID) -> None:
        return None


class _BrokenEntities:
    def __init__(self, _: Any) -> None:
        pass

    async def default(self) -> Any:
        raise AssertionError("no default entity")


def _item() -> OutboxItem:
    return OutboxItem(
        kind="approval.change_buyer_commitment",
        payload={
            "approval_id": str(APPROVAL),
            "subject_type": "party",
            "subject_id": str(uuid.uuid4()),
            "payload": {"document_kind": "quotation", "currency": "USD", "lines": []},
        },
    )


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> Any:
    async def name(*_: Any) -> str:
        return "Meera Synthetic"

    monkeypatch.setattr(handler, "QuotationRepository", _NoQuotation)
    monkeypatch.setattr(handler, "LegalEntityRepository", _BrokenEntities)
    monkeypatch.setattr(handler, "_approver_name", name)
    return SimpleNamespace(approvals=_Approvals(), session=None)


def _ctx() -> TenantContext:
    return TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM)


async def test_default_entity_failure_refuses_the_item(wired: Any) -> None:
    with pytest.raises(ConflictError) as refused:
        await handler.handle_purser_quotation(_ctx(), wired, _item())
    assert refused.value.details == {"code": "quotation_draft_invalid"}


async def test_scope_refusal_keeps_its_code(wired: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Entities(_BrokenEntities):
        async def default(self) -> Any:
            return SimpleNamespace(id=uuid.uuid4())

    async def out_of_scope(*_: Any) -> None:
        raise handler._refuse(handler.OUT_OF_SCOPE)

    monkeypatch.setattr(handler, "LegalEntityRepository", _Entities)
    monkeypatch.setattr(handler, "_check_scope", out_of_scope)
    with pytest.raises(ConflictError) as refused:
        await handler.handle_purser_quotation(_ctx(), wired, _item())
    assert refused.value.details == {"code": "quotation_entity_out_of_scope"}
