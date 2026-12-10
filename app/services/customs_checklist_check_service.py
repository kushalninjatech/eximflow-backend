"""The broker's customs checklist compared field by field with our records (#647, ADR 0720;
CUS-03).

Deterministic: no model is called here. The reading of the checklist (Document reading, or the
person typing its fields, the manual twin) has already put its values in `document_fields`;
values are compared whatever their review status, and each finding says whether a person
confirmed the checklist's value.

Our records are the ones the consistency view uses (ADR 0125): the shipment's master data as
documents print it, the first invoice and packing list, plus the company's live registrations,
its default bank account, the live export declaration and the shipment's incentive claims. Only
the values the rules name are exposed (no costs).

The comparison is re-runnable on the latest pending version; a finding whose result and both
values are unchanged keeps the person's decision. Only the person's decision route writes a
decision.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.customs_constants import (
    DECIDABLE_RESULTS,
    ChecklistStatus,
    CheckResult,
    CustomsDeclarationStatus,
    FindingDecision,
    RoundStatus,
)
from app.core.document_constants import HUMAN_FIELD_STATUSES
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.payment_constants import IncentiveStatus
from app.core.shipment_constants import TERMINAL_STATUSES
from app.core.tenancy import TenantContext
from app.models.customs import CustomsChecklist, CustomsChecklistFinding, CustomsJob
from app.models.document import DocumentField
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.compose import ComposeRepositories
from app.repositories.customs import (
    CustomsChecklistFindingRepository,
    CustomsChecklistRepository,
    CustomsDeclarationRepository,
    CustomsJobRepository,
    CustomsLookupRepository,
    ShipmentFacts,
)
from app.repositories.extraction import ExtractionRunRepository
from app.repositories.payments import IncentiveRepository
from app.rules.checks import normalize as n
from app.rules.checks.model import FieldData
from app.rules.customs_checklist import (
    FieldRule,
    Finding,
    Line,
    Value,
    compare,
    round_statuses,
    rule_order,
    rules_for,
)
from app.schemas.customs import CorrectionRead
from app.schemas.customs_checklist_check import (
    ChecklistComparisonRead,
    ChecklistComparisonSummary,
    ChecklistFindingRead,
    FindingDecisionIn,
)
from app.services.compose.context import MasterSnapshot
from app.services.compose.loader import SnapshotLoader
from app.services.consistency_service import ConsistencyService

SUBJECT = "shipment"
_LINE_FIELDS = ("line.description", "line.hs_code", "line.quantity", "line.amount")
_REF = re.compile(r"^(line|row):(\d+)$")
_UNIT = re.compile(r"[A-Za-z][A-Za-z0-9. ]*$")
# The bank's code with customs also stands on the company's bank account (ADR 0078).
_BANK_CODE_KEY = "shipper.bank_code"


class CustomsChecklistCheckService:
    def __init__(
        self,
        ctx: TenantContext,
        jobs: CustomsJobRepository,
        checklists: CustomsChecklistRepository,
        findings: CustomsChecklistFindingRepository,
        declarations: CustomsDeclarationRepository,
        lookup: CustomsLookupRepository,
        compose: ComposeRepositories,
        consistency: ConsistencyService,
        incentives: IncentiveRepository,
        runs: ExtractionRunRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._jobs = jobs
        self._checklists = checklists
        self._findings = findings
        self._declarations = declarations
        self._lookup = lookup
        self._compose = compose
        self._consistency = consistency
        self._incentives = incentives
        self._runs = runs
        self._audit = audit
        self._events = events

    # ---------------------------------------------------------------- routes

    async def get(self, shipment_id: uuid.UUID, version_no: int) -> ChecklistComparisonRead:
        shipment = await self._shipment(shipment_id)
        job, checklist = await self._version(shipment, version_no, lock=False)
        return await self._read(shipment, job, checklist)

    async def compare(self, shipment_id: uuid.UUID, version_no: int) -> ChecklistComparisonRead:
        shipment = await self._shipment(shipment_id, write=True)
        job, checklist = await self._version(shipment, version_no, lock=True)
        await self._ensure_pending_latest(job, checklist)
        active = await self._runs.active_for_document(checklist.document_id)
        if active is not None:
            raise ConflictError(
                copy.CUSTOMS["checklist_reading"],
                details={"code": "checklist_reading", "status": active.status},
            )
        country = await self._country(shipment)
        rules = rules_for(country)
        ck_values, ck_lines = await self._checklist_side(checklist.document_id)
        ours, our_lines = await self._our_side(shipment, rules, country)
        produced = compare(ck_values, ck_lines, ours, our_lines, rules)
        previous = await self._previous(job, checklist)
        rounds = round_statuses(await self._previous_map(previous), produced)
        await self._store(checklist, produced, rounds)
        checklist.compared_at = clock.now()
        checklist.updated_by = self._ctx.actor_id
        await self._checklists.flush()
        counts = Counter(f.result for f in produced)
        totals = {r.value: counts.get(r.value, 0) for r in CheckResult}
        await self._log(
            shipment,
            AuditAction.UPDATE,
            copy.CUSTOMS["checklist_compared"].format(
                ref=shipment.ref,
                version=checklist.version_no,
                blocking=totals[CheckResult.BLOCKING.value],
                check=totals[CheckResult.CHECK.value],
            ),
            "customs_checklist.compared",
            {
                "checklist_id": str(checklist.id),
                "version_no": checklist.version_no,
                "counts": totals,
            },
        )
        return await self._read(shipment, job, checklist)

    async def decide(
        self,
        shipment_id: uuid.UUID,
        version_no: int,
        finding_id: uuid.UUID,
        data: FindingDecisionIn,
        *,
        expected_version: int,
    ) -> ChecklistFindingRead:
        shipment = await self._shipment(shipment_id, write=True)
        _, checklist = await self._version(shipment, version_no, lock=True)
        finding = await self._findings.locked(checklist.id, finding_id)
        if finding is None:
            raise NotFoundError(copy.CUSTOMS["finding_not_found"])
        if checklist.status != ChecklistStatus.PENDING.value:
            raise ConflictError(
                copy.CUSTOMS["checklist_decided"],
                details={"code": "checklist_decided", "status": checklist.status},
            )
        if finding.result not in {r.value for r in DECIDABLE_RESULTS}:
            raise ConflictError(
                copy.CUSTOMS["finding_not_decidable"],
                details={"code": "finding_not_decidable", "result": finding.result},
            )
        ensure_version(expected_version, finding.version)
        before = finding.decision
        finding.decision = data.decision.value
        finding.decision_note = data.note
        finding.decided_by = self._ctx.actor_id
        finding.decided_at = clock.now()
        finding.version += 1
        finding.updated_by = self._ctx.actor_id
        await self._findings.flush()
        await self._findings.refresh(finding)
        label = _label(finding.field_key, finding.row_ref)
        await self._log(
            shipment,
            AuditAction.UPDATE,
            copy.CUSTOMS["finding_decided"].format(
                ref=shipment.ref,
                version=checklist.version_no,
                field=label,
                decision=copy.CUSTOMS_CHECK_DECISIONS[data.decision.value],
            ),
            "customs_checklist.finding_decided",
            {
                "checklist_id": str(checklist.id),
                "finding_id": str(finding.id),
                "field_key": finding.field_key,
                "decision": data.decision.value,
            },
            changes={"finding.decision": {"from": before, "to": finding.decision}},
        )
        return _finding_read(finding)

    # ---------------------------------------------------------------- loading

    async def _shipment(self, shipment_id: uuid.UUID, *, write: bool = False) -> ShipmentFacts:
        shipment = await self._lookup.shipment(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        if write and shipment.status in {s.value for s in TERMINAL_STATUSES}:
            raise ConflictError(copy.SHIPMENT["closed"], details={"code": "shipment_closed"})
        return shipment

    async def _version(
        self, shipment: ShipmentFacts, version_no: int, *, lock: bool
    ) -> tuple[CustomsJob, CustomsChecklist]:
        job = await self._jobs.for_shipment(shipment.id, lock=lock)
        checklist: CustomsChecklist | None = None
        if job is not None:
            if lock:
                checklist = await self._checklists.by_version(job.id, version_no)
            else:
                checklist = next(
                    (
                        c
                        for c in await self._checklists.for_job(job.id)
                        if c.version_no == version_no
                    ),
                    None,
                )
        if job is None or checklist is None:
            raise NotFoundError(copy.CUSTOMS["checklist_not_found"])
        return job, checklist

    async def _ensure_pending_latest(self, job: CustomsJob, checklist: CustomsChecklist) -> None:
        if checklist.status in (ChecklistStatus.APPROVED.value, ChecklistStatus.RETURNED.value):
            raise ConflictError(
                copy.CUSTOMS["checklist_decided"],
                details={"code": "checklist_decided", "status": checklist.status},
            )
        latest = await self._checklists.latest(job.id)
        if latest is None or latest.id != checklist.id:
            raise ConflictError(
                copy.CUSTOMS["checklist_not_latest"],
                details={
                    "code": "checklist_not_latest",
                    "latest_version_no": latest.version_no if latest else None,
                },
            )

    async def _country(self, shipment: ShipmentFacts) -> str | None:
        if shipment.trade_direction == "export" and shipment.origin_country:
            return shipment.origin_country
        return await self._lookup.tenant_country(self._ctx.tenant_id)

    async def _previous(
        self, job: CustomsJob, checklist: CustomsChecklist
    ) -> CustomsChecklist | None:
        earlier = [
            c for c in await self._checklists.for_job(job.id) if c.version_no < checklist.version_no
        ]
        return earlier[-1] if earlier else None

    async def _previous_map(
        self, previous: CustomsChecklist | None
    ) -> dict[tuple[str, str | None], tuple[str, str | None, str | None]]:
        if previous is None:
            return {}
        return {
            (f.field_key, f.row_ref): (f.result, f.decision, f.checklist_value)
            for f in await self._findings.for_checklist(previous.id)
        }

    async def _checklist_side(self, document_id: uuid.UUID) -> tuple[dict[str, Value], list[Line]]:
        """The checklist's values as read or typed: header fields and its item rows."""
        fields = await self._compose.lookups.document_fields([document_id])
        header: dict[str, Value] = {}
        rows: dict[int, dict[str, DocumentField]] = defaultdict(dict)
        for f in fields:
            if f.row_index is not None:
                if f.field_key in _LINE_FIELDS:
                    rows[f.row_index][f.field_key] = f
                continue
            value = _field_value(f)
            if value is None or f.field_key in header:
                continue
            header[f.field_key] = Value(
                value, field_id=f.id, confirmed=f.status in HUMAN_FIELD_STATUSES
            )
        lines = [_checklist_line(index, row) for index, row in sorted(rows.items())]
        return header, lines

    async def _our_side(
        self, shipment: ShipmentFacts, rules: Sequence[FieldRule], country: str | None
    ) -> tuple[dict[str, Value], list[Line]]:
        record = await self._compose.shipments.shipments.get_live(shipment.id)
        if record is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        master = await SnapshotLoader(self._compose, self._ctx.tenant_id).matrix_master(record)
        matrix = (await self._consistency.matrix(shipment.id)).fields

        def cell(key: str, *sources: str) -> Value | None:
            for source in sources:
                sv = matrix.get(key, {}).get(source)
                if sv is not None and not sv.is_empty and sv.value is not None:
                    return Value(sv.value, source=source)
            return None

        ours: dict[str, Value | None] = {
            "invoice.number": cell("invoice.number", "CI"),
            "invoice.date": cell("invoice.date", "CI"),
            "invoice.currency": cell("invoice.currency", "MASTER"),
            "invoice.amount": cell("invoice.amount", "MASTER"),
            "incoterm": _snap(master.incoterm if master else None) or cell("incoterm", "MASTER"),
            "buyer.name": _snap(master.buyer.name if master else None),
            "transport.pol": cell("transport.pol", "MASTER"),
            "transport.pod": cell("transport.pod", "MASTER"),
            "goods.destination_country": _snap(
                (master.destination_country if master else None) or record.destination_country
            ),
            "goods.hs_code": cell("goods.hs_code", "MASTER"),
            "goods.packages_count": cell("goods.packages_count", "MASTER"),
            "goods.net_weight_kg": cell("goods.net_weight_kg", "MASTER", "PL"),
            "goods.gross_weight_kg": cell("goods.gross_weight_kg", "MASTER", "PL"),
            "goods.marks": _marks(master) or cell("goods.marks", "PL"),
        }
        rate = await self._exchange_rate(shipment)
        if rate is not None:
            ours["customs.exchange_rate"] = Value(rate, source="declaration")
        incoterm = ours["incoterm"]
        if incoterm is not None and n.alnum_upper(str(incoterm.value)) == "FOB":
            amount = ours["invoice.amount"]
            ours["customs.value"] = Value(amount.value, source="MASTER") if amount else None
        currency = ours["invoice.currency"]
        ours.update(
            await self._pack_values(
                shipment, rules, country, str(currency.value) if currency else None
            )
        )
        return {k: v for k, v in ours.items() if v is not None}, _our_lines(master)

    async def _exchange_rate(self, shipment: ShipmentFacts) -> Decimal | None:
        """The live export declaration's rate (draft or filed, not cancelled): the latest one."""
        live = [
            d
            for d in await self._declarations.for_shipment(shipment.id)
            if d.trade_direction == "export"
            and d.status != CustomsDeclarationStatus.CANCELLED.value
        ]
        return live[-1].exchange_rate if live else None

    async def _pack_values(
        self,
        shipment: ShipmentFacts,
        rules: Sequence[FieldRule],
        country: str | None,
        currency: str | None,
    ) -> dict[str, Value | None]:
        """Values the pack's rules name by source: `registration:<type>`, `incentive:<programme>`
        and `rule` (always expected)."""
        out: dict[str, Value | None] = {}
        registrations: dict[str, list[str]] | None = None
        claims: set[str] | None = None
        for rule in rules:
            kind, _, code = rule.source.partition(":")
            if kind == "registration" and country:
                if registrations is None:
                    registrations = defaultdict(list)
                    for reg in await self._compose.registrations.live_on(
                        country, clock.now().date(), entity_id=shipment.entity_id
                    ):
                        registrations[reg.type_code.upper()].append(reg.number)
                numbers = list(registrations.get(code, []))
                if rule.key == _BANK_CODE_KEY and currency:
                    account = await self._compose.bank_accounts.default_for(
                        currency, entity_id=shipment.entity_id
                    )
                    if account is not None and account.ad_code:
                        numbers.append(account.ad_code)
                out[rule.key] = _registration_value(rule, code, numbers)
            elif kind == "incentive":
                if claims is None:
                    claims = {
                        c.programme_code.upper()
                        for c in await self._incentives.for_shipment(shipment.id)
                        if c.status != IncentiveStatus.REJECTED.value
                    }
                out[rule.key] = Value(True, source=rule.source) if code in claims else None
            elif kind == "rule":
                out[rule.key] = Value(True, source=rule.source)
        return out

    # ---------------------------------------------------------------- storing

    async def _store(
        self,
        checklist: CustomsChecklist,
        produced: Sequence[Finding],
        rounds: Mapping[tuple[str, str | None], str | None],
    ) -> None:
        existing = {
            (f.field_key, f.row_ref): f for f in await self._findings.for_checklist(checklist.id)
        }
        added: list[CustomsChecklistFinding] = []
        for f in produced:
            key = (f.field_key, f.row_ref)
            row = existing.pop(key, None)
            status = rounds.get(key)
            if row is None:
                added.append(
                    CustomsChecklistFinding(
                        tenant_id=self._ctx.tenant_id,
                        checklist_id=checklist.id,
                        field_key=f.field_key,
                        row_ref=f.row_ref,
                        result=f.result,
                        rule=f.rule,
                        checklist_value=f.checklist_value,
                        our_value=f.our_value,
                        our_source=f.our_source,
                        document_field_id=f.document_field_id,
                        checklist_confirmed=f.checklist_confirmed,
                        round_status=status,
                        created_by=self._ctx.actor_id,
                        updated_by=self._ctx.actor_id,
                    )
                )
                continue
            same = (row.result, row.checklist_value, row.our_value) == (
                f.result,
                f.checklist_value,
                f.our_value,
            )
            changed = not same or (
                row.rule,
                row.our_source,
                row.document_field_id,
                row.checklist_confirmed,
                row.round_status,
            ) != (f.rule, f.our_source, f.document_field_id, f.checklist_confirmed, status)
            if not changed:
                continue
            row.result = f.result
            row.rule = f.rule
            row.checklist_value = f.checklist_value
            row.our_value = f.our_value
            row.our_source = f.our_source
            row.document_field_id = f.document_field_id
            row.checklist_confirmed = f.checklist_confirmed
            row.round_status = status
            if not same:
                # A different difference: the person decides it afresh.
                row.decision = None
                row.decision_note = None
                row.decided_by = None
                row.decided_at = None
            row.version += 1
            row.updated_by = self._ctx.actor_id
        await self._findings.flush()
        await self._findings.delete_ids([row.id for row in existing.values()])
        self._findings.add_all(added)
        await self._findings.flush()

    # ---------------------------------------------------------------- reading

    async def _read(
        self, shipment: ShipmentFacts, job: CustomsJob, checklist: CustomsChecklist
    ) -> ChecklistComparisonRead:
        previous = await self._previous(job, checklist)
        rows = await self._findings.for_checklist(checklist.id)
        order = rule_order(rules_for(await self._country(shipment)))
        rows.sort(key=lambda f: (order.get(f.field_key, len(order)), _ref_key(f.row_ref)))
        findings = [_finding_read(f) for f in rows]
        counts = Counter(f.result.value for f in findings)
        rounds = Counter(f.round_status.value for f in findings if f.round_status is not None)
        summary = ChecklistComparisonSummary(
            **{r.value: counts.get(r.value, 0) for r in CheckResult},
            open_blocking=sum(
                1
                for f in findings
                if f.result is CheckResult.BLOCKING
                and f.decision in (None, FindingDecision.ASK_BROKER)
            ),
            **{s.value: rounds.get(s.value, 0) for s in RoundStatus},
        )
        corrections = [
            CorrectionRead(
                field=f.label, found=f.checklist_value, expected=f.our_value, note=f.decision_note
            )
            for f in findings
            if f.decision is FindingDecision.ASK_BROKER
        ]
        return ChecklistComparisonRead(
            checklist_id=checklist.id,
            version_no=checklist.version_no,
            document_id=checklist.document_id,
            status=ChecklistStatus(checklist.status),
            compared_at=checklist.compared_at,
            previous_version_no=previous.version_no if previous else None,
            summary=summary,
            findings=findings,
            suggested_corrections=corrections,
        )

    async def _log(
        self,
        shipment: ShipmentFacts,
        action: AuditAction,
        summary: str,
        event: str,
        payload: dict[str, Any],
        *,
        changes: dict[str, Any] | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            payload={"ref": shipment.ref, **payload},
        )


# ---------------------------------------------------------------- helpers


def _snap(value: str | None) -> Value | None:
    return Value(value, source="MASTER") if value else None


def _marks(master: MasterSnapshot | None) -> Value | None:
    if master is None:
        return None
    marks = list(
        dict.fromkeys(ln.marks.strip() for ln in master.lines if ln.marks and ln.marks.strip())
    )
    return Value("\n".join(marks), source="MASTER") if marks else None


def _our_lines(master: MasterSnapshot | None) -> list[Line]:
    if master is None:
        return []
    return [
        Line(
            ref=f"line:{ln.line_no}",
            hs=ln.hs_code,
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            amount=ln.amount,
            source="MASTER",
        )
        for ln in master.lines
    ]


def _registration_value(rule: FieldRule, code: str, numbers: list[str]) -> Value | None:
    numbers = [x for x in dict.fromkeys(numbers) if x]
    if not numbers:
        return None
    source = rule.source
    if rule.comparator == "text_contains":
        # The registration being live is the fact compared (IN: an LUT for zero-rated exports).
        return Value(code, source=source)
    if rule.comparator in ("one_of", "one_of_digits"):
        return Value(numbers, source=source)
    return Value(numbers[0], source=source)


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | Decimal):
        return Decimal(value)
    if isinstance(value, float | str):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return n.parse_decimal(value)
        return number if number.is_finite() else None
    return None


def _field_value(f: DocumentField) -> FieldData | None:
    """A stored field as comparison data: the normalised form where it is one, else the text."""
    norm = f.normalized
    if isinstance(norm, dict):
        if "amount" in norm:
            return _decimal(norm.get("amount")) or (f.value_text or None)
        if "value" in norm:
            value = norm.get("value")
            return _decimal(value) if value is not None else (f.value_text or None)
        return f.value_text or None
    if isinstance(norm, bool | int | str):
        return norm
    if isinstance(norm, float):
        return _decimal(norm)
    if isinstance(norm, list):
        return [str(v) for v in norm]
    return f.value_text or None


def _quantity(f: DocumentField | None) -> tuple[Decimal | None, str | None]:
    if f is None:
        return None, None
    norm = f.normalized
    if isinstance(norm, dict) and "value" in norm:
        unit = norm.get("unit_text") or norm.get("unit")
        return _decimal(norm.get("value")), str(unit) if unit else None
    text = f.value_text or ""
    unit_match = _UNIT.search(text.strip())
    return n.parse_decimal(text), unit_match.group(0).strip().upper() if unit_match else None


def _checklist_line(index: int, row: Mapping[str, DocumentField]) -> Line:
    qty, unit = _quantity(row.get("line.quantity"))
    amount_field = row.get("line.amount")
    amount = _field_value(amount_field) if amount_field is not None else None
    desc = row.get("line.description")
    hs = row.get("line.hs_code")
    return Line(
        ref=f"row:{index}",
        hs=(hs.value_text or (str(hs.normalized) if hs.normalized else None)) if hs else None,
        description=desc.value_text if desc else None,
        quantity=qty,
        unit=unit,
        amount=_decimal(amount) if amount is not None else None,
        field_ids={k: f.id for k, f in row.items()},
        confirmed={k: f.status in HUMAN_FIELD_STATUSES for k, f in row.items()},
    )


def _ref_key(ref: str | None) -> tuple[int, str, int]:
    if ref is None:
        return (0, "", 0)
    m = _REF.match(ref)
    if m is None:
        return (2, ref, 0)
    return (1, m[1], int(m[2]))


def _label(field_key: str, row_ref: str | None) -> str:
    fields = copy.CUSTOMS_CHECK_FIELDS
    label = fields.get(field_key) or copy.FIELD_LABELS.get(field_key) or field_key
    m = _REF.match(row_ref or "")
    if m is None:
        return label
    if m[1] == "row":
        return copy.CUSTOMS["checklist_row"].format(n=int(m[2]) + 1)
    if field_key == "line":
        return copy.CUSTOMS["line_item"].format(n=m[2])
    return copy.CUSTOMS["line_item_field"].format(n=m[2], field=label)


def _finding_read(f: CustomsChecklistFinding) -> ChecklistFindingRead:
    return ChecklistFindingRead.model_validate(
        {
            "id": f.id,
            "field_key": f.field_key,
            "label": _label(f.field_key, f.row_ref),
            "row_ref": f.row_ref,
            "result": f.result,
            "rule": f.rule,
            "checklist_value": f.checklist_value,
            "our_value": f.our_value,
            "our_source": f.our_source,
            "document_field_id": f.document_field_id,
            "checklist_confirmed": f.checklist_confirmed,
            "round_status": f.round_status,
            "decision": f.decision,
            "decision_note": f.decision_note,
            "decided_by": f.decided_by,
            "decided_at": f.decided_at,
            "version": f.version,
        }
    )
