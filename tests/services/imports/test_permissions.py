"""Who may import what (ADR 0112 §8): each kind needs the permission creating such a record by
hand needs."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.constants import Role
from app.core.exceptions import PermissionDeniedError
from app.core.integration_constants import ImportKind, ImportTemplateFormat
from app.core.permissions import Permission, permissions_for
from app.core.shipment_constants import Track
from app.schemas.imports import ImportTemplate
from app.services.import_service import ImportService
from app.services.imports.kinds import kinds_for, spec_for
from app.services.shipments.proposals import OpeningBalanceRecorded

K = ImportKind
MASTER = {K.PARTIES, K.PRODUCTS, K.CONTACTS, K.PRICE_LISTS}
TRADE = {K.OPEN_ORDERS, K.OPEN_SHIPMENTS, K.OPEN_LCS, K.LEADS}  # leads: #316
FINANCE = {K.OPEN_INVOICES, K.OPEN_REALISATIONS}


@pytest.mark.parametrize(
    ("role", "kinds"),
    [
        (Role.OWNER, MASTER | TRADE | FINANCE),
        (Role.ADMIN, MASTER | TRADE),
        (Role.SALES, MASTER | TRADE),
        (Role.OPERATIONS, MASTER | TRADE),
        (Role.PURCHASING, MASTER | TRADE),
        (Role.FINANCE, FINANCE),
        (Role.VIEWER, set()),
    ],
)
def test_kinds_per_role(role: Role, kinds: set[ImportKind]) -> None:
    assert kinds_for(permissions_for(role)) == kinds


def test_every_kind_names_its_permission() -> None:
    assert {spec_for(k).permission for k in K} == {
        Permission.MASTER_WRITE,
        Permission.TRADE_WRITE,
        Permission.FINANCE_WRITE,
    }


def service(role: Role) -> ImportService:
    unused: Any = None
    return ImportService(
        unused,
        unused,
        unused,
        unused,
        unused,
        unused,
        unused,
        unused,
        storage=unused,
        mapper=unused,
        max_bytes=1,
        max_rows=1,
        max_columns=1,
        permissions=permissions_for(role),
    )


def test_templates_follow_the_kind_permission() -> None:
    finance = service(Role.FINANCE)
    template = finance.template(K.OPEN_INVOICES, ImportTemplateFormat.JSON)
    assert isinstance(template, ImportTemplate)
    with pytest.raises(PermissionDeniedError) as exc:
        finance.template(K.OPEN_ORDERS, ImportTemplateFormat.JSON)
    assert exc.value.safe_message == "Your role can't import open orders."
    with pytest.raises(PermissionDeniedError):
        service(Role.SALES).template(K.OPEN_INVOICES, ImportTemplateFormat.XLSX)


async def test_uploads_follow_the_kind_permission() -> None:
    with pytest.raises(PermissionDeniedError):
        await service(Role.FINANCE).create(kind=K.PARTIES, filename="p.csv", data=b"a\n1\n")


def test_the_opening_proposal_sets_parallel_tracks_with_known_states() -> None:
    OpeningBalanceRecorded(states={Track.OPS: "sailed"}, reason="x")
    with pytest.raises(ValidationError):
        OpeningBalanceRecorded(states={Track.SHIPMENT: "closed"}, reason="x")
    with pytest.raises(ValidationError):
        OpeningBalanceRecorded(states={Track.OPS: "flying"}, reason="x")
    with pytest.raises(ValidationError):
        OpeningBalanceRecorded(states={Track.OPS: "sailed"}, reason="")
