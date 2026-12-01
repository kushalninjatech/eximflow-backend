from __future__ import annotations

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.core.constants import TaskQueueName
from app.core.tenancy import NoTenantContextError, TenantContext
from app.workers.base import TENANT_KWARG
from app.workers.tasks import ping


def test_tenant_task_refuses_to_run_without_context() -> None:
    with pytest.raises(NoTenantContextError):
        ping()


def test_tenant_task_runs_inside_its_context(tenant_a: TenantContext) -> None:
    assert ping(**{TENANT_KWARG: tenant_a.model_dump(mode="json")}) == str(tenant_a.tenant_id)


async def test_task_queue_records_tenant_and_queue(tenant_a: TenantContext) -> None:
    q = FakeTaskQueue()
    task_id = await q.enqueue("eximflow.ping", tenant_a, {}, queue=TaskQueueName.AI_FAST)
    assert q.enqueued[0].id == task_id
    assert q.enqueued[0].ctx == tenant_a
    assert q.enqueued[0].queue is TaskQueueName.AI_FAST
