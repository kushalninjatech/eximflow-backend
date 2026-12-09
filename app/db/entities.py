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

Linked-scope models (#618) have no `entity_id`; they register a predicate with
`register_linked_scope` and are kept only when every record they link to is in scope (#613's rule,
`linked_in_scope`), so the same listener filters them.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Sequence
from typing import Any

from sqlalchemy import ColumnElement, FetchedValue, ForeignKey, event, or_, select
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


type LinkBuilder = Callable[[Any, tuple[uuid.UUID, ...]], ColumnElement[bool]]

# Models without `entity_id` that are scoped through the records they link to (#618).
_LINKED_SCOPE: dict[type[Any], LinkBuilder] = {}


def linked_in_scope(
    allowed: Sequence[uuid.UUID], *links: tuple[Any, Any]
) -> list[ColumnElement[bool]]:
    """A row of a table without an entity is kept only when every record it links to is in
    scope (an unset link is fine). ADR 0130 §3, #613."""
    return [
        or_(
            column.is_(None),
            column.in_(select(model.id).where(model.entity_id.in_(allowed))),
        )
        for column, model in links
    ]


def register_linked_scope(model: type[Any], build: LinkBuilder) -> None:
    """Filter `model` for restricted members with `build(cls, allowed)` (cls may be an alias)."""
    _LINKED_SCOPE[model] = build


def _linked_criteria(model: type[Any], build: LinkBuilder, allowed: tuple[uuid.UUID, ...]) -> Any:
    # A function per model, so the lambda closes over `build` and `allowed` only (SQLAlchemy
    # caches the lambda's SQL and binds `allowed` per call).
    return with_loader_criteria(model, lambda cls: build(cls, allowed), include_aliases=True)


def scope_options(allowed: tuple[uuid.UUID, ...]) -> list[Any]:
    """The loader criteria for a member limited to `allowed`: entity-scoped models plus every
    registered linked-scope model."""
    options: list[Any] = [
        with_loader_criteria(
            EntityScopedMixin,
            lambda cls: cls.entity_id.in_(allowed),
            include_aliases=True,
        )
    ]
    options.extend(
        _linked_criteria(model, build, allowed) for model, build in _LINKED_SCOPE.items()
    )
    return options


@event.listens_for(Session, "do_orm_execute")
def _filter_entities(state: ORMExecuteState) -> None:
    scope = entity_scope(state.session)
    if scope is None or not state.is_select:
        return
    if state.is_column_load or state.is_relationship_load:
        return
    if state.execution_options.get(ENTITY_SCOPE_OPTION, True) is False:
        return
    state.statement = state.statement.options(*scope_options(tuple(sorted(scope))))


@event.listens_for(Session, "after_flush")
def _guard_entity_writes(session: Session, _: Any) -> None:
    scope = entity_scope(session)
    if scope is None:
        return
    for obj in session.new:
        if isinstance(obj, EntityScopedMixin) and obj.entity_id not in scope:
            raise EntityForbiddenError(obj.entity_id)
