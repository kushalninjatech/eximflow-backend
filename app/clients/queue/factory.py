"""Task queue factory. Celery everywhere except unit tests, which use the fake directly."""

from __future__ import annotations

from functools import lru_cache

from app.clients.queue.base import TaskQueue


@lru_cache
def get_task_queue() -> TaskQueue:
    from app.clients.queue.celery import CeleryTaskQueue
    from app.workers.celery_app import celery_app

    return CeleryTaskQueue(celery_app)
