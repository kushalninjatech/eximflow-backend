"""Portal session rules that need no database (ADR 0410 §5): what a row means for a Clerk user,
the capabilities table per kind, and refusals decided before any lookup."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.clients.auth.base import Principal
from app.core import clock
from app.core.constants import ActorType, ExternalUserKind
from app.core.exceptions import PermissionDeniedError
from app.core.portal import CAPABILITIES, LAST_SEEN_EVERY, PortalErrorCode, UploadKind
from app.core.shipment_constants import MilestoneCode
from app.models.external_user import ExternalUser
from app.services.portal_session_service import (
    EmailCache,
    PortalSessionService,
    _State,
    state_of,
)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


def _row(**kw: Any) -> ExternalUser:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "party_id": uuid.uuid4(),
        "email": "ops@harbourline-cha.example",
        "name": "Ravi Synthetic",
        "kind": "cha",
        "language": "en",
        "status": "invited",
        "access_mode": "all_for_party",
        "auth_subject": None,
        "archived_at": None,
        "invite_expires_at": None,
    }
    values.update(kw)
    return ExternalUser(**values)


def test_actor_type_external_exists() -> None:
    assert ActorType("external") is ActorType.EXTERNAL


def test_capabilities_by_kind() -> None:
    cha = CAPABILITIES[ExternalUserKind.CHA]
    assert (cha.shipments, cha.orders, cha.invoices, cha.purchase_orders) == (
        True,
        False,
        False,
        False,
    )
    assert cha.upload_kinds == (UploadKind.CHECKLIST, UploadKind.SHIPPING_BILL, UploadKind.OTHER)
    assert cha.milestone_codes == (MilestoneCode.CUSTOMS_CLEARED, MilestoneCode.GATE_IN)

    fwd = CAPABILITIES[ExternalUserKind.FORWARDER]
    assert (fwd.shipments, fwd.orders, fwd.purchase_orders) == (True, False, False)
    assert [str(u) for u in fwd.upload_kinds] == ["bl_draft", "booking_confirmation", "other"]
    assert [str(m) for m in fwd.milestone_codes] == [
        "GATE_IN",
        "LOADED",
        "SAILED",
        "TRANSHIPMENT",
        "ARRIVED",
        "DISCHARGED",
        "DELIVERED",
    ]

    buyer = CAPABILITIES[ExternalUserKind.BUYER]
    assert (buyer.shipments, buyer.orders, buyer.invoices, buyer.purchase_orders) == (
        True,
        True,
        True,
        False,
    )
    assert buyer.upload_kinds == ()
    assert buyer.milestone_codes == ()

    supplier = CAPABILITIES[ExternalUserKind.SUPPLIER]
    assert (supplier.shipments, supplier.orders, supplier.purchase_orders) == (False, False, True)
    assert [str(u) for u in supplier.upload_kinds] == ["coa", "packing_list", "other"]
    assert supplier.milestone_codes == (MilestoneCode.CARGO_READY,)
    assert set(CAPABILITIES) == set(ExternalUserKind)


def test_state_of_rows() -> None:
    with clock.frozen_at(NOW):
        assert state_of(_row(), "user_a") is _State.USABLE
        assert state_of(_row(invite_expires_at=NOW + timedelta(days=1)), "user_a") is (
            _State.USABLE
        )
        # An invitation that has expired while `invited` opens nothing.
        assert state_of(_row(invite_expires_at=NOW), "user_a") is _State.REFUSED
        assert state_of(_row(status="active", auth_subject="user_a"), "user_a") is _State.USABLE
        # Someone else's row never re-links, whatever the address.
        assert state_of(_row(status="active", auth_subject="user_b"), "user_a") is (_State.REFUSED)
        assert state_of(_row(status="suspended"), "user_a") is _State.SUSPENDED
        assert state_of(_row(status="suspended", auth_subject="user_a"), "user_a") is (
            _State.SUSPENDED
        )
        archived = _row(status="active", auth_subject="user_a", archived_at=NOW)
        assert state_of(archived, "user_a") is _State.SUSPENDED


def test_last_seen_window_is_fifteen_minutes() -> None:
    assert timedelta(minutes=15) == LAST_SEEN_EVERY


async def test_a_token_with_an_organization_is_refused_before_any_lookup() -> None:
    def no_sessions() -> Any:
        raise AssertionError("no database lookup for a member session")

    service = PortalSessionService(no_sessions)  # type: ignore[arg-type]
    principal = Principal(provider="clerk", subject="user_a", org_external_id="org_1")
    with pytest.raises(PermissionDeniedError) as err:
        await service.resolve(principal)
    assert err.value.details == {"code": PortalErrorCode.NOT_INVITED.value}


def test_email_cache_remembers_for_a_while() -> None:
    cache = EmailCache(max_entries=2)
    with clock.frozen_at(NOW):
        assert cache.get("user_a") == (False, None)
        cache.put("user_a", "ops@harbourline-cha.example")
        cache.put("user_b", None)
        assert cache.get("user_a") == (True, "ops@harbourline-cha.example")
        assert cache.get("user_b") == (True, None)
        cache.put("user_c", "c@example.test")  # bounded: the oldest goes
        assert cache.get("user_a") == (False, None)
    with clock.frozen_at(NOW + timedelta(seconds=61)):
        assert cache.get("user_b") == (False, None)  # "no such user" is kept a minute
        assert cache.get("user_c") == (True, "c@example.test")
    with clock.frozen_at(NOW + timedelta(minutes=5)):
        assert cache.get("user_c") == (False, None)
