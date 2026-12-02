"""Document checks: run the deterministic check engine over a field matrix and keep discrepancies.

The CheckGraph (AI fuzzy matching, correction drafts) will call `run` with fields read from real
documents; the API calls it with a matrix directly. Discrepancies are per shipment and identified
by fingerprint, so a re-run updates them instead of piling up duplicates:

- found again while open -> stays open; accepted/dismissed -> keeps the person's decision;
- found again after being fixed -> reopened;
- open but no longer found -> fixed, but only when this run evaluated its rule and included its
  subject document (a partial run must not "fix" what it didn't look at).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Literal

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.rules_constants import (
    CheckOperator,
    CheckRunTrigger,
    DiscrepancyStatus,
    RuleOrigin,
    Severity,
)
from app.core.tenancy import TenantContext
from app.models.check import CheckRule, CheckRun, Discrepancy
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.check import CheckRuleRepository, CheckRunRepository, DiscrepancyRepository
from app.rules.checks.engine import run_checks
from app.rules.checks.model import CheckInput, CheckRuleSpec, Finding
from app.rules.lc.terms import LCTerms
from app.rules.starter import starter_check_rules
from app.schemas.check import (
    CheckRuleRead,
    CheckRuleUpdate,
    CheckRunRead,
    CheckRunRequest,
    DiscrepancyDecision,
    DiscrepancyRead,
)
from app.schemas.pagination import Page
from app.services.letter_of_credit_service import LetterOfCreditService

RUN = "check_run"
DISCREPANCY = "discrepancy"


def check_rule_spec(row: CheckRule) -> CheckRuleSpec:
    return CheckRuleSpec.model_validate(
        {
            "rule_key": row.rule_key,
            "name": row.name,
            "field_key": row.field_key,
            "sources": row.sources,
            "operator": row.operator,
            "params": row.params,
            "only_when_lc": row.only_when_lc,
            "severity": row.severity,
            "reference": row.reference,
            "is_active": row.is_active,
        }
    )


def without_presence_on(
    findings: Sequence[Finding], sources: frozenset[str] | set[str]
) -> list[Finding]:
    """Findings, less "missing" (presence) findings about `sources`: records kept without their
    document (a BL number and dates typed in, no file yet) can't show a consignee, so their
    absence there is no finding (ADR 0125)."""
    if not sources:
        return list(findings)
    return [
        f
        for f in findings
        if not (f.operator is CheckOperator.PRESENCE and f.subject_source in sources)
    ]


class CheckService:
    def __init__(
        self,
        ctx: TenantContext,
        rules: CheckRuleRepository,
        runs: CheckRunRepository,
        discrepancies: DiscrepancyRepository,
        lcs: LetterOfCreditService,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._rules = rules
        self._runs = runs
        self._discrepancies = discrepancies
        self._lcs = lcs
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------ check rules

    async def list_rules(self) -> list[CheckRuleRead]:
        return [CheckRuleRead.model_validate(r) for r in await self._rules.all_rules()]

    async def install_starter(self) -> list[CheckRuleRead]:
        """Copy every starter check rule the workspace doesn't have yet. Idempotent."""
        have = await self._rules.keys()
        added = []
        for spec in starter_check_rules():
            if spec.rule_key in have:
                continue
            row = await self._rules.add(
                CheckRule(
                    tenant_id=self._ctx.tenant_id,
                    origin=RuleOrigin.STARTER,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                    **spec.model_dump(mode="json"),
                )
            )
            added.append(CheckRuleRead.model_validate(row))
        if added:
            await self._audit.record(
                self._ctx,
                action=AuditAction.CREATE,
                subject_type="check_rule",
                subject_id=None,
                summary=f"Installed {len(added)} starter check rules",
            )
        return added

    async def update_rule(
        self, rule_id: uuid.UUID, data: CheckRuleUpdate, *, expected_version: int
    ) -> CheckRuleRead:
        row = await self._rules.get_for_update(rule_id)
        if row is None:
            raise NotFoundError("Check rule not found.")
        ensure_version(expected_version, row.version)
        changes = data.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        diff = {
            k: {"from": getattr(row, k), "to": v}
            for k, v in changes.items()
            if getattr(row, k) != v
        }
        for field, value in changes.items():
            setattr(row, field, value)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._rules.flush()
        await self._rules.refresh(row)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="check_rule",
                subject_id=row.id,
                summary=f"Changed check rule {row.rule_key}",
                changes=diff,
            )
        return CheckRuleRead.model_validate(row)

    async def specs(
        self,
    ) -> tuple[Literal["tenant", "starter"], list[CheckRuleSpec], dict[str, uuid.UUID]]:
        """The tenant's check rules, or the starter rules until it has some."""
        rows = await self._rules.all_rules()
        if not rows:
            return "starter", list(starter_check_rules()), {}
        return "tenant", [check_rule_spec(r) for r in rows], {r.rule_key: r.id for r in rows}

    # ------------------------------------------------------------ runs

    async def run(
        self, request: CheckRunRequest, *, record_only: frozenset[str] = frozenset()
    ) -> CheckRunRead:
        started = clock.now()
        as_of = request.as_of or started.date()
        lc: LCTerms | None = await self._lcs.terms(request.lc_id) if request.lc_id else None
        source, specs, ids = await self.specs()
        check_input = CheckInput(fields=request.fields, documents=request.documents)
        findings = without_presence_on(
            run_checks(check_input, specs, lc=lc, as_of=as_of), record_only
        )
        inputs = check_input.model_dump(mode="json")
        run = await self._runs.add(
            CheckRun(
                tenant_id=self._ctx.tenant_id,
                shipment_id=request.shipment_id,
                lc_id=request.lc_id,
                trigger=request.trigger,
                as_of=as_of,
                started_at=started,
                finished_at=clock.now(),
                rules_source=source,
                rules_evaluated=sum(
                    1 for s in specs if s.is_active and (lc is not None or not s.only_when_lc)
                ),
                blocking_count=_count(findings, Severity.BLOCKING),
                warning_count=_count(findings, Severity.WARNING),
                info_count=_count(findings, Severity.INFO),
                inputs=inputs,
                input_sha256=hashlib.sha256(
                    json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        evaluated = {
            s.rule_key for s in specs if s.is_active and (lc is not None or not s.only_when_lc)
        }
        touched, fixed = await self._reconcile(
            run, findings, ids, evaluated=evaluated, present=check_input.present_sources()
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=RUN,
            subject_id=run.id,
            summary=(
                f"Document check: {run.blocking_count} blocking, {run.warning_count} warnings"
            ),
        )
        await self._events.append(
            self._ctx,
            type="check_run.completed",
            subject_type=RUN,
            subject_id=run.id,
            payload={
                "shipment_id": str(run.shipment_id),
                "blocking": run.blocking_count,
                "warnings": run.warning_count,
                "fixed": len(fixed),
            },
        )
        return self._run_read(run, touched, fixed)

    async def get_run(self, run_id: uuid.UUID) -> CheckRunRead:
        run = await self._runs.get(run_id)
        if run is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["check_run_not_found"])
        rows = await self._discrepancies.for_run(run.id)
        return self._run_read(run, rows, [r for r in rows if r.status == DiscrepancyStatus.FIXED])

    # ------------------------------------------------------------ discrepancies

    async def list_discrepancies(
        self,
        *,
        shipment_id: uuid.UUID | None = None,
        statuses: Sequence[str] = (),
        severity: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[DiscrepancyRead]:
        rows, next_cursor = await self._discrepancies.search(
            shipment_id=shipment_id,
            statuses=statuses,
            severity=severity,
            cursor=cursor,
            limit=limit,
        )
        return Page(
            items=[DiscrepancyRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    async def get_discrepancy(self, discrepancy_id: uuid.UUID) -> DiscrepancyRead:
        row = await self._discrepancies.get(discrepancy_id)
        if row is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["discrepancy_not_found"])
        return DiscrepancyRead.model_validate(row)

    async def accept(self, discrepancy_id: uuid.UUID, data: DiscrepancyDecision) -> DiscrepancyRead:
        return await self._decide(discrepancy_id, DiscrepancyStatus.ACCEPTED, data.note)

    async def dismiss(
        self, discrepancy_id: uuid.UUID, data: DiscrepancyDecision
    ) -> DiscrepancyRead:
        return await self._decide(discrepancy_id, DiscrepancyStatus.DISMISSED, data.note)

    # ------------------------------------------------------------ helpers

    async def _decide(
        self, discrepancy_id: uuid.UUID, status: DiscrepancyStatus, note: str | None
    ) -> DiscrepancyRead:
        row = await self._discrepancies.get_for_update(discrepancy_id)
        if row is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["discrepancy_not_found"])
        if row.status != DiscrepancyStatus.OPEN:
            raise ConflictError(
                copy.LETTERS_OF_CREDIT["discrepancy_not_open"], details={"status": row.status}
            )
        if self._ctx.actor_id is None:
            raise ConflictError("A person must accept or dismiss a discrepancy.")
        row.status = status
        row.resolved_by = self._ctx.actor_id
        row.resolved_at = clock.now()
        row.resolution_note = note
        await self._discrepancies.flush()
        await self._discrepancies.refresh(row)
        await self._audit.record(
            self._ctx,
            action=AuditAction.APPROVE
            if status is DiscrepancyStatus.ACCEPTED
            else AuditAction.REJECT,
            subject_type=DISCREPANCY,
            subject_id=row.id,
            summary=f"Discrepancy {status.value}: {row.rule_name}",
            changes={"status": {"from": DiscrepancyStatus.OPEN.value, "to": status.value}},
        )
        await self._events.append(
            self._ctx,
            type=f"discrepancy.{status.value}",
            subject_type=DISCREPANCY,
            subject_id=row.id,
            payload={"shipment_id": str(row.shipment_id), "severity": row.severity},
        )
        return DiscrepancyRead.model_validate(row)

    async def _reconcile(
        self,
        run: CheckRun,
        findings: list[Finding],
        rule_ids: dict[str, uuid.UUID],
        *,
        evaluated: set[str],
        present: set[str],
    ) -> tuple[list[Discrepancy], list[Discrepancy]]:
        existing = {
            d.fingerprint: d
            for d in await self._discrepancies.for_shipment(run.shipment_id, lock=True)
        }
        touched: list[Discrepancy] = []
        seen: set[str] = set()
        # A finding links to its subject document only when that document is ours (ADR 0040);
        # the ids the caller sent stay in `sources` either way.
        known_documents = await self._discrepancies.existing_documents(
            {s.document_id for f in findings for s in f.sources if s.document_id}
        )
        for f in findings:
            seen.add(f.fingerprint)
            values = {
                "check_rule_id": rule_ids.get(f.rule_key),
                "rule_key": f.rule_key,
                "rule_name": f.rule_name,
                "field_key": f.field_key,
                "operator": f.operator.value,
                "severity": f.severity.value,
                "reference": f.reference,
                "subject_source": f.subject_source,
                # The document the finding is about (ADR 0040: a foreign key to documents).
                "subject_document_id": next(
                    (
                        s.document_id
                        for s in f.sources
                        if s.role == "subject" and s.document_id in known_documents
                    ),
                    None,
                ),
                "sources": [s.model_dump(mode="json") for s in f.sources],
                "explanation": f.explanation,
                "suggested_fix": f.suggested_fix,
                "last_check_run_id": run.id,
            }
            row = existing.get(f.fingerprint)
            if row is None:
                row = await self._discrepancies.add(
                    Discrepancy(
                        tenant_id=self._ctx.tenant_id,
                        shipment_id=run.shipment_id,
                        check_run_id=run.id,
                        fingerprint=f.fingerprint,
                        **values,
                    )
                )
            else:
                for key, value in values.items():
                    setattr(row, key, value)
                if row.status == DiscrepancyStatus.FIXED:
                    row.status = DiscrepancyStatus.OPEN
                    row.resolved_at = None
            touched.append(row)
        fixed: list[Discrepancy] = []
        for fingerprint, row in existing.items():
            if fingerprint in seen or row.status != DiscrepancyStatus.OPEN:
                continue
            if row.rule_key in evaluated and (
                row.subject_source is None or row.subject_source in present
            ):
                row.status = DiscrepancyStatus.FIXED
                row.resolved_at = clock.now()
                row.last_check_run_id = run.id
                fixed.append(row)
        await self._discrepancies.flush()
        for row in [*touched, *fixed]:
            await self._discrepancies.refresh(row)
        return touched, fixed

    @staticmethod
    def _run_read(
        run: CheckRun, discrepancies: Sequence[Discrepancy], fixed: Sequence[Discrepancy]
    ) -> CheckRunRead:
        order = {Severity.BLOCKING: 0, Severity.WARNING: 1, Severity.INFO: 2}
        rows = sorted(
            (d for d in discrepancies if d.id not in {f.id for f in fixed}),
            key=lambda d: (order[Severity(d.severity)], d.rule_key, d.subject_source or "", d.id),
        )
        return CheckRunRead(
            id=run.id,
            shipment_id=run.shipment_id,
            lc_id=run.lc_id,
            trigger=CheckRunTrigger(run.trigger),
            as_of=run.as_of,
            started_at=run.started_at,
            finished_at=run.finished_at,
            rules_source="starter" if run.rules_source == "starter" else "tenant",
            rules_evaluated=run.rules_evaluated,
            blocking_count=run.blocking_count,
            warning_count=run.warning_count,
            info_count=run.info_count,
            discrepancies=[DiscrepancyRead.model_validate(d) for d in rows],
            fixed_discrepancy_ids=[f.id for f in fixed],
        )


def _count(findings: Sequence[Finding], severity: Severity) -> int:
    return sum(1 for f in findings if f.severity is severity)
