"""LC clause review (#200, BM-122/127; `POST /letters-of-credit/{id}/clause-review`).

Document check must be on (the route answers 409 `ai_feature_disabled` otherwise). The LC is read
with the member's permissions for its role (an import LC needs finance), and writing findings
needs the role's write permission. Code numbers the 46A/47A clauses and gathers the facts of the
linked sales order (or import purchase order) and shipment; a quarantined reader (no tools) returns
findings; code keeps only findings whose quote is verbatim in their clause and in the stored
46A/47A text (`app.ai.lc.clause_review.verify`). Each kept finding becomes an open AI suggestion on
the LC (field `clause:<id>`, job `lc_clause_review`) with the quote as its evidence; a re-run
supersedes the open findings of the previous one. Nothing else is written: the deterministic
scrutiny checklist stays the source of truth and a person decides each finding.

Manual twin: the scrutiny checklist (`GET/PUT /letters-of-credit/{id}/scrutiny`).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.ai.lc.clause_review import (
    TASK,
    LcClauseReviewReader,
    clauses_of,
    output_type_for,
    review_input,
    verify,
)
from app.core.constants import AIRunStatus, AuditAction
from app.core.copy.ai_twins_customs_lc import LC_CLAUSE_REVIEW
from app.core.exceptions import (
    PermissionDeniedError,
    UnprocessableError,
    UpstreamUnavailableError,
)
from app.core.permissions import Permission
from app.core.rules_constants import LCRole
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository
from app.repositories.lc_clause_review import LcClauseReviewRepository
from app.schemas.ai_suggestion import AISuggestionCreate
from app.schemas.lc_clause_review import LCClauseReviewRead
from app.schemas.letter_of_credit import LCRead
from app.services.ai_suggestion_service import AISuggestionService
from app.services.letter_of_credit_service import LetterOfCreditService

WORKFLOW = "letters_of_credit"
SUBJECT = SubjectType.LETTER_OF_CREDIT.value
# The quote is proven verbatim; whether the finding is right is a person's call. One fixed,
# middling confidence says exactly that (never a model rating).
FINDING_CONFIDENCE = Decimal("0.5")
_WRITE_NEEDS: dict[LCRole, Permission] = {
    LCRole.BENEFICIARY: Permission.TRADE_WRITE,
    LCRole.APPLICANT: Permission.FINANCE_WRITE,
}


def lc_facts(lc: LCRead) -> dict[str, str]:
    """The LC's own typed terms (from our record of it) the clauses are read against."""

    def d(value: object) -> str:
        return "" if value is None else str(value)

    return {
        "lc.role": lc.role.value,
        "lc.amount": f"{lc.currency} {format(lc.amount.normalize(), 'f')}",
        "lc.tolerance": f"+{lc.tolerance_plus_pct.normalize():f}% / "
        f"-{lc.tolerance_minus_pct.normalize():f}%",
        "lc.expiry_date": d(lc.expiry_date),
        "lc.latest_shipment_date": d(lc.latest_shipment_date),
        "lc.presentation_days": d(lc.presentation_days),
        "lc.port_of_loading": d(lc.port_of_loading),
        "lc.port_of_discharge": d(lc.port_of_discharge),
        "lc.partial_shipments": d(lc.partial_shipments.value if lc.partial_shipments else None),
        "lc.transhipment": d(lc.transhipment.value if lc.transhipment else None),
    }


class LcClauseReviewService:
    def __init__(
        self,
        ctx: TenantContext,
        lcs: LetterOfCreditService,
        reviews: LcClauseReviewRepository,
        reader: LcClauseReviewReader,
        suggestions: AISuggestionService,
        audit: AuditRepository,
        *,
        permissions: frozenset[Permission],
    ) -> None:
        self._ctx = ctx
        self._lcs = lcs
        self._reviews = reviews
        self._reader = reader
        self._suggestions = suggestions
        self._audit = audit
        self._permissions = permissions

    async def review(self, lc_id: uuid.UUID) -> LCClauseReviewRead:
        """404 not found or not readable for its role; 403 without the role's write permission;
        422 `lc_clause_review_no_clauses`; 503 `lc_clause_review_deferred`; 422
        `lc_clause_review_failed` when the model gave nothing usable."""
        lc = await self._lcs.get(lc_id)
        need = _WRITE_NEEDS[lc.role]
        if need not in self._permissions:
            raise PermissionDeniedError(
                "You don't have permission to do that.",
                context={"permission": need.value, "role": lc.role.value},
            )
        clauses = clauses_of(
            [(d.position, d.raw_clause) for d in lc.documents],
            [(c.position, c.raw_clause) for c in lc.conditions],
            lc.documents_required_text,
            lc.additional_conditions_text,
        )
        if not clauses:
            raise UnprocessableError(
                LC_CLAUSE_REVIEW["no_clauses"], details={"code": "lc_clause_review_no_clauses"}
            )
        facts = {**lc_facts(lc), **await self._order_facts(lc)}
        fact_keys = [k for k, v in facts.items() if v.strip()]
        result = await self._reader.review(
            self._ctx,
            review_input(clauses, facts, f"letter_of_credit:{lc.id}"),
            output_type=output_type_for(clauses, fact_keys),
            workflow=WORKFLOW,
            node="clause_review",
            shipment_id=lc.shipment_id,
        )
        if result.status is AIRunStatus.DEFERRED:
            raise UpstreamUnavailableError(
                LC_CLAUSE_REVIEW["deferred"], details={"code": "lc_clause_review_deferred"}
            )
        if not result.ok or result.output is None:
            raise UnprocessableError(
                LC_CLAUSE_REVIEW["failed"],
                details={"code": "lc_clause_review_failed", "status": result.status.value},
            )
        checked = verify(
            result.output.findings,
            clauses,
            {"46A": lc.documents_required_text, "47A": lc.additional_conditions_text},
            fact_keys,
        )
        superseded = await self._reviews.supersede_job(
            subject_type=SUBJECT, subject_id=lc.id, job=TASK
        )
        findings = []
        for f in checked.kept:
            findings.append(
                await self._suggestions.create(
                    AISuggestionCreate(
                        subject_type=SUBJECT,
                        subject_id=lc.id,
                        field=f"clause:{f.clause_id}",
                        suggested_value={
                            "clause_id": f.clause_id,
                            "quote": f.quote,
                            "finding": f.finding,
                            "severity": f.severity.value,
                            "related_fields": list(f.related_fields),
                        },
                        evidence=[
                            {
                                "source_type": SUBJECT,
                                "source_id": str(lc.id),
                                "quote": f.quote,
                                "locator": {"tag": f.tag, "clause_id": f.clause_id},
                            }
                        ],
                        confidence=FINDING_CONFIDENCE,
                        ai_run_id=result.run.id,
                        job=TASK,
                    )
                )
            )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE.value,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=LC_CLAUSE_REVIEW["reviewed"].format(kept=len(findings)),
            changes={
                "clauses_reviewed": len(clauses),
                "kept": [f.clause_id for f in checked.kept],
                "dropped": checked.dropped,
                "superseded": [str(i) for i in superseded],
            },
            ai_run_id=result.run.id,
        )
        return LCClauseReviewRead(
            letter_of_credit_id=lc.id,
            ai_run_id=result.run.id,
            clauses_reviewed=len(clauses),
            findings=findings,
            dropped=len(checked.dropped),
            superseded=len(superseded),
        )

    async def _order_facts(self, lc: LCRead) -> dict[str, str]:
        """The first linked sales order (export) or the import purchase order, and the first
        linked shipment."""
        facts: dict[str, str] = {}
        order_id = lc.sales_order_id or next(
            (link.subject_id for link in lc.links if link.subject_type.value == "sales_order"),
            None,
        )
        if lc.role is LCRole.APPLICANT and lc.purchase_order_id is not None:
            facts.update(await self._reviews.purchase_order_facts(lc.purchase_order_id))
        elif order_id is not None:
            facts.update(await self._reviews.sales_order_facts(order_id))
        shipment_id = lc.shipment_id or next(
            (link.subject_id for link in lc.links if link.subject_type.value == "shipment"), None
        )
        if shipment_id is not None:
            facts.update(await self._reviews.shipment_facts(shipment_id))
        return facts
