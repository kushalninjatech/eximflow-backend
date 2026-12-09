"""The company's own registrations and bank accounts from document text (ADR 0724 decision 5).

Rules only, never a model: bank values never go to one. #688 replaces this stub.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services.onboarding.handlers import PageText, RawProposal


def propose_company_facts(
    pages: Sequence[PageText], *, home_country: str, company_names: Sequence[str]
) -> list[RawProposal]:
    """Stub: proposes nothing."""
    del pages, home_country, company_names
    return []
