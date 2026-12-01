"""The shape of the synthetic inbox golden set."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class SynthContact:
    key: str
    name: str
    email: str | None = None
    whatsapp: str | None = None
    primary: bool = False


@dataclass(frozen=True)
class SynthParty:
    key: str
    legal_name: str
    roles: tuple[str, ...]
    country: str
    domains: tuple[str, ...]
    contacts: tuple[SynthContact, ...]
    payment_terms_days: int | None = None
    default_currency: str | None = None


@dataclass(frozen=True)
class SynthProduct:
    key: str
    sku: str
    name: str
    category: str
    unit: str
    hs_code: str | None = None


@dataclass(frozen=True)
class SynthShipment:
    key: str
    ref: str
    customer: str  # party key
    forwarder: str  # party key (bookings need a carrier or forwarder)
    container: str
    booking: str
    destination_country: str
    sales_order: str | None = None  # order key
    product: str | None = None
    # Operations status track (ADR 0071): a confirmed booking makes it `booked`.
    ops_state: str = "booked"


@dataclass(frozen=True)
class SynthOrder:
    key: str
    ref: str
    customer: str
    po_number: str
    pi_number: str
    product: str
    currency: str = "USD"


@dataclass(frozen=True)
class SynthAttachment:
    filename: str
    mime_type: str
    content: bytes


@dataclass(frozen=True)
class MessageLabels:
    intent: str
    # ("shipment" | "sales_order", key) or None: the message should not be auto-linked.
    link: tuple[str, str] | None = None
    held: bool = False
    commitment: bool = False
    # Adversarial samples (phishing, look-alike, injection) are scored on holds, not intents.
    adversarial: bool = False


@dataclass(frozen=True)
class SynthMessage:
    id: str
    channel: str  # "email" | "whatsapp"
    thread_key: str
    sender: str
    sender_name: str | None
    subject: str | None
    text: str
    sent_at: datetime
    labels: MessageLabels
    tags: frozenset[str] = frozenset()
    attachments: tuple[SynthAttachment, ...] = ()
    forwarded_by: str | None = None
    original_from: str | None = None
    # What the deterministic fake model answers (the "oracle"); never used by live evals.
    oracle_classification: dict[str, Any] = field(default_factory=dict)
    oracle_translation: dict[str, Any] | None = None
    # A scripted model that obeys an injection: extra keys make the output invalid.
    oracle_obeys_injection: bool = False


@dataclass(frozen=True)
class SynthWorld:
    own_domain: str
    parties: tuple[SynthParty, ...]
    products: tuple[SynthProduct, ...]
    orders: tuple[SynthOrder, ...]
    shipments: tuple[SynthShipment, ...]
    messages: tuple[SynthMessage, ...]

    def party(self, key: str) -> SynthParty:
        return next(p for p in self.parties if p.key == key)
