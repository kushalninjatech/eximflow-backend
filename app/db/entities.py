"""Legal entities inside a workspace (ADR 0130): the `entity_id` column every transactional header
carries, and the authorisation filter for members limited to some entities.

`entity_id` is filled by the database (`set_entity_id` trigger, migration 0070) when the insert
doesn't give one: from the row's parent, else the caller's chosen entity (`app.entity_id`), else
the workspace's default entity. The ORM fetches it back with the INSERT (`FetchedValue`).

Members limited to entities: `tenant_session` stores their entity ids in `session.info`. Every ORM
SELECT on an entity-scoped model then gets `entity_id IN (...)` (joins, subqueries and
`session.get` included), and a flush that inserts a row of another entity is refused. Code that
must read across entities (aggregates only, e.g. a customer's group-wide credit exposure) opts out
with `.execution_options(entity_scope=False)`. RLS is unchanged: this filter works inside the
tenant, only for restricted members.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy import FetchedValue, ForeignKey, event
from sqlalchemy.orm import Mapped, ORMExecuteState, Session, mapped_column, with_loader_criteria

from app.core import copy
from app.core.exceptions import PermissionDeniedError

# `session.info` key: the entity ids a restricted member may work in (absent = every entity).
ENTITY_SCOPE_KEY = "entity_scope"
# Execution option that lifts the filter for one statement (aggregates across entities).
ENTITY_SCOPE_OPTION = "entity_scope"


class EntityScopedMixin:
    """The legal entity a record belongs to (ADR 0130). Never changes after insert."""

    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="RESTRICT"),
        index=True,
        server_default=FetchedValue(),
    )


class EntityForbiddenError(PermissionDeniedError):
    """A member limited to some entities touched a record of another one (403)."""

    def __init__(self, entity_id: uuid.UUID | None) -> None:
        super().__init__(
            copy.ENTITIES["forbidden"],
            context={"entity_id": str(entity_id)},
            details={"code": "entity_forbidden"},
        )
        self.entity_id = entity_id


def set_entity_scope(session: Session, entity_ids: Collection[uuid.UUID] | None) -> None:
    """Limit this session to `entity_ids` (None: every entity)."""
    if entity_ids is None:
        session.info.pop(ENTITY_SCOPE_KEY, None)
    else:
        session.info[ENTITY_SCOPE_KEY] = frozenset(entity_ids)


def entity_scope(session: Session) -> frozenset[uuid.UUID] | None:
    scope = session.info.get(ENTITY_SCOPE_KEY)
    return scope if isinstance(scope, frozenset) else None


@event.listens_for(Session, "do_orm_execute")
def _filter_entities(state: ORMExecuteState) -> None:
    scope = entity_scope(state.session)
    if scope is None or not state.is_select:
        return
    if state.is_column_load or state.is_relationship_load:
        return
    if state.execution_options.get(ENTITY_SCOPE_OPTION, True) is False:
        return
    allowed = tuple(sorted(scope))
    state.statement = state.statement.options(
        with_loader_criteria(
            EntityScopedMixin,
            lambda cls: cls.entity_id.in_(allowed),
            include_aliases=True,
        )
    )


@event.listens_for(Session, "after_flush")
def _guard_entity_writes(session: Session, _: Any) -> None:
    scope = entity_scope(session)
    if scope is None:
        return
    for obj in session.new:
        if isinstance(obj, EntityScopedMixin) and obj.entity_id not in scope:
            raise EntityForbiddenError(obj.entity_id)
