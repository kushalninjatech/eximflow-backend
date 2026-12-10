"""The seat limit at the point a member is added (#717, ADR 0763).

Seats are the one limit enforced outside the AI usage meters. Owner rule: never block a user by
default. No cap (the default) lets everything through; a cap in `alert_only` mode lets the invite
through and records `usage_limits.seat_limit_exceeded` (and a warning log) so the owner and the
operator are told; only a cap in `pause` mode refuses (409 `seat_limit_reached`).
"""

from __future__ import annotations

from app.core import copy
from app.core.exceptions import ConflictError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.core.usage_limits import SEATS, LimitMode, number_text
from app.repositories.activity import EventRepository
from app.repositories.usage_limits import UsageLimitRepository

log = get_logger("usage_limits")

SEAT_LIMIT_CODE = "seat_limit_reached"
SEAT_EXCEEDED_EVENT = "usage_limits.seat_limit_exceeded"


async def check_seat_available(
    ctx: TenantContext, limits: UsageLimitRepository, events: EventRepository, *, taken: int
) -> None:
    """`taken` = active members plus live invitations. Raises only in `pause` mode."""
    effective = (await limits.effective())[SEATS]
    cap = effective.limit.limit
    if cap is None or taken + 1 <= cap:
        return
    text = number_text(cap)
    if effective.limit.mode is LimitMode.PAUSE:
        raise ConflictError(
            copy.USAGE_LIMITS["seat_limit_reached"].format(limit=text),
            details={"code": SEAT_LIMIT_CODE, "limit": text},
        )
    await events.append(
        ctx,
        type=SEAT_EXCEEDED_EVENT,
        subject_type="workspace",
        subject_id=ctx.tenant_id,
        payload={"limit": text, "members_and_invitations": taken + 1, "source": effective.source},
    )
    log.warning("seat_limit_exceeded", limit=text, taken=taken + 1)
