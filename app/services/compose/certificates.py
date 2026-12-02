"""What a beneficiary certificate certifies, from master data only (ADR 0124). Pure.

Sources, in this order:

1. the letter of credit's 46A clauses that call for a beneficiary's certificate (the LC parser
   types them `BC`): "BENEFICIARY'S CERTIFICATE CERTIFYING THAT ONE SET OF NON-NEGOTIABLE
   DOCUMENTS HAS BEEN SENT TO THE APPLICANT" becomes "WE HEREBY CERTIFY THAT ONE SET OF
   NON-NEGOTIABLE DOCUMENTS HAS BEEN SENT TO THE APPLICANT." — the credit's words after
   "certifying/stating/confirming/declaring ... that", verbatim;
2. 47A conditions that name the beneficiary's certificate and say what it must certify;
3. the buyer's own document requirements for `BC` (PTY-08): each line of their wording, as
   written.

Nothing is invented: a clause that doesn't say what to certify contributes nothing, and a
certificate with no statement at all is refused by the loader (`no_certificate_statements`).
ISBP 821 (beneficiary's certificate): the certificate must show the data and certification the
credit requires, need not repeat the credit's wording word for word, and must not conflict with
it — mirroring the credit's words is the safe choice. TODO(verify): the ISBP 821 paragraph
numbers (Part P) before quoting them on screen.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.services.compose import labels as catalog
from app.services.compose.context import CertificateSnap, StatementSnap

_KIND = re.compile(
    r"BENEFICIAR(?:Y'?S?|IES)'?\s+(?:SIGNED\s+)?(CERTIFICATE|STATEMENT|DECLARATION)",
    re.IGNORECASE,
)
_CERTIFYING = re.compile(
    r"\b(?:CERTIFYING|CERTIFIES|CERTIFY|CERTIFIED|STATING|STATES|STATE|CONFIRMING|CONFIRMS"
    r"|CONFIRM|DECLARING|DECLARES|DECLARE|EVIDENCING|TO\s+THE\s+EFFECT)\s+THAT\s+",
    re.IGNORECASE,
)
_TRAILING = re.compile(r"[\s.;,]+$")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class Clause:
    """An LC clause as stored (`lc_required_documents` / `lc_conditions`)."""

    position: int
    text: str
    # The document types the clause is about (`BC` for a 46A certificate clause; the types a
    # 47A condition mentions).
    types: tuple[str, ...]


def certified_part(clause: str) -> str | None:
    """The words after "certifying that" (or stating/confirming/declaring ... that), verbatim
    and on one line; None when the clause doesn't say what to certify."""
    m = _CERTIFYING.search(clause)
    if m is None:
        return None
    rest = _TRAILING.sub("", _SPACES.sub(" ", clause[m.end() :])).strip()
    return rest[:3800] or None


def title_key(clauses: Iterable[str]) -> str:
    """The certificate's title as the credit names it (certificate, statement or declaration)."""
    for clause in clauses:
        m = _KIND.search(clause)
        if m:
            return f"bc.title_{m.group(1).lower()}"
    return "bc.title_certificate"


def _key(text: str) -> str:
    return _SPACES.sub(" ", text).strip().rstrip(".").upper()


def certificate(
    *,
    document_clauses: Iterable[Clause],
    conditions: Iterable[Clause],
    buyer_wording: Iterable[str],
    language: str,
) -> CertificateSnap | None:
    """The certificate's title and statements, or None when nothing is to be certified."""
    statements: list[StatementSnap] = []
    seen: set[str] = set()
    lc_texts: list[str] = []

    def add(statement: StatementSnap) -> None:
        key = _key(statement.text)
        if key and key not in seen:
            seen.add(key)
            statements.append(statement)

    for clause in document_clauses:
        if "BC" not in clause.types:
            continue
        lc_texts.append(clause.text)
        part = certified_part(clause.text)
        if part is not None:
            add(
                StatementSnap(
                    source="lc_46a",
                    reference=f"46A {clause.position}",
                    clause=clause.text,
                    text=catalog.text(language, "bc.certify_that", statement=part),
                )
            )
    for clause in conditions:
        if "BC" not in clause.types:
            continue
        part = certified_part(clause.text)
        if part is not None:
            lc_texts.append(clause.text)
            add(
                StatementSnap(
                    source="lc_47a",
                    reference=f"47A {clause.position}",
                    clause=clause.text,
                    text=catalog.text(language, "bc.certify_that", statement=part),
                )
            )
    for wording in buyer_wording:
        for line in wording.splitlines():
            if line.strip():
                add(StatementSnap(source="buyer", text=_SPACES.sub(" ", line).strip()[:4000]))
    if not statements:
        return None
    return CertificateSnap(
        title=catalog.text(language, title_key(lc_texts)), statements=statements[:50]
    )
