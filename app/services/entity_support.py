"""Choosing the legal entity of a new record (ADR 0130), shared by the services that accept one."""

from __future__ import annotations

import uuid

from app.core import copy
from app.core.exceptions import UnprocessableError
from app.repositories.entity import LegalEntityRepository


async def resolve_entity(entities: LegalEntityRepository, entity_id: uuid.UUID | None) -> uuid.UUID:
    """The entity a new record goes to: the one given (it must be live, 422 otherwise), else the
    caller's chosen entity, else the workspace's default entity. A restricted member writing
    outside their entities is refused at flush (403, `app.db.entities`)."""
    if entity_id is None:
        return await entities.current_id()
    entity = await entities.get_live(entity_id)
    if entity is None:
        raise UnprocessableError(
            copy.ENTITIES["not_found"],
            details={"code": "entity_not_found", "entity_id": str(entity_id)},
        )
    return entity.id
