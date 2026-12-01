"""The one kind of outbox item that carries no approval: a notification email from EximFlow to a
member of the workspace about their own work (ADR 0076 §5). Invariant tests that say "nothing
leaves without an approval" hold every other item to that rule and these to a narrower one: they go
only to an active member's address, through the system mailer, with nothing but the notification's
own text."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import MembershipStatus
from app.core.record_constants import NOTIFICATION_EMAIL_KIND
from app.models.membership import Membership
from app.models.outbox import OutboxItem
from app.models.user import User

# What `notification_rules` and the daily digest put in the payload, and nothing else.
PAYLOAD_FIELDS = frozenset({"to", "subject", "body_text", "summary", "notification_id"})


async def active_member_emails(s: AsyncSession) -> frozenset[str]:
    """Emails of the workspace's active members (the session's tenant, under RLS)."""
    stmt = (
        select(func.lower(User.email))
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.status == MembershipStatus.ACTIVE.value)
    )
    return frozenset((await s.execute(stmt)).scalars())


def split_member_notifications(
    items: Iterable[OutboxItem], members: frozenset[str]
) -> list[OutboxItem]:
    """Check every notification email in `items` and return the other items, which still owe an
    approval."""
    rest: list[OutboxItem] = []
    for item in items:
        if item.kind != NOTIFICATION_EMAIL_KIND:
            rest.append(item)
            continue
        assert item.approval_id is None, "a notification email never needs an approval"
        assert str(item.payload["to"]).lower() in members, "notification email to a non-member"
        assert set(item.payload) <= PAYLOAD_FIELDS, sorted(item.payload)
    return rest
