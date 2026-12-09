"""Manage EximFlow platform operators (#168, ADR 0269); there is no write route yet.

uv run python scripts/ops_operators.py grant <email> --role operator|reviewer [--note TEXT]
uv run python scripts/ops_operators.py revoke <email>
uv run python scripts/ops_operators.py list [--all]

The person must have signed in once (Clerk's `user.created` webhook creates the user). Each grant
and revoke writes one `ops_audit` row (`actor_label` "cli") in the same transaction.
Exit codes: 0 done; 1 refused (already an operator, or not one); 2 no such user.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.platform_ops_constants import NOTE_MAX, OperatorRole
from app.db.session import SessionFactory, SessionMaker
from app.services.platform_ops_service import PlatformOpsService


def note(text: str) -> str:
    value = text.strip()
    if not value:
        raise argparse.ArgumentTypeError("a note can't be blank")
    if len(value) > NOTE_MAX:
        raise argparse.ArgumentTypeError(f"a note is at most {NOTE_MAX} characters")
    return value


def email(text: str) -> str:
    value = text.strip().lower()
    if "@" not in value or len(value) > 320:
        raise argparse.ArgumentTypeError(f"not an email address: {text}")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manage EximFlow platform operators.")
    commands = parser.add_subparsers(dest="command", required=True)
    grant = commands.add_parser("grant", help="Make a signed-up person a platform operator.")
    grant.add_argument("email", type=email)
    grant.add_argument("--role", type=OperatorRole, choices=list(OperatorRole), required=True)
    grant.add_argument("--note", type=note, default=None)
    revoke = commands.add_parser("revoke", help="Revoke a platform operator.")
    revoke.add_argument("email", type=email)
    listing = commands.add_parser("list", help="List platform operators.")
    listing.add_argument("--all", action="store_true", help="Include revoked operators.")
    return parser.parse_args(argv)


async def main(argv: Sequence[str] | None = None, *, sessions: SessionMaker | None = None) -> int:
    args = parse_args(argv)
    service = PlatformOpsService(sessions or SessionFactory, get_settings())
    try:
        if args.command == "grant":
            row = await service.grant(args.email, args.role, note=args.note)
            print(row.model_dump_json(indent=2))
        elif args.command == "revoke":
            row = await service.revoke(args.email)
            print(row.model_dump_json(indent=2))
        else:
            for item in await service.list_operators(include_revoked=args.all):
                print(item.model_dump_json())
    except NotFoundError as exc:
        print(exc.message, file=sys.stderr)
        return 2
    except ConflictError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
