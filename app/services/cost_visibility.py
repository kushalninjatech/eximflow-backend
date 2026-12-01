"""Cost visibility for documents (ADR 0025, ADR 0089 amendment 1): a document that shows what we
pay suppliers (a supplier PO, anything belonging to a purchase order) is read only by roles that
may see costs (`can_see_costs`: finance, or anyone who writes trade data). Lists and searches leave
such documents out for everyone else; reading one is 403 `costs_hidden`."""

from __future__ import annotations

import uuid

from app.core import copy
from app.core.exceptions import PermissionDeniedError
from app.repositories.cost_documents import CostDocumentRepository


def costs_hidden() -> PermissionDeniedError:
    return PermissionDeniedError(copy.COMPOSE["costs_hidden"], details={"code": "costs_hidden"})


async def ensure_document_visible(
    repo: CostDocumentRepository, document_id: uuid.UUID, *, costs_visible: bool
) -> None:
    if costs_visible:
        return
    if await repo.is_cost_bearing(document_id):
        raise costs_hidden()
