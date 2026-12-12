"""Retention per record type from pack facts (ADR 0282): `decide` picks the longest applicable
`RetentionRule`; `dates` computes when its period starts."""

from app.services.retention.dates import RecordDates
from app.services.retention.rules import (
    DEFAULT_BASIS,
    DEFAULT_YEARS,
    RetentionDecision,
    decide,
    latest,
    retained_types,
)

__all__ = [
    "DEFAULT_BASIS",
    "DEFAULT_YEARS",
    "RecordDates",
    "RetentionDecision",
    "decide",
    "latest",
    "retained_types",
]
