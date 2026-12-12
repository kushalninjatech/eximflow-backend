"""Bank statements as records (#258, ADR 0374): every uploaded statement is kept with all its
lines. Credits link to the receipt they created; debits are matched, by a person, to recorded
outgoing payments (ADR 0122); lines that are not payments are ignored with a reason. A statement
is `reconciled` when every line is matched or ignored.

Record only: no money moves, nothing is approved or sent. Events carry references and counts,
never amounts. Matching reads supplier payments, so it needs cost visibility (ADR 0025).
"""

from __future__ import annotations

import builtins
import hashlib
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.core import clock
from app.core.bank_statement_constants import (
    DATE_WINDOW,
    DOCUMENT_TYPE,
    MAX_INLINE_LINES,
    SERIES,
    SUBJECT,
    LineDirection,
    LineMatchedType,
    LineMatchStatus,
    StatementStatus,
)
from app.core.constants import AuditAction
from app.core.copy.bank_statements import (
    BANK_STATEMENT_EVENTS,
    BANK_STATEMENT_STATUS_LABELS,
    BANK_STATEMENTS,
)
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.files import sha256_hex
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.money_constants import OutgoingPaymentStatus
from app.core.pagination import decode_cursor, encode_cursor
from app.core.tenancy import TenantContext
from app.models.bank_statement import BankStatement, BankStatementLine
from app.models.company import CompanyBankAccount
from app.models.money import OutgoingPayment
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_statement import BankStatementRepository, Counts
from app.schemas.bank_statement import (
    BankStatementDetail,
    BankStatementLineRead,
    BankStatementRead,
    LineActionResult,
    LineIgnore,
    LineMatch,
    LineUnmatch,
    MatchSuggestion,
    MatchSuggestionList,
)
from app.schemas.document import GeneratedFile
from app.schemas.pagination import Page
from app.services.bank_statement_matching import (
    AMOUNT_MISMATCH,
    CURRENCY_MISMATCH,
    LineFacts,
    PaymentFacts,
    amount_fit,
    rank,
)
from app.services.cost_visibility import costs_hidden
from app.services.document_service import DocumentService
from app.services.numbering_service import NumberingService
from app.services.payments.money import fmt
from app.services.payments.statements import ParsedStatement, StatementFormat, StatementLine

_FILES: dict[StatementFormat, tuple[str, str]] = {
    StatementFormat.CSV: ("text/csv", "csv"),
    StatementFormat.MT940: ("text/plain", "sta"),
    StatementFormat.CAMT053: ("application/xml", "xml"),
}
# Shortest account number we trust to recognise inside what a statement calls the account.
MIN_ACCOUNT_DIGITS = 6
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")


@dataclass(frozen=True)
class RecordedStatement:
    id: uuid.UUID
    # True when this file was uploaded before: the existing statement, nothing new kept.
    existing: bool = False


def _alnum(text: str) -> str:
    return _NOT_ALNUM.sub("", text.upper())


def mask_account(identifier: str | None) -> str | None:
    """The account as the statement names it, down to its last four characters (ADR 0067)."""
    if not identifier:
        return None
    last = _alnum(identifier)[-4:]
    return f"****{last}" if last else None


def _status(bank_account_id: uuid.UUID | None, line_count: int, counts: Counts) -> StatementStatus:
    matched, ignored, unmatched = counts
    # A statement with nothing new to reconcile (every line was kept from an earlier one) is done.
    if unmatched == 0 and matched + ignored == line_count:
        return StatementStatus.RECONCILED
    return (
        StatementStatus.OPEN if bank_account_id is not None else StatementStatus.UNRESOLVED_ACCOUNT
    )


class BankStatementService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: BankStatementRepository,
        documents: DocumentService,
        numbering: NumberingService,
        audit: AuditRepository,
        events: EventRepository,
        *,
        costs_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._documents = documents
        self._numbering = numbering
        self._audit = audit
        self._events = events
        self._costs_visible = costs_visible

    def _ensure_costs_visible(self) -> None:
        if not self._costs_visible:
            raise costs_hidden()

    # ================================================================ keep an import

    async def record_import(
        self,
        parsed: ParsedStatement,
        data: bytes,
        *,
        filename: str | None,
        credits: Sequence[tuple[StatementLine, str | None]],
        created: Mapping[str, uuid.UUID],
        bank_account_id: uuid.UUID | None = None,  # --- #266 the account named on the upload
    ) -> RecordedStatement | None:
        """Keep the file and its lines. `credits` are the credit lines handed to the receipts
        flow, each with the dedupe key its receipt has; `created` the receipts it just made.
        The same file again returns its statement and keeps nothing; None when the file has no
        line at all."""
        sha = sha256_hex(data)
        known = await self._repo.by_sha(sha)
        if known is not None:
            return RecordedStatement(known.id, existing=True)
        if not credits and not parsed.debits:
            return None
        account = await self._resolve_account(parsed.account)
        if bank_account_id is not None:  # --- #266 the upload named the account
            account = next(
                (a for a in await self._repo.live_accounts() if a.id == bank_account_id), account
            )
        identifier = mask_account(parsed.account.split(",")[0] if parsed.account else None)
        scope = str(account.id) if account is not None else identifier or ""

        receipts = dict(created)
        missing = [k for _, k in credits if k and k not in receipts]
        receipts.update(await self._repo.payment_ids_by_key(missing))
        drafts: list[tuple[StatementLine, LineDirection, uuid.UUID | None]] = [
            (line, LineDirection.CREDIT, receipts.get(key) if key else None)
            for line, key in credits
        ]
        drafts += [(line, LineDirection.DEBIT, None) for line in parsed.debits]
        drafts = [d for d in drafts if d[0].amount > 0]
        drafts.sort(key=lambda d: (d[0].line_no, d[1] is LineDirection.DEBIT))
        keyed = [(d, _line_key(scope, d[0], d[1])) for d in drafts]
        # An overlapping statement does not keep lines an earlier one already holds.
        seen = await self._repo.known_line_keys([k for _, k in keyed])
        kept = []
        for draft, key in keyed:
            if key not in seen:
                seen.add(key)  # the same line twice in one file is one line
                kept.append((draft, key))

        now = clock.now()
        ref = await self._numbering.next(SERIES)
        mime, extension = _FILES[parsed.format]
        stored = await self._documents.store_bank_statement(
            GeneratedFile(
                document_type_code=DOCUMENT_TYPE,
                data=data,
                mime_type=mime,
                filename=filename or f"{ref.replace('/', '-')}.{extension}",
                doc_number=ref[:100],
                own_lineage=True,
            )
        )
        all_lines = [d[0] for d in drafts] or list(parsed.debits)
        statement_id = new_id()
        credit_count = sum(1 for (_, direction, _), _ in kept if direction is LineDirection.CREDIT)
        statement = BankStatement(
            id=statement_id,
            tenant_id=self._ctx.tenant_id,
            ref=ref,
            bank_account_id=account.id if account is not None else None,
            account_identifier=identifier,
            format=parsed.format.value,
            period_from=min((ln.value_date for ln in all_lines), default=None),
            period_to=max((ln.value_date for ln in all_lines), default=None),
            opening_balance=parsed.opening_balance,
            closing_balance=parsed.closing_balance,
            currency=_currency(all_lines, account),
            document_id=stored.document.id,
            file_sha256=sha,
            line_count=len(kept),
            credit_count=credit_count,
            debit_count=len(kept) - credit_count,
            status=StatementStatus.OPEN.value,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        await self._repo.add(statement)
        rows: list[BankStatementLine] = []
        for number, ((line, direction, payment_id), key) in enumerate(kept, start=1):
            linked = payment_id is not None
            rows.append(
                BankStatementLine(
                    id=new_id(),
                    tenant_id=self._ctx.tenant_id,
                    statement_id=statement_id,
                    line_no=number,
                    direction=direction.value,
                    amount=line.amount,
                    currency=line.currency,
                    value_date=line.value_date,
                    booking_date=line.booking_date,
                    counterparty=line.payer_name[:200] if line.payer_name else None,
                    end_to_end_ref=line.customer_reference[:120]
                    if line.customer_reference
                    else None,
                    bank_ref=line.bank_reference[:120] if line.bank_reference else None,
                    remittance=line.description,
                    match_status=(
                        LineMatchStatus.MATCHED if linked else LineMatchStatus.UNMATCHED
                    ).value,
                    matched_type=LineMatchedType.PAYMENT.value if linked else None,
                    matched_id=payment_id,
                    matched_at=now if linked else None,
                    matched_by=self._ctx.actor_id if linked else None,
                    dedupe_key=key,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        inserted = await self._repo.add_lines(rows)
        # A line another upload kept first (a race) is theirs: keep only what went in.
        rows = [r for r in rows if r.id in inserted]
        statement.line_count = len(rows)
        statement.credit_count = sum(1 for r in rows if r.direction == LineDirection.CREDIT.value)
        statement.debit_count = len(rows) - statement.credit_count
        n_linked = sum(1 for r in rows if r.matched_id is not None)
        counts: Counts = (n_linked, 0, len(rows) - n_linked)
        statement.status = _status(statement.bank_account_id, len(rows), counts).value
        await self._repo.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=statement.id,
            summary=BANK_STATEMENTS["imported_summary"].format(ref=ref, lines=len(rows))[:500],
        )
        await self._event(statement, "bank_statement.imported", lines=len(rows))
        if statement.status == StatementStatus.RECONCILED.value:
            await self._event(statement, "bank_statement.reconciled")
        return RecordedStatement(statement.id)

    async def resolve_account(self, named: str | None) -> CompanyBankAccount | None:
        """Public for the CSV column rules of #266."""
        return await self._resolve_account(named)

    async def _resolve_account(self, named: str | None) -> CompanyBankAccount | None:
        """The company account the statement's account number or IBAN belongs to; None when it
        names none of ours or more than one (ADR 0067: bank details are read here and never
        stored or logged)."""
        if not named:
            return None
        tokens = {t for part in named.replace("/", ",").split(",") if (t := _alnum(part))}
        found: dict[uuid.UUID, CompanyBankAccount] = {}
        for account in await self._repo.live_accounts():
            for own in (account.iban, account.account_number):
                number = _alnum(own or "")
                if len(number) < MIN_ACCOUNT_DIGITS:
                    continue
                if any(t == number or number in t for t in tokens):
                    found[account.id] = account
        return next(iter(found.values())) if len(found) == 1 else None

    # ================================================================ reads

    async def list(
        self,
        *,
        bank_account_id: uuid.UUID | None,
        statuses: Sequence[StatementStatus] | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[BankStatementRead]:
        rows, next_cursor = await self._repo.search(
            bank_account_id=bank_account_id,
            statuses=[s.value for s in statuses] if statuses else None,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(
        self, statement_id: uuid.UUID, *, line_cursor: str | None = None, line_limit: int | None
    ) -> BankStatementDetail:
        statement = await self._statement(statement_id)
        size = min(line_limit or MAX_INLINE_LINES, MAX_INLINE_LINES)
        after = 0
        if line_cursor is not None:
            (position,) = decode_cursor(line_cursor, arity=1)
            after = int(position) if isinstance(position, int) else 0
        lines = await self._repo.lines(statement.id, after=after, limit=size + 1)
        more = len(lines) > size
        lines = lines[:size]
        (read,) = await self._reads([statement])
        return BankStatementDetail(
            **read.model_dump(),
            lines=await self._line_reads(lines),
            next_line_cursor=encode_cursor((lines[-1].line_no,)) if more and lines else None,
        )

    async def _statement(self, statement_id: uuid.UUID, *, lock: bool = False) -> BankStatement:
        statement = await self._repo.get_one(statement_id, lock=lock)
        if statement is None:
            raise NotFoundError(
                BANK_STATEMENTS["statement_not_found"], details={"code": "statement_not_found"}
            )
        return statement

    async def _line(
        self, statement: BankStatement, line_id: uuid.UUID, *, lock: bool = False
    ) -> BankStatementLine:
        line = await self._repo.line(statement.id, line_id, lock=lock)
        if line is None:
            raise NotFoundError(
                BANK_STATEMENTS["line_not_found"], details={"code": "line_not_found"}
            )
        return line

    async def _reads(self, rows: Sequence[BankStatement]) -> builtins.list[BankStatementRead]:
        if not rows:
            return []
        counts = await self._repo.counts([r.id for r in rows])
        labels = await self._repo.account_labels(
            list({r.bank_account_id for r in rows if r.bank_account_id is not None})
        )
        return [_read(r, counts[r.id], labels) for r in rows]

    async def _line_reads(
        self, lines: Sequence[BankStatementLine]
    ) -> builtins.list[BankStatementLineRead]:
        payments: dict[uuid.UUID, OutgoingPayment] = {}
        names: dict[uuid.UUID, str] = {}
        if self._costs_visible:
            payments = await self._repo.outgoing_payments(
                [
                    ln.matched_id
                    for ln in lines
                    if ln.matched_id is not None
                    and ln.matched_type == LineMatchedType.OUTGOING_PAYMENT.value
                ]
            )
            names = await self._repo.payee_names(
                list({p.payee_party_id for p in payments.values()})
            )
        return [_line_read(ln, payments, names) for ln in lines]

    # ================================================================ suggestions

    async def suggestions(self, statement_id: uuid.UUID, line_id: uuid.UUID) -> MatchSuggestionList:
        self._ensure_costs_visible()
        statement = await self._statement(statement_id)
        line = await self._line(statement, line_id)
        if (
            line.direction != LineDirection.DEBIT.value
            or line.match_status != LineMatchStatus.UNMATCHED.value
        ):
            return MatchSuggestionList(items=[])
        facts = _line_facts(line)
        window = _window(line.value_date)
        rows = await self._repo.candidates(
            currency=line.currency, earliest=window[0], latest=window[1]
        )
        ranked = rank(facts, [_payment_facts(p) for p in rows])
        by_id = {p.id: p for p in rows}
        names = await self._repo.payee_names(list({p.payee_party_id for p in rows}))
        items = []
        for facts_, fitted in ranked:
            payment = by_id[facts_.id]
            items.append(
                MatchSuggestion(
                    matched_type=LineMatchedType.OUTGOING_PAYMENT,
                    matched_id=payment.id,
                    ref=payment.ref,
                    payee=names.get(payment.payee_party_id),
                    amount=payment.amount,
                    currency=payment.currency,
                    bank_charges=payment.bank_charges,
                    payment_date=payment.payment_date,
                    score=fitted.score,
                    reasons=list(fitted.reasons),
                )
            )
        return MatchSuggestionList(items=items)

    # ================================================================ writes

    async def match(
        self,
        statement_id: uuid.UUID,
        line_id: uuid.UUID,
        data: LineMatch,
        *,
        expected_version: int,
    ) -> LineActionResult:
        self._ensure_costs_visible()
        statement = await self._statement(statement_id, lock=True)
        line = await self._line(statement, line_id, lock=True)
        if data.matched_type is not LineMatchedType.OUTGOING_PAYMENT:
            raise UnprocessableError(
                BANK_STATEMENTS["match_type_unsupported"],
                details={"code": "match_type_unsupported"},
            )
        if line.direction != LineDirection.DEBIT.value:
            raise UnprocessableError(
                BANK_STATEMENTS["line_not_debit"], details={"code": "line_not_debit"}
            )
        self._ensure_unmatched(line)
        ensure_version(expected_version, statement.version)
        payment = await self._repo.outgoing_payment(data.matched_id, lock=True)
        if payment is None:
            raise NotFoundError(
                BANK_STATEMENTS["outgoing_payment_not_found"],
                details={"code": "outgoing_payment_not_found"},
            )
        if payment.status != OutgoingPaymentStatus.RECORDED.value:
            raise ConflictError(
                BANK_STATEMENTS["outgoing_payment_not_recorded"].format(ref=payment.ref),
                details={"code": "outgoing_payment_not_recorded"},
            )
        if await self._repo.line_matched_to(payment.id) is not None:
            raise ConflictError(
                BANK_STATEMENTS["already_matched"].format(ref=payment.ref),
                details={"code": "already_matched"},
            )
        fitting = amount_fit(_line_facts(line), _payment_facts(payment))
        if fitting == CURRENCY_MISMATCH:
            raise UnprocessableError(
                BANK_STATEMENTS["match_currency_mismatch"].format(
                    line_currency=line.currency,
                    payment_currency=payment.currency,
                    ref=payment.ref,
                ),
                details={"code": CURRENCY_MISMATCH},
            )
        if fitting == AMOUNT_MISMATCH:
            raise UnprocessableError(
                BANK_STATEMENTS["match_amount_mismatch"].format(
                    line_amount=fmt(line.amount, line.currency),
                    payment_amount=fmt(payment.amount, payment.currency),
                    charges=fmt(payment.bank_charges or Decimal(0), payment.currency),
                    ref=payment.ref,
                ),
                details={"code": AMOUNT_MISMATCH},
            )
        now = clock.now()
        line.match_status = LineMatchStatus.MATCHED.value
        line.matched_type = LineMatchedType.OUTGOING_PAYMENT.value
        line.matched_id = payment.id
        line.ignore_reason = None
        line.matched_at = now
        line.matched_by = self._ctx.actor_id
        line.updated_by = self._ctx.actor_id
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=statement.id,
            summary=BANK_STATEMENTS["matched_summary"].format(
                line_no=line.line_no, ref=statement.ref, payment_ref=payment.ref
            )[:500],
            changes={"match_status": {"from": "unmatched", "to": "matched"}},
        )
        return await self._saved(statement, line)

    async def ignore(
        self,
        statement_id: uuid.UUID,
        line_id: uuid.UUID,
        data: LineIgnore,
        *,
        expected_version: int | None,
    ) -> LineActionResult:
        statement = await self._statement(statement_id, lock=True)
        line = await self._line(statement, line_id, lock=True)
        self._ensure_unmatched(line)
        if expected_version is not None:
            ensure_version(expected_version, statement.version)
        line.match_status = LineMatchStatus.IGNORED.value
        line.ignore_reason = data.reason
        line.matched_at = clock.now()
        line.matched_by = self._ctx.actor_id
        line.updated_by = self._ctx.actor_id
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=statement.id,
            summary=BANK_STATEMENTS["ignored_summary"].format(
                line_no=line.line_no, ref=statement.ref, reason=data.reason
            )[:500],
            changes={"match_status": {"from": "unmatched", "to": "ignored"}},
        )
        return await self._saved(statement, line)

    async def unmatch(
        self,
        statement_id: uuid.UUID,
        line_id: uuid.UUID,
        data: LineUnmatch,
        *,
        expected_version: int | None,
    ) -> LineActionResult:
        statement = await self._statement(statement_id, lock=True)
        line = await self._line(statement, line_id, lock=True)
        if line.matched_type == LineMatchedType.PAYMENT.value:
            raise ConflictError(
                BANK_STATEMENTS["credit_link_fixed"], details={"code": "credit_link_fixed"}
            )
        if line.match_status == LineMatchStatus.UNMATCHED.value:
            raise ConflictError(
                BANK_STATEMENTS["line_not_resolved"], details={"code": "line_not_resolved"}
            )
        if expected_version is not None:
            ensure_version(expected_version, statement.version)
        before = line.match_status
        line.match_status = LineMatchStatus.UNMATCHED.value
        line.matched_type = None
        line.matched_id = None
        line.ignore_reason = None
        line.matched_at = None
        line.matched_by = None
        line.updated_by = self._ctx.actor_id
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=statement.id,
            summary=BANK_STATEMENTS["unmatched_summary"].format(
                line_no=line.line_no, ref=statement.ref, reason=data.reason
            )[:500],
            changes={"match_status": {"from": before, "to": "unmatched"}},
        )
        return await self._saved(statement, line)

    def _ensure_unmatched(self, line: BankStatementLine) -> None:
        if line.match_status != LineMatchStatus.UNMATCHED.value:
            raise ConflictError(
                BANK_STATEMENTS["line_not_unmatched"].format(status=line.match_status),
                details={"code": "line_not_unmatched", "status": line.match_status},
            )

    async def _saved(self, statement: BankStatement, line: BankStatementLine) -> LineActionResult:
        """Flush the line, then bring the statement's status and version up to date."""
        await self._repo.flush()
        (counts,) = (await self._repo.counts([statement.id])).values()
        before = statement.status
        statement.status = _status(statement.bank_account_id, statement.line_count, counts).value
        statement.version += 1
        statement.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._repo.refresh(statement)
        if before != statement.status:
            if statement.status == StatementStatus.RECONCILED.value:
                await self._event(statement, "bank_statement.reconciled")
                summary = BANK_STATEMENTS["reconciled_summary"]
            elif before == StatementStatus.RECONCILED.value:
                summary = BANK_STATEMENTS["reopened_summary"]
            else:
                summary = ""
            if summary:
                await self._audit.record(
                    self._ctx,
                    action=AuditAction.UPDATE,
                    subject_type=SUBJECT,
                    subject_id=statement.id,
                    summary=summary.format(ref=statement.ref)[:500],
                    changes={"status": {"from": before, "to": statement.status}},
                )
        (read,) = await self._reads([statement])
        (line_read,) = await self._line_reads([line])
        return LineActionResult(line=line_read, statement=read)

    async def _event(self, statement: BankStatement, type_: str, **extra: Any) -> None:
        await self._events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=statement.id,
            payload={
                "label": BANK_STATEMENT_EVENTS[type_],
                "ref": statement.ref,
                "status": statement.status,
                **extra,
            },
        )


# ---------------------------------------------------------------- helpers


def _line_key(scope: str, line: StatementLine, direction: LineDirection) -> str:
    """Same line in an overlapping statement → same key: account, direction, value date, amount,
    currency and the bank reference (else the counterparty and text, as credits do)."""
    basis = (
        line.bank_reference.strip().upper()
        if line.bank_reference
        else f"{line.payer_name or ''}:{line.description or ''}"
    )
    raw = (
        f"{scope}|{direction.value}|{line.value_date.isoformat()}"
        f"|{line.amount.normalize():f}|{line.currency}|{basis}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:40]


def _currency(lines: Sequence[StatementLine], account: CompanyBankAccount | None) -> str:
    if lines:
        return Counter(ln.currency for ln in lines).most_common(1)[0][0]
    return account.currency if account is not None else "USD"


def _window(value_date: date) -> tuple[date, date]:
    return value_date - DATE_WINDOW, value_date + DATE_WINDOW


def _line_facts(line: BankStatementLine) -> LineFacts:
    refs = tuple(r for r in (line.end_to_end_ref, line.bank_ref, line.remittance) if r)
    return LineFacts(line.amount, line.currency, line.value_date, refs)


def _payment_facts(p: OutgoingPayment) -> PaymentFacts:
    return PaymentFacts(
        id=p.id,
        amount=p.amount,
        currency=p.currency,
        payment_date=p.payment_date,
        bank_charges=p.bank_charges,
        converted_amount=p.converted_amount,
        converted_currency=p.converted_currency,
        bank_reference=p.bank_reference,
    )


def _read(s: BankStatement, counts: Counts, labels: Mapping[uuid.UUID, str]) -> BankStatementRead:
    matched, ignored, unmatched = counts
    return BankStatementRead(
        id=s.id,
        ref=s.ref,
        bank_account_id=s.bank_account_id,
        bank_account_label=labels.get(s.bank_account_id) if s.bank_account_id else None,
        account_identifier=s.account_identifier,
        format=s.format,
        period_from=s.period_from,
        period_to=s.period_to,
        opening_balance=s.opening_balance,
        closing_balance=s.closing_balance,
        currency=s.currency,
        document_id=s.document_id,
        line_count=s.line_count,
        credit_count=s.credit_count,
        debit_count=s.debit_count,
        matched_count=matched,
        ignored_count=ignored,
        unmatched_count=unmatched,
        status=StatementStatus(s.status),
        status_label=BANK_STATEMENT_STATUS_LABELS[s.status],
        created_at=s.created_at,
        created_by=s.created_by,
        version=s.version,
    )


def _line_read(
    ln: BankStatementLine,
    payments: Mapping[uuid.UUID, OutgoingPayment],
    names: Mapping[uuid.UUID, str],
) -> BankStatementLineRead:
    payment = payments.get(ln.matched_id) if ln.matched_id is not None else None
    return BankStatementLineRead(
        id=ln.id,
        line_no=ln.line_no,
        direction=LineDirection(ln.direction),
        amount=ln.amount,
        currency=ln.currency,
        value_date=ln.value_date,
        booking_date=ln.booking_date,
        counterparty=ln.counterparty,
        end_to_end_ref=ln.end_to_end_ref,
        bank_ref=ln.bank_ref,
        remittance=ln.remittance,
        match_status=LineMatchStatus(ln.match_status),
        matched_type=LineMatchedType(ln.matched_type) if ln.matched_type else None,
        matched_id=ln.matched_id,
        matched_ref=payment.ref if payment is not None else None,
        matched_payee=names.get(payment.payee_party_id) if payment is not None else None,
        ignore_reason=ln.ignore_reason,
        matched_at=ln.matched_at,
        matched_by=ln.matched_by,
    )


__all__ = ["BankStatementService", "RecordedStatement"]
