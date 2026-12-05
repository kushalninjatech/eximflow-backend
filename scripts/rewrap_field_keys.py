"""Re-wrap the data keys of stored encrypted values from one key-encryption provider to another
(ADR 0430), e.g. from the configured keyring to AWS KMS. Dry run unless `--apply`.

uv run python scripts/rewrap_field_keys.py --from local --to aws_kms            # counts only
uv run python scripts/rewrap_field_keys.py --from local --to aws_kms --apply    # re-wrap
uv run python scripts/rewrap_field_keys.py --from local --to aws_kms --tenant <id> --apply

Every encrypted value carries its wrapped data key: ``enc:v1:<kid>:<wrapped DEK>:<ciphertext>``
(`app/db/field_encryption.py`). Re-wrapping unwraps the DEK with the old provider and wraps it with
the new one; the value's ciphertext is not touched, so nothing is decrypted or re-encrypted and no
schema changes. One KMS `Encrypt` per distinct data key, not per value.

Where: every text, JSON and binary column of every tenant table whose value holds ``enc:v1:``
(JSON values are walked, so encrypted strings nested in JSON are found too). Each tenant in its own
RLS transactions (app role), in batches; rows are locked while they are rewritten, and a row's
other columns (``updated_at`` too) are left as they are.

Idempotent: a value already wrapped by the new provider's kind of key is left alone, so the script
can run again (after the app has switched provider, to catch values written in between). A value
the old provider can't unwrap is counted as unreadable, left as it is, and the exit code is 1.

Both providers are built from the environment (FIELD_ENCRYPTION_KEYS for `local`,
FIELD_ENCRYPTION_KMS_KEY_ID/_REGION for `aws_kms`). Runbook (ADR 0430): run the app with
`aws_kms` *and* FIELD_ENCRYPTION_KEYS (old values keep decrypting), run this with `--apply`, run it
again until it reports nothing left, then remove FIELD_ENCRYPTION_KEYS.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import (
    JSON,
    ColumnElement,
    LargeBinary,
    String,
    Table,
    cast,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy import Text as SAText
from sqlalchemy.exc import SQLAlchemyError

import app.models  # noqa: F401 - every table in Base.metadata
from app.clients.kms.aws_kms import is_kms_kid
from app.clients.kms.base import KeyEncryptionKeys, KeyUnavailableError
from app.clients.kms.factory import build_key_encryption_keys
from app.core.config import Settings, get_settings
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.base import Base

# The data-key associated data and the token encoding are the cipher's own (one definition).
from app.db.field_encryption import _DEK_AAD, PREFIX, _b64d, _b64e
from app.db.session import SessionFactory, SessionMaker, system_session, tenant_session
from app.models.tenant import Tenant

PROVIDERS = ("local", "fake", "aws_kms")
BATCH = 500


class RewrapAbortedError(Exception):
    """The new provider could not wrap a data key: nothing more is written."""


@dataclass
class Counts:
    """Per `table.column`: values to re-wrap (dry run) or re-wrapped (apply), already on the new
    provider, and unreadable with the old one."""

    pending: Counter[str] = field(default_factory=Counter)
    rewrapped: Counter[str] = field(default_factory=Counter)
    already: Counter[str] = field(default_factory=Counter)
    unreadable: Counter[str] = field(default_factory=Counter)
    failed_columns: list[str] = field(default_factory=list)

    def add(self, other: Counts) -> None:
        self.pending.update(other.pending)
        self.rewrapped.update(other.rewrapped)
        self.already.update(other.already)
        self.unreadable.update(other.unreadable)
        self.failed_columns.extend(other.failed_columns)

    def lines(self) -> list[str]:
        where = sorted(
            set(self.pending) | set(self.rewrapped) | set(self.already) | set(self.unreadable)
        )
        return [
            f"  {w}: to_rewrap={self.pending[w]} rewrapped={self.rewrapped[w]} "
            f"already={self.already[w]} unreadable={self.unreadable[w]}"
            for w in where
        ] + [f"  {w}: FAILED (see log)" for w in self.failed_columns]


class Rewrapper:
    """Re-wraps tokens; remembers each data key it has seen so it is unwrapped and wrapped once."""

    def __init__(self, source: KeyEncryptionKeys, target: KeyEncryptionKeys, *, to_kms: bool):
        self._source = source
        self._target = target
        self._to_kms = to_kms
        self._done: dict[tuple[str, bytes], tuple[str, bytes] | None] = {}
        self._unreadable: set[tuple[str, bytes]] = set()

    def needs_rewrap(self, kid: str) -> bool:
        return is_kms_kid(kid) != self._to_kms

    def token(self, token: str, where: str, counts: Counts, *, apply: bool) -> str:
        """The token re-wrapped under the new provider (apply), else unchanged; counts it."""
        try:
            kid, wrapped_b64, body_b64 = token[len(PREFIX) :].split(":")
            wrapped = _b64d(wrapped_b64)
        except ValueError:
            counts.unreadable[where] += 1
            return token
        if not self.needs_rewrap(kid):
            counts.already[where] += 1
            return token
        known = (kid, wrapped)
        if known in self._unreadable:
            counts.unreadable[where] += 1
            return token
        if known not in self._done:
            try:
                dek = self._source.unwrap(kid, wrapped, aad=_DEK_AAD)
            except KeyUnavailableError:
                self._unreadable.add(known)
                counts.unreadable[where] += 1
                return token
            if apply:
                try:
                    self._done[known] = self._target.wrap(dek, aad=_DEK_AAD)
                except KeyUnavailableError as exc:
                    raise RewrapAbortedError(str(exc)) from None
            else:
                self._done[known] = None
        if not apply:
            counts.pending[where] += 1
            return token
        moved = self._done[known]
        if moved is None:  # seen in a dry run by this same instance
            try:
                moved = self._done[known] = self._target.wrap(
                    self._source.unwrap(kid, wrapped, aad=_DEK_AAD), aad=_DEK_AAD
                )
            except KeyUnavailableError as exc:
                raise RewrapAbortedError(str(exc)) from None
        new_kid, new_wrapped = moved
        counts.rewrapped[where] += 1
        return f"{PREFIX}{new_kid}:{_b64e(new_wrapped)}:{body_b64}"

    def value(self, value: Any, where: str, counts: Counts, *, apply: bool) -> Any:
        """`value` with every token in it re-wrapped (strings, bytes, and JSON walked)."""
        if isinstance(value, str):
            return (
                self.token(value, where, counts, apply=apply) if value.startswith(PREFIX) else value
            )
        if isinstance(value, bytes | bytearray | memoryview):
            raw = bytes(value)
            if not raw.startswith(PREFIX.encode()):
                return value
            try:
                text = raw.decode()
            except UnicodeDecodeError:
                counts.unreadable[where] += 1
                return value
            return self.token(text, where, counts, apply=apply).encode()
        if isinstance(value, list):
            return [self.value(v, where, counts, apply=apply) for v in value]
        if isinstance(value, dict):
            return {k: self.value(v, where, counts, apply=apply) for k, v in value.items()}
        return value


# ---------------------------------------------------------------- where encrypted values live


@dataclass(frozen=True)
class Scan:
    table: Table
    columns: tuple[Any, ...]

    def where(self, column: Any) -> str:
        return f"{self.table.name}.{column.name}"


def _matches(column: Any) -> ColumnElement[bool] | None:
    if isinstance(column.type, JSON):
        return cast(column, SAText).contains(PREFIX)
    if isinstance(column.type, LargeBinary):
        return func.substring(column, 1, len(PREFIX)) == literal(PREFIX.encode(), LargeBinary)
    if isinstance(column.type, String):
        return column.startswith(PREFIX)
    return None


def scans() -> list[Scan]:
    """Every tenant table and its columns that can hold an encrypted value."""
    found: list[Scan] = []
    for table in Base.metadata.sorted_tables:
        if "tenant_id" not in table.c:
            continue  # no tenant, no tenant-bound associated data, no encrypted values
        columns = tuple(
            c
            for c in table.c
            if not c.primary_key and c.name != "tenant_id" and _matches(c) is not None
        )
        if columns and table.primary_key.columns:
            found.append(Scan(table, columns))
    return found


async def rewrap_table(
    sessions: SessionMaker,
    ctx: TenantContext,
    scan: Scan,
    rewrapper: Rewrapper,
    *,
    apply: bool,
    batch: int = BATCH,
) -> Counts:
    counts = Counts()
    table = scan.table
    pk = list(table.primary_key.columns)
    keep = {c: c for c in table.c if c.onupdate is not None and c not in scan.columns}
    # RLS already limits the session to this tenant; the explicit filter keeps a table with a
    # missing or wrong policy from being processed (and locked) across tenants.
    own = table.c.tenant_id == ctx.tenant_id
    condition = or_(*(m for c in scan.columns if (m := _matches(c)) is not None))
    last: tuple[Any, ...] | None = None
    while True:
        stmt = select(*pk, *scan.columns).where(own, condition).order_by(*pk).limit(batch)
        if last is not None:
            after = (literal(v, c.type) for c, v in zip(pk, last, strict=True))
            stmt = stmt.where(tuple_(*pk) > tuple_(*after))
        if apply:
            stmt = stmt.with_for_update()
        async with tenant_session(ctx, sessions) as s:
            rows = (await s.execute(stmt)).all()
            for row in rows:
                key = tuple(row[: len(pk)])
                changes: dict[Any, Any] = {}
                for i, column in enumerate(scan.columns):
                    old = row[len(pk) + i]
                    if old is None:
                        continue
                    new = rewrapper.value(old, scan.where(column), counts, apply=apply)
                    if apply and new != old:
                        changes[column] = new
                if changes:
                    await s.execute(
                        update(table)
                        .where(own, *(c == v for c, v in zip(pk, key, strict=True)))
                        .values({**changes, **keep})
                    )
        if len(rows) < batch:
            return counts
        last = tuple(rows[-1][: len(pk)])


async def rewrap_tenant(
    sessions: SessionMaker,
    tenant_id: uuid.UUID,
    rewrapper: Rewrapper,
    *,
    apply: bool,
    batch: int = BATCH,
) -> Counts:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    total = Counts()
    for scan in scans():
        try:
            total.add(await rewrap_table(sessions, ctx, scan, rewrapper, apply=apply, batch=batch))
        except SQLAlchemyError as exc:
            # A table the app role can't update (append-only): report it, go on with the rest.
            print(f"  {scan.table.name}: {type(exc).__name__}: {exc.args[0] if exc.args else ''}")
            total.failed_columns.extend(scan.where(c) for c in scan.columns)
    return total


def build_rewrapper(settings: Settings, source: str, target: str) -> Rewrapper:
    if source == target or "aws_kms" not in (source, target):
        raise SystemExit(
            "--from/--to: one side is aws_kms (rotating within a keyring: scripts/reencrypt_fields.py)"
        )

    def provider(name: str) -> KeyEncryptionKeys:
        return build_key_encryption_keys(
            settings.model_copy(update={"field_encryption_provider": name})
        )

    return Rewrapper(provider(source), provider(target), to_kms=target == "aws_kms")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Re-wrap field-encryption data keys.")
    parser.add_argument("--from", dest="source", choices=PROVIDERS, required=True)
    parser.add_argument("--to", dest="target", choices=PROVIDERS, required=True)
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    parser.add_argument("--tenant", type=uuid.UUID, default=None)
    parser.add_argument("--batch", type=int, default=BATCH)
    return parser.parse_args(argv)


async def run(
    sessions: SessionMaker,
    rewrapper: Rewrapper,
    *,
    apply: bool,
    tenant: uuid.UUID | None = None,
    batch: int = BATCH,
) -> Counts:
    async with system_session(sessions) as s:
        tenants = list((await s.execute(select(Tenant.id).order_by(Tenant.id))).scalars())
    if tenant is not None:
        tenants = [t for t in tenants if t == tenant]
    total = Counts()
    for tenant_id in tenants:
        counts = await rewrap_tenant(sessions, tenant_id, rewrapper, apply=apply, batch=batch)
        print(f"{tenant_id}:")
        for line in counts.lines():
            print(line)
        total.add(counts)
    mode = "applied" if apply else "dry run (no changes; --apply to write)"
    print(
        f"{mode}: to_rewrap={sum(total.pending.values())} "
        f"rewrapped={sum(total.rewrapped.values())} already={sum(total.already.values())} "
        f"unreadable={sum(total.unreadable.values())} failed_columns={len(total.failed_columns)}"
    )
    return total


async def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    rewrapper = build_rewrapper(get_settings(), args.source, args.target)
    try:
        total = await run(
            SessionFactory, rewrapper, apply=args.apply, tenant=args.tenant, batch=args.batch
        )
    except RewrapAbortedError as exc:
        print(f"aborted: the new provider could not wrap a data key: {exc}")
        return 2
    return 1 if total.unreadable or total.failed_columns else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
