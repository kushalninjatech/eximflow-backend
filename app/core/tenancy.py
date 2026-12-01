"""Who is acting, for which tenant. Set from the JWT (api) or task headers (worker)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from pydantic import BaseModel, ConfigDict

from app.core.constants import ActorType


class TenantContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: uuid.UUID
    actor_type: ActorType
    actor_id: uuid.UUID | None = None
    request_id: str | None = None


class NoTenantContextError(RuntimeError):
    pass


_current: ContextVar[TenantContext | None] = ContextVar("tenant_context", default=None)


def current() -> TenantContext:
    ctx = _current.get()
    if ctx is None:
        raise NoTenantContextError("no tenant context is set")
    return ctx


def current_or_none() -> TenantContext | None:
    return _current.get()


@contextmanager
def use(ctx: TenantContext) -> Iterator[TenantContext]:
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)
