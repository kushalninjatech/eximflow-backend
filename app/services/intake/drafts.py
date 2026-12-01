"""Deterministic message drafts (hard rule 6): acknowledgements, promise follow-ups, clarifying
questions and quotation covers are templates filled from master data and typed values.

Nothing from the untrusted message body is pasted into a draft: no promise text, no names the
sender typed, no amounts. A reference number (PO/RFQ) found by regex is the only value taken from
a message, and it is restricted to the reference alphabet.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.core import copy
from app.core.intake_constants import IntakeIntent

_REF_SAFE = re.compile(r"^[A-Z0-9][A-Z0-9/\-]{1,24}$")


def safe_ref(value: str | None) -> str | None:
    if value is None:
        return None
    upper = value.strip().upper()
    return upper if _REF_SAFE.match(upper) else None


def compose(contact_name: str | None, *paragraphs: str) -> str:
    greeting = copy.INTAKE_TEMPLATES["greeting"].format(name=(contact_name or "Sir or Madam"))
    body = "\n\n".join(p for p in paragraphs if p)
    return f"{greeting}\n\n{body}\n\n{copy.INTAKE_TEMPLATES['signoff']}"


ACK_TEMPLATES: dict[IntakeIntent, str] = {
    IntakeIntent.PURCHASE_ORDER: "ack_purchase_order",
    IntakeIntent.COMPLAINT: "ack_complaint",
    IntakeIntent.PAYMENT_ADVICE: "ack_payment_advice",
}


def ack_body(intent: IntakeIntent, contact_name: str | None, ref: str | None) -> str | None:
    key = ACK_TEMPLATES.get(intent)
    if key is None:
        return None
    clean = safe_ref(ref)
    text = copy.INTAKE_TEMPLATES[key].format(ref=f" {clean}" if clean else "")
    return compose(contact_name, text)


def follow_up_body(contact_name: str | None, *, involves_document: bool, due_local: str) -> str:
    what = "the documents you mentioned" if involves_document else "the update you mentioned"
    return compose(
        contact_name,
        copy.INTAKE_TEMPLATES["follow_up"].format(promise=f"{what} by {due_local}"),
    )


def clarify_body(contact_name: str | None, gaps: Sequence[str], ref: str | None) -> str:
    clean = safe_ref(ref)
    questions = "\n".join(
        f"- {copy.REQUIREMENT_FIELD_QUESTIONS[g]}"
        for g in gaps
        if g in copy.REQUIREMENT_FIELD_QUESTIONS
    )
    return compose(
        contact_name,
        copy.INTAKE_TEMPLATES["clarify_intro"].format(ref=f" ({clean})" if clean else ""),
        questions,
        copy.INTAKE_TEMPLATES["clarify_outro"],
    )


@dataclass(frozen=True, slots=True)
class QuoteLine:
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal | None


def _num(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text


def quotation_body(
    contact_name: str | None,
    *,
    ref: str,
    currency: str,
    lines: Sequence[QuoteLine],
    incoterm: str,
    payment_terms: str | None,
    valid_until: date | None,
) -> str:
    rendered: list[str] = []
    for ln in lines:
        if ln.unit_price is None:
            rendered.append(
                copy.INTAKE_TEMPLATES["quotation_line_unpriced"].format(
                    description=ln.description, quantity=_num(ln.quantity), unit=ln.unit
                )
            )
        else:
            rendered.append(
                copy.INTAKE_TEMPLATES["quotation_line"].format(
                    description=ln.description,
                    quantity=_num(ln.quantity),
                    unit=ln.unit,
                    price=_num(ln.unit_price),
                    currency=currency,
                )
            )
    text = copy.INTAKE_TEMPLATES["quotation"].format(
        ref=ref,
        lines="\n".join(rendered),
        incoterm=incoterm,
        payment=payment_terms or "as agreed",
        valid=valid_until.isoformat() if valid_until else "on request",
    )
    return compose(contact_name, text)


def local_label(at: datetime) -> str:
    """'30 Nov 18:00' in the zone `at` carries."""
    return at.strftime("%d %b %H:%M")
