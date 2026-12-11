"""Draft with AI per-kind permission (#879, ADR 0456 "Draft with AI"): a kind needs the permission
of the route that saves its form (its manual twin). Pure: the table, the filtered kinds list and
the routes' gate set."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, NoReturn, cast

import pytest

from app.ai.drafts.kinds import KINDS, DraftKind
from app.core.ai_assist_constants import AIDraftStatus
from app.core.constants import ActorType, Role
from app.core.exceptions import PermissionDeniedError
from app.core.permissions import ROLE_PERMISSIONS, Permission, permissions_for
from app.core.tenancy import TenantContext
from app.schemas.ai_draft import AIDraftCreate, AIDraftOutcome, DraftSource
from app.services import ai_draft_service
from app.services.ai_draft_service import DRAFT_PERMISSIONS, AIDraftService, kinds

TW, MW, FW, SM = (
    Permission.TRADE_WRITE,
    Permission.MASTER_WRITE,
    Permission.FINANCE_WRITE,
    Permission.SETTINGS_MANAGE,
)

# The table of #879 §2 (plus `lc_application`, approved on #879: `POST /letters-of-credit` with
# role applicant needs `finance:write`).
TABLE: dict[str, Permission] = {
    "quotation": TW,
    "party": MW,
    "contact": MW,
    "message": TW,
    "sales_order": TW,
    "purchase_order": TW,
    "product": MW,
    "registration": SM,
    "company_profile": SM,
    "shipment_booking": TW,
    "packing_list": TW,
    "product_dg": MW,
    "party_document_requirements": MW,
    "credit_note": FW,
    "price_list": MW,
    "cost_sheet": TW,
    "counter_offer": TW,
    "lc_application": FW,
}


def test_ac6_kind_permissions_table() -> None:
    for kind, spec in KINDS.items():
        assert spec.permission in {TW, MW, FW, SM}, kind
        if kind.value in TABLE:
            assert spec.permission is TABLE[kind.value], kind
    # Every kind on this base is in the table (a new kind must be added here on purpose).
    assert {k.value for k in KINDS} <= set(TABLE)
    assert frozenset(s.permission for s in KINDS.values()) == DRAFT_PERMISSIONS
    assert {TW, MW, FW, SM} == DRAFT_PERMISSIONS
    # `message` is not widened to approvals:decide.
    assert KINDS[DraftKind.MESSAGE].permission is TW


def _listed(permissions: frozenset[Permission] | None) -> list[str]:
    return [k.kind.value for k in kinds(permissions)]


def test_ac6_kinds_filtered() -> None:
    order = [k.value for k in KINDS]
    assert _listed(None) == order
    finance = permissions_for(Role.FINANCE)
    listed = _listed(finance)
    assert listed == [k for k in order if KINDS[DraftKind(k)].permission in finance]
    assert "credit_note" in listed
    assert "lc_application" in listed
    assert not {"party", "quotation", "price_list", "registration"} & set(listed)
    assert _listed(frozenset({FW})) == listed  # finance's only draft permission
    for role in (Role.SALES, Role.OPERATIONS, Role.PURCHASING):
        got = set(_listed(permissions_for(role)))
        assert {"quotation", "party", "price_list", "message", "product"} <= got, role
        assert not {"credit_note", "lc_application", "registration", "company_profile"} & got
    admin = set(_listed(permissions_for(Role.ADMIN)))
    assert {"registration", "company_profile", "quotation", "party"} <= admin
    assert not {"credit_note", "lc_application"} & admin
    assert _listed(permissions_for(Role.OWNER)) == order
    assert _listed(permissions_for(Role.VIEWER)) == []
    assert _listed(frozenset()) == []
    # A custom role gets exactly what its permissions allow.
    assert _listed(frozenset({SM})) == ["registration", "company_profile"]


# ---------------------------------------------------------------- every role x every kind (#879 review)

# What each fixed role may draft: the kinds whose save route its permissions allow.
_TRADE_ROLE = {
    "quotation",
    "party",
    "contact",
    "message",
    "sales_order",
    "purchase_order",
    "product",
    "shipment_booking",
    "packing_list",
    "product_dg",
    "party_document_requirements",
    "price_list",
    "cost_sheet",  # --- #878
    "counter_offer",  # --- #878
}
_SETTINGS = {"registration", "company_profile"}
_FINANCE = {"credit_note", "lc_application"}
EXPECTED: dict[Role, set[str]] = {
    Role.OWNER: _TRADE_ROLE | _SETTINGS | _FINANCE,
    Role.ADMIN: _TRADE_ROLE | _SETTINGS,
    Role.SALES: set(_TRADE_ROLE),
    Role.OPERATIONS: set(_TRADE_ROLE),
    Role.PURCHASING: set(_TRADE_ROLE),
    Role.FINANCE: set(_FINANCE),
    Role.VIEWER: set(),
}


class _TouchedError(Exception):
    """Raised by a stub: the call got past the kind check and reached a dependency."""


class _Boom:
    """A dependency that must not be used before the kind check: any use raises `_TouchedError`."""

    def __call__(self, *a: object, **kw: object) -> NoReturn:
        raise _TouchedError

    def __getattr__(self, name: str) -> NoReturn:
        raise _TouchedError


def _service(role: Role) -> AIDraftService:
    boom = cast(Any, _Boom())
    return AIDraftService(
        TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4()),
        boom,
        storage=boom,
        reader=boom,
        products=boom,
        price_lists=boom,
        permissions=permissions_for(role),
        policy=None,
        user_id=uuid.uuid4(),
        ocr=boom,
        vision_reader=boom,
        hs_reader=boom,
    )


def test_expected_covers_every_role_and_kind() -> None:
    assert set(EXPECTED) == set(ROLE_PERMISSIONS)
    assert len(EXPECTED) == 7
    assert set().union(*EXPECTED.values()) == {k.value for k in KINDS}


@pytest.mark.parametrize("kind", list(KINDS), ids=lambda k: k.value)
@pytest.mark.parametrize("role", list(ROLE_PERMISSIONS), ids=lambda r: r.value)
async def test_every_role_and_kind(
    role: Role, kind: DraftKind, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed = kind.value in EXPECTED[role]
    assert (kind.value in {k.kind.value for k in kinds(permissions_for(role))}) is allowed
    svc = _service(role)
    # create: the check is the first statement, before any session, read or model call.
    data = AIDraftCreate(kind=kind, source=DraftSource(text="Acme GmbH, Berlin"))
    if allowed:
        with pytest.raises(_TouchedError):
            await svc.create(data)
    else:
        with pytest.raises(PermissionDeniedError) as denied:
            await svc.create(data)
        assert denied.value.details == {"code": "draft_kind_forbidden"}
    # outcome: the caller's own stored draft of this kind (404 first), then the kind check.
    _stub_rows(monkeypatch, kind.value)
    outcome = AIDraftOutcome(status="discarded")
    if allowed:
        with pytest.raises(_TouchedError):  # past the check: the row is decided and flushed
            await svc.outcome(uuid.uuid4(), outcome)
    else:
        with pytest.raises(PermissionDeniedError) as denied:
            await svc.outcome(uuid.uuid4(), outcome)
        assert denied.value.details == {"code": "draft_kind_forbidden"}


def _stub_rows(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(), kind=kind, status=AIDraftStatus.OFFERED.value, fields_offered=0
    )

    class Rows:
        def __init__(self, _s: object) -> None:
            pass

        async def mine(self, _draft_id: uuid.UUID, _user_id: uuid.UUID) -> SimpleNamespace:
            return row

        async def flush(self) -> NoReturn:
            raise _TouchedError

    @asynccontextmanager
    async def session(_ctx: object, _sessions: object) -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(ai_draft_service, "AIDraftRepository", Rows)
    monkeypatch.setattr(ai_draft_service, "tenant_session", session)


@pytest.mark.parametrize("role", list(ROLE_PERMISSIONS), ids=lambda r: r.value)
async def test_outcome_refuses_a_kind_kinds_does_not_know(
    role: Role, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored draft of a kind `KINDS` no longer has is refused, never let through (#879)."""
    _stub_rows(monkeypatch, "retired_kind")
    with pytest.raises(PermissionDeniedError) as denied:
        await _service(role).outcome(uuid.uuid4(), AIDraftOutcome(status="discarded"))
    assert denied.value.details == {"code": "draft_kind_forbidden"}
    assert denied.value.context["kind"] == "retired_kind"
