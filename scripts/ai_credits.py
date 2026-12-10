"""AI credits for the owner (#711, ADR 0702), from the command line.

uv run python scripts/ai_credits.py rates
uv run python scripts/ai_credits.py set-rate --meter METER --credits-per-unit X [--from ISO] [--note TEXT]
uv run python scripts/ai_credits.py grant --workspace SLUG --amount X --reason TEXT [--key KEY]
uv run python scripts/ai_credits.py requests [--status open|granted|declined]

`set-rate` inserts a new effective-dated row into the rate card with the migration (owner) role,
because the app role may only read it; it charges usage from `--from` (default now) and never
changes past debits. `grant` tops a workspace up (ledger label "cli", one `ops_audit` row with
actor "cli"); `--key` makes a repeat run a no-op. Exit codes: 0 done; 1 refused (the rate
already exists for that time); 2 bad input (meter, amount, time, unknown workspace).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.core.ai_credits import CREDIT_PLACES, MAX_CREDIT, CreditRequestStatus
from app.core.ai_usage import Meter
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.db.session import SessionFactory, SessionMaker, create_engine
from app.models.ai_credits import AICreditRate
from app.schemas.ai_credits_ops import (
    OpsCreditChange,
    OpsCreditRateRead,
)
from app.services.ai_credit_ops_service import AICreditOpsService

NOTE_MAX = 500


def _decimal(text: str) -> Decimal:
    try:
        value = Decimal(text.strip())
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from exc
    if not value.is_finite() or value != value.quantize(CREDIT_PLACES):
        raise argparse.ArgumentTypeError("use a plain number with at most 4 decimal places")
    return value


def amount(text: str) -> Decimal:
    value = _decimal(text)
    if not 0 < value <= MAX_CREDIT:
        raise argparse.ArgumentTypeError(f"an amount is more than 0 and at most {MAX_CREDIT:,}")
    return value


def rate(text: str) -> Decimal:
    value = _decimal(text)
    if value < 0 or value > MAX_CREDIT:
        raise argparse.ArgumentTypeError(f"a rate is 0 or more and at most {MAX_CREDIT:,}")
    return value


def when(text: str) -> datetime:
    try:
        value = datetime.fromisoformat(text.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an ISO date or time: {text}") from exc
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def text_arg(text: str) -> str:
    value = text.strip()
    if not value or len(value) > NOTE_MAX:
        raise argparse.ArgumentTypeError(f"text must be 1 to {NOTE_MAX} characters")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AI credits: rates, grants and requests.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("rates", help="Show the rate card.")
    set_rate = commands.add_parser("set-rate", help="Add an effective-dated rate for a meter.")
    set_rate.add_argument("--meter", type=Meter, choices=list(Meter), required=True)
    set_rate.add_argument("--credits-per-unit", type=rate, required=True)
    set_rate.add_argument("--from", dest="effective_from", type=when, default=None)
    set_rate.add_argument("--note", type=text_arg, default=None)
    grant = commands.add_parser("grant", help="Top a workspace up with credits.")
    grant.add_argument("--workspace", required=True, help="the workspace slug")
    grant.add_argument("--amount", type=amount, required=True)
    grant.add_argument("--reason", type=text_arg, required=True)
    grant.add_argument("--key", type=text_arg, default=None, help="makes a repeat run a no-op")
    requests = commands.add_parser("requests", help="List top-up requests across workspaces.")
    requests.add_argument(
        "--status",
        type=CreditRequestStatus,
        choices=list(CreditRequestStatus),
        default=CreditRequestStatus.OPEN,
    )
    args = parser.parse_args(argv)
    if (
        args.command == "set-rate"
        and args.effective_from is not None
        and args.effective_from < clock.now()
    ):
        parser.error("--from can't be in the past: past debits never change (ADR 0702)")
    return args


async def set_rate(
    sessions: SessionMaker,
    meter: Meter,
    credits_per_unit: Decimal,
    *,
    effective_from: datetime | None = None,
    note: str | None = None,
) -> OpsCreditRateRead:
    """Insert a rate row (needs the owner role's sessions). IntegrityError when the meter
    already has a rate for exactly that time."""
    async with sessions() as session, session.begin():
        row = AICreditRate(
            meter=meter.value,
            credits_per_unit=credits_per_unit,
            effective_from=effective_from or clock.now(),
            note=note,
        )
        session.add(row)
        await session.flush()
        return OpsCreditRateRead.model_validate(row)


async def main(
    argv: Sequence[str] | None = None,
    *,
    sessions: SessionMaker | None = None,
    migrate_sessions: SessionMaker | None = None,
) -> int:
    args = parse_args(argv)
    service = AICreditOpsService(sessions or SessionFactory)
    try:
        if args.command == "rates":
            rates = await service.rates()
            for item in rates.current:
                print(item.model_dump_json())
        elif args.command == "set-rate":
            row = await _set_rate_cli(args, migrate_sessions)
            print(row.model_dump_json(indent=2))
        elif args.command == "grant":
            workspace = await service.target_by_slug(args.workspace)
            change = OpsCreditChange(kind="top_up", amount=args.amount, reason=args.reason)
            key = args.key or f"cli-{uuid.uuid4()}"
            entry, _created = await service.change(
                None, workspace.tenant_id, change, idempotency_key=key, actor_label="cli"
            )
            print(entry.model_dump_json(indent=2))
        else:
            for request in await service.list_requests(args.status, limit=200):
                print(request.model_dump_json())
    except AppError as exc:
        print(exc.message, file=sys.stderr)
        return 2
    except IntegrityError:
        print("That meter already has a rate for exactly that time.", file=sys.stderr)
        return 1
    return 0


async def _set_rate_cli(
    args: argparse.Namespace, migrate_sessions: SessionMaker | None
) -> OpsCreditRateRead:
    if migrate_sessions is not None:
        return await set_rate(
            migrate_sessions,
            args.meter,
            args.credits_per_unit,
            effective_from=args.effective_from,
            note=args.note,
        )
    engine = create_engine(get_settings(), migrate=True)
    try:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        return await set_rate(
            factory,
            args.meter,
            args.credits_per_unit,
            effective_from=args.effective_from,
            note=args.note,
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
