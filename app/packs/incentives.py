"""Reusable blocker rules for incentive programmes (ADR 0045). Packs compose these; each rule is
pure: `IncentiveFacts` in, a `Blocker` or None out. Messages are the pack's copy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from app.packs.base import Blocker, BlockerAction, IncentiveFacts, IncentiveRule, add_months


def declaration_required(document: str) -> IncentiveRule:
    """The claim needs the customs declaration (e.g. the shipping bill) on file."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        if f.declaration_ref:
            return None
        return Blocker("declaration_missing", f"Add the {document} number and date to this claim.")

    return rule


def flag_required(key: str, code: str, message: str, correction: str) -> IncentiveRule:
    """A declaration fact must be true (e.g. the RoDTEP claim was declared on the shipping bill).
    Not stated counts as missing; the broker is asked to amend."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        if f.declaration_ref and f.declaration.get(key) is not True:
            return Blocker(code, message, BlockerAction.AMEND_DECLARATION, correction)
        return None

    return rule


def flag_pending(key: str, code: str, message: str) -> IncentiveRule:
    """A step someone else takes (e.g. the carrier's export manifest) must be done; nothing to
    draft, the tenant waits or chases."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        if f.declaration_ref and f.declaration.get(key) is not True:
            return Blocker(code, message)
        return None

    return rule


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None or isinstance(value, float):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def declared_value_matches(
    *, value_key: str, currency_key: str, document: str, tolerance: Decimal
) -> IncentiveRule:
    """The invoice value declared to customs must equal our invoice (same currency, within
    `tolerance` major units); a mismatch blocks refunds and incentives until amended."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        if not f.declaration_ref or f.invoice_amount is None or f.invoice_currency is None:
            return None
        declared = _decimal(f.declaration.get(value_key))
        currency = f.declaration.get(currency_key)
        if declared is None:
            return None  # not stated yet: nothing to compare
        currency = str(currency).upper() if currency else f.invoice_currency
        ours = f"{f.invoice_currency} {f.invoice_amount:,.2f}"
        if currency == f.invoice_currency and abs(declared - f.invoice_amount) <= tolerance:
            return None
        theirs = f"{currency} {declared:,.2f}"
        return Blocker(
            "value_mismatch",
            f"Invoice value on the {document} ({theirs}) doesn't match invoice "
            f"{f.invoice_ref or ''} ({ours}).".replace(" ()", ""),
            BlockerAction.AMEND_DECLARATION,
            f"Invoice value: declared {theirs}, our invoice {f.invoice_ref or ''} is {ours}.",
        )

    return rule


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def fact_required(key: str, code: str, message: str) -> IncentiveRule:
    """A fact the person records on the claim (an import entry number, an authorisation number)
    must be there. Nothing to draft: the tenant adds it."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        value = f.declaration.get(key)
        if value is True or _text(value):
            return None
        return Blocker(code, message)

    return rule


def date_fact_required(key: str, code: str, message: str) -> IncentiveRule:
    """A date fact (ISO `YYYY-MM-DD`) must be there and be a real date, not in the future."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        try:
            found = date.fromisoformat(_text(f.declaration.get(key)))
        except ValueError:
            return Blocker(code, message)
        return None if found <= f.today else Blocker(code, message)

    return rule


def exported_within(
    *, months: int, from_key: str, code: str, message: str, claim_types: frozenset[str]
) -> IncentiveRule:
    """For the listed claim types, the export (the claim's declaration date) must fall within
    `months` of the date fact `from_key` (US unused-merchandise drawback: 5 years of import)."""

    def rule(f: IncentiveFacts) -> Blocker | None:
        if (f.claim_type or "") not in claim_types or f.declaration_date is None:
            return None
        try:
            start = date.fromisoformat(_text(f.declaration.get(from_key)))
        except ValueError:
            return None  # `date_fact_required` reports it
        if f.declaration_date <= add_months(start, months):
            return None
        return Blocker(code, message)

    return rule
