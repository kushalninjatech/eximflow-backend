"""Background task interface. Services enqueue through this, never through Celery directly."""

from __future__ import annotations

from typing import Protocol

from pydantic import JsonValue

from app.core.constants import TaskQueueName
from app.core.tenancy import TenantContext


class TaskQueue(Protocol):
    async def enqueue(
        self,
        task: str,
        ctx: TenantContext,
        payload: dict[str, JsonValue],
        *,
        queue: TaskQueueName = TaskQueueName.DEFAULT,
    ) -> str:
        """Enqueue `task` for `ctx`'s tenant and return the task id."""
        ...
