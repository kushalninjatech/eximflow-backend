"""Export controls API (ADR 0284, BM-116): product classifications per control-list regime, the
licence register and end-user statements.

This module holds what both services share: the API shapes #109's contract schemas don't carry
(request bodies whose product or licence comes from the path, reads with computed fields) and the
lookup of a regime in the packs a workspace trades under. A regime is usable when a pack the
workspace works with states it in force today: the home pack, the enabled destination packs
(`/workspace/country-packs`), and the pack of the record's own country (the product's origin, the
licence holder's country).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.core import copy
from app.core.exceptions import UnprocessableError
from app.core.export_control_constants import ClassificationMethod
from app.core.rules_constants import FactStatus
from app.packs.facts import ExportControlRegime
from app.packs.registry import get_pack, list_packs
from app.schemas.common import Decimal4, StrictModel
from app.schemas.export_controls import ClassificationRead as ClassificationRecord
from app.schemas.export_controls import (
    DrawdownRead,
    EndUserStatementRead,
    LicenceCreate,
    LicenceUpdate,
)
from app.schemas.export_controls import LicenceRead as LicenceRecord
from app.schemas.money import Notes, Ref120
from app.schemas.pagination import Page

# Classifications whose `review_on` falls within this many days (or has passed) are review-due.
REVIEW_DUE_DAYS = 30

# Regime and code arrive as free text, so a bad one gets the ticket's error code (422
# `export_control_regime_unknown` / `export_control_code_invalid`) from the service, not a
# generic schema error. The bounds only stop oversized input.
RegimeInput = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
CodeInput = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


# ---------------------------------------------------------------- classifications


class ClassificationCreate(StrictModel):
    """Classify the product (from the path) under one regime: its code on the list, or not listed
    (`not_listed: true`, no code)."""

    regime: RegimeInput
    code: CodeInput | None = None
    not_listed: bool = False
    method: ClassificationMethod
    evidence_document_id: uuid.UUID | None = None
    review_on: date | None = None
    notes: Notes | None = None
    # Defaults to the regime's list version in force (the pack's `list_version`).
    list_version: Ref120 | None = None


class ClassificationUpdate(StrictModel):
    """PATCH: only the fields sent change. The regime identifies the classification and doesn't
    change (archive it and classify again). A new code or `not_listed` is checked against the
    regime and, unless a `list_version` is sent, takes the regime's list version in force;
    `list_version: null` also means the regime's list version in force."""

    code: CodeInput | None = None
    not_listed: bool | None = None
    method: ClassificationMethod | None = None
    evidence_document_id: uuid.UUID | None = None
    review_on: date | None = None
    notes: Notes | None = None
    list_version: Ref120 | None = None


class ExportClassificationRead(ClassificationRecord):
    """A classification with its regime as the pack states it today."""

    # The regime's name ("Export Administration Regulations"); None when no pack states it.
    regime_name: str | None
    # What to print: the code, or the regime's not-listed code ("EAR99") when not listed.
    display_code: str | None
    # Whether the regime's facts were checked against their source (`verified`) or not yet.
    fact_status: FactStatus | None


class ClassificationList(BaseModel):
    items: list[ExportClassificationRead]


# ---------------------------------------------------------------- licences


class ExportLicenceStatus(StrEnum):
    """A licence's standing today, computed from its dates and what has been drawn."""

    VALID = "valid"
    NOT_YET_VALID = "not_yet_valid"  # before `valid_from`
    EXPIRED = "expired"  # after `valid_to`
    EXHAUSTED = "exhausted"  # value or quantity used has reached its cap


# The licence shapes of #109 under names of their own: `LicenceCreate`, `LicenceRead` and
# `LicenceUpdate` are already the advance-authorisation licences' OpenAPI components
# (`app/schemas/licence.py`), and two classes with one name would rename both in the schema.
class ExportLicenceCreate(LicenceCreate):
    """Record an export licence: individual, global or general (with its name)."""

    # Free text like a classification's: an unknown regime, whatever its shape, is 422
    # `export_control_regime_unknown` from the service, not #109's `RegimeCode` pattern error.
    regime: RegimeInput


class ExportLicenceUpdate(LicenceUpdate):
    """PATCH: only the fields sent change; regime, number and what was drawn don't."""


class ExportLicenceRead(LicenceRecord):
    """A licence with its balances (cap minus used; None without a cap; negative when
    overdrawn), its status today and its drawdowns (reversed ones included, oldest first)."""

    value_balance: Decimal4 | None
    quantity_balance: Decimal4 | None
    status: ExportLicenceStatus
    drawdowns: list[DrawdownRead]


ExportLicencePage = Page[ExportLicenceRead]


class EndUserStatementCreate(StrictModel):
    """A signed end-user statement from a party, already stored as a document, attached to the
    licence in the path."""

    party_id: uuid.UUID
    document_id: uuid.UUID
    signed_on: date | None = None
    valid_to: date | None = None


class EndUserStatementList(BaseModel):
    items: list[EndUserStatementRead]


# ---------------------------------------------------------------- regimes from the packs


def pack_codes(home: str | None, enabled: Iterable[str], own: str | None) -> list[str]:
    """The packs a record's regime may come from, in lookup order, each once."""
    out: list[str] = []
    for code in (home, *enabled, own):
        key = (code or "").strip().upper()
        if key and key not in out:
            out.append(key)
    return out


def find_regime(codes: Iterable[str], regime: str, on: date) -> ExportControlRegime | None:
    """The regime `regime` in force on `on` in the first of these packs that states it."""
    for code in codes:
        found = get_pack(code).export_control_regime(regime, on)
        if found is not None:
            return found
    return None


def describe_regime(codes: Iterable[str], regime: str, on: date) -> ExportControlRegime | None:
    """The regime to show next to a stored classification: from the workspace's packs first, else
    any pack that states it (in force today, else its latest row), else None."""
    found = find_regime(codes, regime, on)
    if found is not None:
        return found
    rows = [r for p in list_packs() for r in p.export_control_regimes if r.code == regime]
    current = [r for r in rows if r.in_force(on)]
    if current:
        return current[0]
    return max(rows, key=lambda r: r.effective_from or date.min, default=None)


def require_regime(codes: Iterable[str], regime: str, on: date) -> ExportControlRegime:
    """422 `export_control_regime_unknown` unless a pack of the workspace states the regime."""
    key = regime.strip().upper()
    found = find_regime(codes, key, on) if key else None
    if found is None:
        raise UnprocessableError(
            copy.EXPORT_CONTROLS["regime_unknown"].format(regime=key or regime),
            context={"regime": key},
            details={"code": "export_control_regime_unknown"},
        )
    return found


def code_invalid(regime: ExportControlRegime, message: str, code: str | None) -> UnprocessableError:
    return UnprocessableError(
        message.format(regime=regime.name, code=code or ""),
        context={"regime": regime.code, "code": code},
        details={"code": "export_control_code_invalid"},
    )


def require_listed_code(regime: ExportControlRegime, code: str) -> None:
    """422 `export_control_code_invalid` unless `code` has the shape of an entry on the list."""
    if not regime.is_listed_code(code):
        raise code_invalid(regime, copy.EXPORT_CONTROLS["code_invalid"], code)


def display_code(
    regime: ExportControlRegime | None, code: str | None, not_listed: bool
) -> str | None:
    if not_listed:
        return regime.not_listed_code if regime is not None else None
    return code


__all__ = [
    "REVIEW_DUE_DAYS",
    "ClassificationCreate",
    "ClassificationList",
    "ClassificationUpdate",
    "EndUserStatementCreate",
    "EndUserStatementList",
    "ExportClassificationRead",
    "ExportLicenceCreate",
    "ExportLicencePage",
    "ExportLicenceRead",
    "ExportLicenceStatus",
    "ExportLicenceUpdate",
    "describe_regime",
    "display_code",
    "find_regime",
    "pack_codes",
    "require_listed_code",
    "require_regime",
]
