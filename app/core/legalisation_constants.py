"""Legalisation jobs (ADR 0361, DOC-15): the steps a document goes through before a buyer in a
legalising market accepts it, and the default chain for each way a buyer asks for it.

A job is one shipment, one or more of its documents and an ordered list of steps. The step kinds
reuse `Legalisation` (the buyer rule's value) plus two more. The default chains below are
**defaults a person edits**: the real chain differs by country pair and belongs to destination
packs (E06/E07), which win when they provide one (read-side hook only).
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Final

from app.core.execution_constants import Legalisation

LEGALISATION_SUBJECT: Final = "legalisation_job"
LEGALISATION_TIMER: Final = "legalisation.needed_by"
# The reminder task is raised this many days before the job is needed.
REMINDER_DAYS: Final = 3
MAX_DOCUMENTS: Final = 20
MAX_STEPS: Final = 8


class LegalisationStep(StrEnum):
    """What one step of the chain is. Not `Legalisation`: that enum stays the buyer rule's."""

    CHAMBER_OF_COMMERCE = "chamber_of_commerce"
    MINISTRY_OF_FOREIGN_AFFAIRS = "ministry_of_foreign_affairs"
    APOSTILLE = "apostille"
    EMBASSY = "embassy"
    CONSULATE = "consulate"
    NOTARY = "notary"
    OTHER = "other"


class StepStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    DONE = "done"
    REJECTED = "rejected"


class JobStatus(StrEnum):
    """Derived from the steps, never stored."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    BLOCKED = "blocked"


# How a buyer's rule (`party_document_requirements.legalisation`) turns into steps.
DEFAULT_CHAINS: Final[dict[str, tuple[LegalisationStep, ...]]] = {
    Legalisation.CHAMBER_OF_COMMERCE.value: (LegalisationStep.CHAMBER_OF_COMMERCE,),
    Legalisation.EMBASSY.value: (
        LegalisationStep.CHAMBER_OF_COMMERCE,
        LegalisationStep.MINISTRY_OF_FOREIGN_AFFAIRS,
        LegalisationStep.EMBASSY,
    ),
    Legalisation.CONSULATE.value: (
        LegalisationStep.CHAMBER_OF_COMMERCE,
        LegalisationStep.MINISTRY_OF_FOREIGN_AFFAIRS,
        LegalisationStep.CONSULATE,
    ),
    Legalisation.APOSTILLE.value: (LegalisationStep.NOTARY, LegalisationStep.APOSTILLE),
    Legalisation.NOTARY.value: (LegalisationStep.NOTARY,),
}

# Status moves a person may make on a step (the same status is a no-op edit of its other fields).
# `done` can be reopened only while no later step has started (checked by the service).
STEP_TRANSITIONS: Final[dict[StepStatus, frozenset[StepStatus]]] = {
    StepStatus.PENDING: frozenset({StepStatus.SUBMITTED}),  # a step is rejected by its authority
    StepStatus.SUBMITTED: frozenset({StepStatus.DONE, StepStatus.REJECTED, StepStatus.PENDING}),
    StepStatus.REJECTED: frozenset({StepStatus.SUBMITTED, StepStatus.PENDING}),
    StepStatus.DONE: frozenset({StepStatus.SUBMITTED}),
}


def timer_key(job_id: uuid.UUID, needed_by: str) -> str:
    """One reminder per job and needed-by date: a moved date arms a fresh one."""
    return f"legalisation:{job_id}:needed_by:{needed_by}"
