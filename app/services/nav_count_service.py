"""The sidebar's waiting-work counts (SH-01, SH-02).

Each number is what its list screen shows, so a badge never disagrees with the list it opens:
pending approvals (`GET /approvals?status=pending`, `all` tab), unread conversations
(`GET /inbox/threads?filter=unread`) and the caller's open tasks
(`GET /tasks?assignee=<me>&open_only=true`). Read-only: three COUNT queries, no audit, no event.
"""

from __future__ import annotations

from app.core import clock
from app.core.approval_constants import ApprovalStatus, ApprovalTab
from app.core.tenancy import TenantContext
from app.repositories.approval import ApprovalRepository
from app.repositories.message import MessageThreadRepository
from app.repositories.records import TaskFilters, TaskRecordRepository
from app.schemas.nav_counts import NavCountsRead
from app.services.subject_access import SubjectAccess


class NavCountService:
    def __init__(
        self,
        ctx: TenantContext,
        approvals: ApprovalRepository,
        threads: MessageThreadRepository,
        tasks: TaskRecordRepository,
        access: SubjectAccess,
    ) -> None:
        self._ctx = ctx
        self._approvals = approvals
        self._threads = threads
        self._tasks = tasks
        self._access = access

    async def counts(self) -> NavCountsRead:
        approvals = await self._approvals.tab_counts(
            status=ApprovalStatus.PENDING.value, automation=None, now=clock.now()
        )
        # Only tasks on records this role may read, as `TaskService.list` does.
        # No signed-in person means nobody's tasks: never fall back to everyone's.
        tasks = 0
        if self._ctx.actor_id is not None:
            tasks = await self._tasks.count(
                TaskFilters(
                    assignee_id=self._ctx.actor_id,
                    open_only=True,
                    record_types=[t.value for t in self._access.readable()],
                )
            )
        return NavCountsRead(
            approvals=approvals[ApprovalTab.ALL],
            inbox=await self._threads.count(unread=True, archived=False),
            tasks=tasks,
        )
