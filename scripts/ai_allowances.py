"""Set a workspace's AI allowance on one meter (ADR 0214), until billing sets them from plans.

uv run python scripts/ai_allowances.py <tenant_id> <meter> <included|none> [--behaviour pause|continue]

`included` is what the plan includes per month in the meter's unit (`none` removes the
allowance: nothing is paused and nothing is overage). The workspace itself chooses `pause` or
`continue` on screen AI-14; `--behaviour` here is for setting up a plan's default. Audited as a
system change in the workspace's own RLS transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation

from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker, tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_usage import AIUsageRepository
from app.schemas.ai_usage import AIUsageMeterRead
from app.services.ai_usage_service import AIUsageService


def included(text: str) -> Decimal | None:
    if text.lower() == "none":
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from exc
    if not value.is_finite() or value < 0:
        raise argparse.ArgumentTypeError("an allowance is zero or more")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Set an AI allowance on one meter.")
    parser.add_argument("tenant", type=uuid.UUID)
    parser.add_argument("meter", type=Meter)
    parser.add_argument("included", type=included)
    parser.add_argument("--behaviour", type=AllowanceBehaviour, default=None)
    return parser.parse_args(argv)


async def set_allowance(
    sessions: SessionMaker,
    tenant_id: uuid.UUID,
    meter: Meter,
    quantity: Decimal | None,
    behaviour: AllowanceBehaviour | None = None,
) -> AIUsageMeterRead:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        service = AIUsageService(ctx, AIUsageRepository(s), AuditRepository(s), EventRepository(s))
        return await service.set_allowance(meter, quantity, behaviour=behaviour)


async def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    view = await set_allowance(
        SessionFactory, args.tenant, args.meter, args.included, args.behaviour
    )
    print(view.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
