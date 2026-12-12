"""Tasks on any record (TSK-01, TSK-02, SHP-03k): my tasks, team tasks, a record's tasks.

One API for every record (ADR 0081: the former `/shipments/{id}/tasks` routes are gone; a
shipment's tasks are `GET /tasks?subject_type=shipment&subject_id=…`). Writes take `If-Match` (the
task's ETag); a shipment task is still written through the shipment coordinator (ADR 0075).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status
from pydantic import AwareDatetime

from app.api.deps import get_current_user, get_task_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.shipment_constants import TaskStatus
from app.core.subjects import SubjectType
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.records import (
    ChecklistItemCreate,
    ChecklistItemUpdate,
    TaskCreate,
    TaskRead,
    TaskUpdate,
)
from app.services.task_service import TaskListQuery, TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])

Service = Annotated[TaskService, Depends(get_task_service)]
IfMatch = Annotated[str | None, Header()]


def _etag(response: Response, task: TaskRead) -> TaskRead:
    response.headers["ETag"] = etag_for(task.version)
    return task


@router.get(
    "",
    response_model=Page[TaskRead],
    summary="My tasks, team tasks or a record's tasks",
    openapi_extra=screens("SHP-03k", "TSK-01"),
)
async def list_tasks(
    service: Service,
    current: Annotated[CurrentUser, Depends(get_current_user)],
    assignee: Annotated[
        str | None,
        Query(
            description="`me`, `none` (unassigned) or a user id; omitted: everyone's.",
            pattern=r"^(me|none|[0-9a-fA-F-]{36})$",
        ),
    ] = None,
    status_: Annotated[list[TaskStatus] | None, Query(alias="status")] = None,
    open_only: Annotated[bool, Query(alias="open")] = False,
    due_before: AwareDatetime | None = None,
    subject_type: SubjectType | None = None,
    subject_id: uuid.UUID | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[TaskRead]:
    who: uuid.UUID | None = None
    if assignee == "me":
        who = current.user_id
    elif assignee not in (None, "none"):
        who = uuid.UUID(assignee)
    return await service.list(
        TaskListQuery(
            assignee=who,
            unassigned=assignee == "none",
            statuses=status_ or [],
            open_only=open_only,
            due_before=due_before,
            subject_type=subject_type,
            subject_id=subject_id,
            include_archived=include_archived,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=screens("SHP-03k", "TSK-02"),
)
async def create_task(body: TaskCreate, response: Response, service: Service) -> TaskRead:
    return _etag(response, await service.create(body))


@router.get("/{task_id}", response_model=TaskRead, openapi_extra=screens("SHP-03k", "TSK-02"))
async def get_task(task_id: uuid.UUID, response: Response, service: Service) -> TaskRead:
    return _etag(response, await service.get(task_id))


@router.patch("/{task_id}", response_model=TaskRead, openapi_extra=screens("SHP-03k", "TSK-02"))
async def update_task(
    task_id: uuid.UUID,
    body: TaskUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> TaskRead:
    task = await service.update(task_id, body, expected_version=parse_if_match(if_match))
    return _etag(response, task)


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Archive a task",
    openapi_extra=screens("SHP-03k", "TSK-02"),
)
async def archive_task(task_id: uuid.UUID, service: Service, if_match: IfMatch = None) -> None:
    await service.archive(task_id, expected_version=parse_if_match(if_match))


@router.post(
    "/{task_id}/restore",
    response_model=TaskRead,
    summary="Restore an archived task",
    openapi_extra=screens("SHP-03k", "TSK-02"),
)
async def restore_task(task_id: uuid.UUID, response: Response, service: Service) -> TaskRead:
    return _etag(response, await service.restore(task_id))


@router.post(
    "/{task_id}/checklist-items",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a checklist item",
    openapi_extra=screens("SHP-03k", "TSK-02"),
)
async def add_checklist_item(
    task_id: uuid.UUID,
    body: ChecklistItemCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> TaskRead:
    task = await service.add_item(task_id, body, expected_version=parse_if_match(if_match))
    return _etag(response, task)


@router.patch(
    "/{task_id}/checklist-items/{checklist_item_id}",
    response_model=TaskRead,
    summary="Rename, tick or move a checklist item",
    openapi_extra=screens("SHP-03k", "TSK-02"),
)
async def update_checklist_item(
    task_id: uuid.UUID,
    checklist_item_id: uuid.UUID,
    body: ChecklistItemUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> TaskRead:
    task = await service.update_item(
        task_id, checklist_item_id, body, expected_version=parse_if_match(if_match)
    )
    return _etag(response, task)


@router.delete(
    "/{task_id}/checklist-items/{checklist_item_id}",
    response_model=TaskRead,
    summary="Remove a checklist item",
    openapi_extra=screens("SHP-03k", "TSK-02"),
)
async def remove_checklist_item(
    task_id: uuid.UUID,
    checklist_item_id: uuid.UUID,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> TaskRead:
    task = await service.remove_item(
        task_id, checklist_item_id, expected_version=parse_if_match(if_match)
    )
    return _etag(response, task)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 680
