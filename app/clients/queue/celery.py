from __future__ import annotations

import asyncio

from celery import Celery
from pydantic import JsonValue

from app.core.constants import TaskQueueName
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.workers.base import TENANT_KWARG


class CeleryTaskQueue:
    def __init__(self, app: Celery) -> None:
        self._app = app

    async def enqueue(
        self,
        task: str,
        ctx: TenantContext,
        payload: dict[str, JsonValue],
        *,
        queue: TaskQueueName = TaskQueueName.DEFAULT,
    ) -> str:
        task_id = str(new_id())
        kwargs = {**payload, TENANT_KWARG: ctx.model_dump(mode="json")}
        await asyncio.to_thread(
            self._app.send_task, task, kwargs=kwargs, queue=queue.value, task_id=task_id
        )
        return task_id
