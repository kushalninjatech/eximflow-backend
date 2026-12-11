"""LC clause review with AI (#200; LC-03b) — thin.

Document check must be on (409 `ai_feature_disabled` while it is off or in shadow). Each finding
on a 46A/47A clause is an open AI suggestion on the LC, quoting the clause; a person accepts or
dismisses it in `/ai/suggestions`. The scrutiny checklist (the manual twin) is not changed.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import require_ai, require_any
from app.api.deps.lc_clause_review import get_lc_clause_review_service
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.permissions import Permission
from app.schemas.lc_clause_review import LCClauseReviewRead
from app.services.lc_clause_review_service import LcClauseReviewService

router = APIRouter(prefix="/letters-of-credit", tags=["letters of credit"])


@router.post(
    "/{letter_of_credit_id}/clause-review",
    operation_id="review_lc_clauses",
    response_model=LCClauseReviewRead,
    dependencies=[
        Depends(require_any(Permission.TRADE_WRITE, Permission.FINANCE_WRITE)),
        Depends(require_ai(AIFeature.DOCUMENT_CHECK)),
    ],
    summary="Review an LC's 46A/47A clauses with AI against the order and shipment",
    openapi_extra=screens("LC-03b"),
)
async def review_lc_clauses(
    letter_of_credit_id: uuid.UUID,
    service: Annotated[LcClauseReviewService, Depends(get_lc_clause_review_service)],
) -> LCClauseReviewRead:
    """Findings whose quote is not verbatim in their clause are dropped. A re-run supersedes the
    previous run's open findings. 403 without the LC role's write permission; 404 not found; 422
    `lc_clause_review_no_clauses` / `lc_clause_review_failed`; 503 `lc_clause_review_deferred`."""
    return await service.review(letter_of_credit_id)
