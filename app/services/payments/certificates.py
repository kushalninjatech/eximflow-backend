"""Matching an imported realisation certificate (India: e-BRC) to open realisation records
(ADR 0104 §5). Pure and deterministic, Decimal only.

Candidates share the certificate's currency and name the same shipping bill (and date, when both
have one) or invoice number. The certificate's realised value must equal the sum of the records it
covers, to the currency's minor unit: all candidates, else exactly one, else the smallest subset.
Two equally good answers are ambiguous: nothing is guessed, a person decides.
"""

from __future__ import annotations

import itertools
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core.payment_constants import CertificateMatch
from app.services.payments.money import round_money

# Subsets are tried only below this many candidates (2^12 sums at most).
MAX_SUBSET_CANDIDATES = 12
_NON_ALNUM = re.compile(r"[^A-Z0-9]")


def normalise_ref(text: str | None) -> str | None:
    """Upper case, letters and digits only ("SB-7800/1" and "sb 78001" are the same)."""
    if text is None:
        return None
    value = _NON_ALNUM.sub("", text.upper())
    return value or None


@dataclass(frozen=True)
class CertificateFacts:
    currency: str
    amount: Decimal
    declaration_ref: str | None
    declaration_date: date | None
    bill_ref: str | None

    @property
    def references(self) -> tuple[str, ...]:
        found = (normalise_ref(self.declaration_ref), normalise_ref(self.bill_ref))
        return tuple(dict.fromkeys(r for r in found if r))


@dataclass(frozen=True)
class Candidate:
    id: uuid.UUID
    currency: str
    amount: Decimal
    realised_on: date
    declaration_ref: str | None
    declaration_date: date | None
    invoice_ref: str | None


@dataclass(frozen=True)
class MatchOutcome:
    status: CertificateMatch
    record_ids: tuple[uuid.UUID, ...] = ()
    # Why it isn't matched (`copy.CERTIFICATE_MATCH_NOTES` key).
    note: str | None = None


def names_it(cert: CertificateFacts, c: Candidate) -> bool:
    if c.currency != cert.currency:
        return False
    declaration = normalise_ref(cert.declaration_ref)
    if declaration and normalise_ref(c.declaration_ref) == declaration:
        dates = (cert.declaration_date, c.declaration_date)
        return None in dates or dates[0] == dates[1]
    invoice = normalise_ref(c.invoice_ref)
    return invoice is not None and invoice in cert.references


def match_certificate(cert: CertificateFacts, candidates: Sequence[Candidate]) -> MatchOutcome:
    named = sorted(
        (c for c in candidates if names_it(cert, c)), key=lambda c: (c.realised_on, c.id)
    )
    if not named:
        return MatchOutcome(CertificateMatch.UNMATCHED, note="no_record")
    target = round_money(cert.amount, cert.currency)

    def total(group: Sequence[Candidate]) -> Decimal:
        return round_money(sum((c.amount for c in group), Decimal(0)), cert.currency)

    if total(named) == target:
        return MatchOutcome(CertificateMatch.MATCHED, tuple(c.id for c in named))
    if len(named) > MAX_SUBSET_CANDIDATES:
        return MatchOutcome(CertificateMatch.UNMATCHED, note="amount_mismatch")
    for size in range(1, len(named)):
        hits = [g for g in itertools.combinations(named, size) if total(g) == target]
        if len(hits) == 1:
            return MatchOutcome(CertificateMatch.MATCHED, tuple(c.id for c in hits[0]))
        if len(hits) > 1:
            return MatchOutcome(CertificateMatch.AMBIGUOUS, note="ambiguous")
    return MatchOutcome(CertificateMatch.UNMATCHED, note="amount_mismatch")
