"""The money module subscribes to the customs module's declaration events (ADR 0104 amendment 2)
and ignores events that name no declaration or shipment."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.services import customs_links


@pytest.fixture(autouse=True)
def isolated_hooks() -> Iterator[None]:
    saved = dict(event_hooks._hooks)
    yield
    event_hooks._hooks.clear()
    event_hooks._hooks.update(saved)


def test_install_subscribes_to_declaration_changes() -> None:
    customs_links.install()
    customs_links.install()  # idempotent
    types, hook = event_hooks._hooks[customs_links.HOOK_NAME]
    assert types == {
        "customs_declaration.created",
        "customs_declaration.updated",
        "customs_declaration.event_recorded",
        "customs_declaration.cancelled",
    }
    assert hook is customs_links._hook


@pytest.mark.parametrize(
    ("subject_id", "payload"),
    [
        (None, {"shipment_id": str(uuid.uuid4())}),
        (uuid.uuid4(), {}),
        (uuid.uuid4(), {"shipment_id": 7}),
    ],
)
async def test_events_without_a_declaration_or_shipment_are_ignored(
    subject_id: uuid.UUID | None, payload: dict[str, object]
) -> None:
    event = DomainEvent(
        type="customs_declaration.updated",
        subject_type="customs_declaration",
        subject_id=subject_id,
        payload=payload,
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    # No scope is touched: the hook returns before building anything.
    await customs_links._hook(None, ctx, event)  # type: ignore[arg-type]
