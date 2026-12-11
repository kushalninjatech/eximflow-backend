"""Data access for bank statements and their lines (#258, ADR 0374; tenant-scoped by RLS).

Statements list newest first (keyset); a statement's lines page by line number. Outgoing payments
and company bank accounts are read here only to suggest and confirm matches.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.bank_statement_constants import LineMatchedType, LineMatchStatus
from app.core.money_constants import OutgoingPaymentStatus
from app.models.bank_statement import BankStatement, BankStatementLine
from app.models.company import CompanyBankAccount
from app.models.money import OutgoingPayment
from app.models.party import Party
from app.models.payments import PaymentReceived
from app.repositories.base import BaseRepository

# (matched, ignored, unmatched) line counts of a statement.
type Counts = tuple[int, int, int]


class BankStatementRepository(BaseRepository[BankStatement]):
    model = BankStatement

    async def get_one(self, statement_id: uuid.UUID, *, lock: bool = False) -> BankStatement | None:
        stmt = select(BankStatement).where(BankStatement.id == statement_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_sha(self, sha256: str) -> BankStatement | None:
        stmt = select(BankStatement).where(BankStatement.file_sha256 == sha256)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        bank_account_id: uuid.UUID | None,
        statuses: Sequence[str] | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[BankStatement], str | None]:
        stmt = select(BankStatement)
        if bank_account_id is not None:
            stmt = stmt.where(BankStatement.bank_account_id == bank_account_id)
        if statuses:
            stmt = stmt.where(BankStatement.status.in_(list(statuses)))
        return await self.page(
            stmt,
            sort=[BankStatement.created_at, BankStatement.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def counts(self, statement_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Counts]:
        """Matched, ignored and unmatched lines of each statement, in one query."""
        if not statement_ids:
            return {}
        stmt = (
            select(
                BankStatementLine.statement_id,
                BankStatementLine.match_status,
                func.count(),
            )
            .where(BankStatementLine.statement_id.in_(list(statement_ids)))
            .group_by(BankStatementLine.statement_id, BankStatementLine.match_status)
        )
        found: dict[uuid.UUID, dict[str, int]] = {}
        for statement_id, status, n in (await self.db.execute(stmt)).all():
            found.setdefault(statement_id, {})[status] = int(n)
        return {
            sid: (
                found.get(sid, {}).get(LineMatchStatus.MATCHED.value, 0),
                found.get(sid, {}).get(LineMatchStatus.IGNORED.value, 0),
                found.get(sid, {}).get(LineMatchStatus.UNMATCHED.value, 0),
            )
            for sid in statement_ids
        }

    # ---------------------------------------------------------------- lines

    async def add_lines(self, lines: Sequence[BankStatementLine]) -> set[uuid.UUID]:
        """Insert the lines, skipping any whose dedupe key is already kept (a race with another
        upload of an overlapping statement); returns the ids that were inserted."""
        if not lines:
            return set()
        # created_at and updated_at take the database's now().
        names = [c.key for c in BankStatementLine.__table__.columns]
        values = [
            {n: getattr(line, n) for n in names if n not in ("created_at", "updated_at")}
            for line in lines
        ]
        stmt = (
            pg_insert(BankStatementLine)
            .values(values)
            .on_conflict_do_nothing(index_elements=["tenant_id", "dedupe_key"])
            .returning(BankStatementLine.id)
        )
        return set((await self.db.execute(stmt)).scalars())

    async def lines(
        self, statement_id: uuid.UUID, *, after: int, limit: int
    ) -> builtins.list[BankStatementLine]:
        """`limit` lines of the statement after line number `after`, in line order."""
        stmt = (
            select(BankStatementLine)
            .where(
                BankStatementLine.statement_id == statement_id, BankStatementLine.line_no > after
            )
            .order_by(BankStatementLine.line_no, BankStatementLine.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def line(
        self, statement_id: uuid.UUID, line_id: uuid.UUID, *, lock: bool = False
    ) -> BankStatementLine | None:
        stmt = select(BankStatementLine).where(
            BankStatementLine.id == line_id, BankStatementLine.statement_id == statement_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def known_line_keys(self, keys: Sequence[str]) -> set[str]:
        """Dedupe keys of lines already kept from earlier statements."""
        if not keys:
            return set()
        stmt = select(BankStatementLine.dedupe_key).where(
            BankStatementLine.dedupe_key.in_(list(keys))
        )
        return set((await self.db.execute(stmt)).scalars())

    async def payment_ids_by_key(self, keys: Sequence[str]) -> dict[str, uuid.UUID]:
        """The receipt recorded for each statement-line key."""
        if not keys:
            return {}
        stmt = select(PaymentReceived.dedupe_key, PaymentReceived.id).where(
            PaymentReceived.dedupe_key.in_(list(keys))
        )
        return {k: i for k, i in (await self.db.execute(stmt)).all() if k is not None}

    async def line_matched_to(self, outgoing_payment_id: uuid.UUID) -> BankStatementLine | None:
        stmt = select(BankStatementLine).where(
            BankStatementLine.match_status == LineMatchStatus.MATCHED.value,
            BankStatementLine.matched_type == LineMatchedType.OUTGOING_PAYMENT.value,
            BankStatementLine.matched_id == outgoing_payment_id,
        )
        return (await self.db.execute(stmt)).scalars().first()

    # ---------------------------------------------------------------- outgoing payments

    async def outgoing_payment(
        self, outgoing_payment_id: uuid.UUID, *, lock: bool = False
    ) -> OutgoingPayment | None:
        stmt = select(OutgoingPayment).where(OutgoingPayment.id == outgoing_payment_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def candidates(
        self, *, currency: str, earliest: date, latest: date
    ) -> builtins.list[OutgoingPayment]:
        """Recorded outgoing payments dated in the window that no line is matched to, in the
        line's currency or whose account was debited in it (ADR 0122 §1)."""
        taken = exists().where(
            and_(
                BankStatementLine.match_status == LineMatchStatus.MATCHED.value,
                BankStatementLine.matched_type == LineMatchedType.OUTGOING_PAYMENT.value,
                BankStatementLine.matched_id == OutgoingPayment.id,
            )
        )
        stmt = (
            select(OutgoingPayment)
            .where(
                OutgoingPayment.status == OutgoingPaymentStatus.RECORDED.value,
                OutgoingPayment.payment_date.between(earliest, latest),
                or_(
                    OutgoingPayment.currency == currency,
                    OutgoingPayment.converted_currency == currency,
                ),
                ~taken,
            )
            .order_by(OutgoingPayment.payment_date, OutgoingPayment.id)
            .limit(200)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def outgoing_payments(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, OutgoingPayment]:
        if not ids:
            return {}
        stmt = select(OutgoingPayment).where(OutgoingPayment.id.in_(list(ids)))
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}

    async def payee_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(list(ids))
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    # ---------------------------------------------------------------- accounts

    async def account_labels(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(CompanyBankAccount.id, CompanyBankAccount.label).where(
            CompanyBankAccount.id.in_(list(ids))
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def live_accounts(self) -> builtins.list[CompanyBankAccount]:
        stmt = select(CompanyBankAccount).where(CompanyBankAccount.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())


__all__ = ["BankStatementRepository", "Counts"]
