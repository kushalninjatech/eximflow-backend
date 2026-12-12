"""Where a fact, a trigger or a text came from (ADR 0210 §4.2 and §5.2, ADR 0213). Pure data.

Two scales:

- `Provenance` of the facts behind something (a desk's snapshot facts, the trigger of a proposed
  action), most trusted first. An approval records the *least trusted* provenance of the facts
  that triggered it as `trigger_provenance`.
- `ContentProvenance` of the words an outward action would send: our own `template`, text a
  model wrote (`ai_text`), or text a model wrote after reading something from outside the company
  (`ai_text_untrusted_context`). A person's own message (composer, inbox reply) is `person`.

`decide_route` reads both: an untrusted trigger reaches a person unless the action allows one
(`ActionSpec.tainted_trigger_allowed`), and only template wording can run on its own in v1.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Final


class Provenance(StrEnum):
    """Where a fact came from (ADR 0210 §4.2), most trusted first."""

    PERSON = "person"
    MASTER_DATA = "master_data"
    DETERMINISTIC = "deterministic"
    # Schema-validated carrier or bank data.
    EXTERNAL_SYSTEM = "external_system"
    # Typed output of a model over our own records.
    AI_TRUSTED_INPUT = "ai_trusted_input"
    # Typed output of a reader over email, WhatsApp, PDF, web or external-agent content.
    AI_UNTRUSTED_INPUT = "ai_untrusted_input"


# Most trusted first: `least_trusted` picks the latest of these.
PROVENANCE_ORDER: Final = tuple(Provenance)


def least_trusted(provenances: Iterable[Provenance]) -> Provenance:
    """The least trusted of `provenances`; nothing known is treated as untrusted (fail closed)."""
    found = list(provenances)
    if not found:
        return Provenance.AI_UNTRUSTED_INPUT
    return max(found, key=PROVENANCE_ORDER.index)


class ContentProvenance(StrEnum):
    """Who chose the words of what would be sent (ADR 0210 §5.2)."""

    # Our own wording: a template filled with values from records and master data.
    TEMPLATE = "template"
    # A model wrote the words from our own records.
    AI_TEXT = "ai_text"
    # A model wrote the words after reading content from outside the company.
    AI_TEXT_UNTRUSTED_CONTEXT = "ai_text_untrusted_context"
    # A person wrote it and sent it themselves (ADR 0096).
    PERSON = "person"


# Content that may go out without a person in v1: only our own templates.
AUTOMATIC_CONTENT: Final = frozenset({ContentProvenance.TEMPLATE})
