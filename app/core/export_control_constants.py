"""Export controls (ADR 0284): how a product was classified against a control list, and the kinds
of licence a workspace records.

A classification says where a product sits on one regime's list (a code, or the regime's
not-listed marker); a licence is what the authority granted, with its caps and what has been
drawn down against it. EximFlow records them; it never applies for or files anything.
"""

from __future__ import annotations

from enum import StrEnum


class ClassificationMethod(StrEnum):
    """Who decided the classification."""

    SELF = "self"  # the workspace's own people, from the product's specification
    SUPPLIER = "supplier"  # the manufacturer's or supplier's statement
    AUTHORITY = "authority"  # a ruling by the licensing authority (CCATS, a DGFT ruling)
    ADVISOR = "advisor"  # an outside trade-compliance advisor


class LicenceKind(StrEnum):
    INDIVIDUAL = "individual"  # one exporter, named items, destinations and end users
    GLOBAL = "global"  # one exporter, many shipments or destinations over its validity
    GENERAL = "general"  # published for everyone who meets its terms (UK OGEL, India's GAET)


class DrawdownSource(StrEnum):
    """Who wrote a licence drawdown."""

    CLEARANCE = "clearance"  # the customs clearance / exit hook (#116)
    MANUAL = "manual"  # anything else: recorded by a person or imported
