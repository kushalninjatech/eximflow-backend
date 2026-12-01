"""Task base classes. Tenant tasks refuse to run without a tenant context."""

from __future__ import annotations

from typing import Any

from celery import Task

from app.core import tenancy
from app.core.tenancy import NoTenantContextError, TenantContext

TENANT_KWARG = "tenant_ctx"


class TenantTask(Task):  # type: ignore[misc]
    """Runs the task body inside the `TenantContext` passed by `TaskQueue.enqueue`."""

    abstract = True

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raw = kwargs.pop(TENANT_KWARG, None)
        if raw is None:
            raise NoTenantContextError(f"task {self.name} was enqueued without a tenant context")
        ctx = TenantContext.model_validate(raw)
        with tenancy.use(ctx):
            return super().__call__(*args, **kwargs)


class SystemTask(Task):  # type: ignore[misc]
    """Cell-level housekeeping (timer scans, outbox sweeps). Never touches tenant rows
    directly; it fans out tenant tasks instead."""

    abstract = True
