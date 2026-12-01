"""The hook the duty-relief ledgers plug into (ADR 0126; built in P1, "incentives-ext").

A relief (EU inward processing, Mexico IMMEX, India Advance Authorisation...) is tracked as claims,
one per shipment: the import placed under the relief (or the export that discharges it), with the
pack's discharge deadline and the authorisation number as a claim fact. The P1 ledger groups those
entries per authorisation (quantities in, discharged, still open; the closing return). Until it
exists, `NoReliefLedger` takes the calls; the incentive service calls the hook in the same
transaction whenever a relief claim is recorded or changes, so a ledger never misses an entry.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class ReliefEntry:
    """A relief claim as the ledger sees it."""

    claim_id: uuid.UUID
    pack_code: str
    programme_code: str
    claim_type: str | None
    shipment_id: uuid.UUID
    # The authorisation it belongs to (the pack's `ReliefTerms.authorisation_fact`), if recorded.
    authorisation_ref: str | None
    declaration_ref: str | None
    declaration_date: date | None
    status: str
    deadline: date | None


class ReliefLedger(Protocol):
    async def entry_changed(self, entry: ReliefEntry) -> None:
        """A relief claim was recorded or changed (status, declaration, deadline, facts)."""
        ...


class NoReliefLedger:
    """No ledger yet (P1): entries stay on the claims."""

    async def entry_changed(self, entry: ReliefEntry) -> None:
        del entry
