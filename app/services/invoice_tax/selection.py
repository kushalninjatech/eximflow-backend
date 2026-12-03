"""Which tax treatments apply to an invoice, and which one is the default (ADR 0281).

Pure: everything comes from the seller's country pack (`TaxTreatment`, `EInvoiceScheme`, ADR
0230) and three facts about the invoice: the trade direction, the issue date and where the goods
go seen from the seller (`Destination`), plus the buyer's tax-id types the buyer's pack accepts.
The core never branches on a country (hard rule 9): only pack data decides.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import CountryPack
from app.packs.facts import Destination, EInvoiceScheme, TaxTreatment, TreatmentKind
from app.packs.registry import EU_MEMBER_STATES

# `invoices.e_invoice_reference` is varchar(128).
MAX_REFERENCE: Final = 128


class WhyNot(StrEnum):
    """Why a treatment in force for the direction doesn't apply to this invoice."""

    DESTINATION = "destination"
    BUYER_REGISTRATION = "buyer_registration"


class EInvoiceProblem(StrEnum):
    SCHEME_UNKNOWN = "e_invoice_scheme_unknown"
    REFERENCE_INVALID = "e_invoice_reference_invalid"


def destination(
    seller_country: str | None,
    buyer_country: str | None,
    *,
    union: Collection[str] = EU_MEMBER_STATES,
) -> Destination:
    """Where the goods go, seen from the seller. `special_zone` is never inferred: only a person
    chooses it."""
    seller = (seller_country or "").strip().upper()
    buyer = (buyer_country or "").strip().upper()
    if seller and buyer == seller:
        return Destination.DOMESTIC
    if seller in union and buyer in union:
        return Destination.UNION
    return Destination.ABROAD


def buyer_registered_for(treatment: TaxTreatment, buyer_id_types: Collection[str]) -> bool:
    """The buyer holds a tax id (accepted by the buyer's pack) of a type the treatment names."""
    return any(code in buyer_id_types for code in treatment.buyer_ids)


def tax_treatments_in_force(
    pack: CountryPack, direction: TradeDirection, on: date
) -> tuple[TaxTreatment, ...]:
    """Every tax-kind treatment of the pack in force on `on` for `direction`, in pack order.
    Export-control legends are not chosen here."""
    return tuple(
        t
        for t in pack.tax_treatments
        if t.kind is TreatmentKind.TAX and t.direction is direction and t.in_force(on)
    )


def why_not(
    treatment: TaxTreatment, dest: Destination, buyer_id_types: Collection[str]
) -> WhyNot | None:
    """None when the treatment applies to this destination and buyer; else the first reason."""
    if dest not in treatment.destinations:
        return WhyNot.DESTINATION
    if treatment.buyer_registered is not None and treatment.buyer_registered != (
        buyer_registered_for(treatment, buyer_id_types)
    ):
        return WhyNot.BUYER_REGISTRATION
    return None


@dataclass(frozen=True, slots=True)
class Option:
    treatment: TaxTreatment
    why_not: WhyNot | None

    @property
    def applicable(self) -> bool:
        return self.why_not is None


@dataclass(frozen=True, slots=True)
class Selection:
    destination: Destination
    buyer_registered: bool
    # The pack states at least one tax treatment (empty means "nothing stated yet", ADR 0230).
    pack_states_treatments: bool
    options: tuple[Option, ...]
    default: TaxTreatment | None

    @property
    def treatment_required(self) -> bool:
        """An invoice needs a treatment when its seller pack states some for its direction."""
        return self.pack_states_treatments and bool(self.options)

    @property
    def default_code(self) -> str | None:
        return self.default.code if self.default is not None else None


def select(
    pack: CountryPack,
    *,
    direction: TradeDirection,
    on: date,
    dest: Destination,
    buyer_id_types: Iterable[str] = (),
) -> Selection:
    """The options for an invoice and its default: the first applicable one in pack order."""
    ids = frozenset(code.strip().upper() for code in buyer_id_types)
    options = tuple(
        Option(t, why_not(t, dest, ids)) for t in tax_treatments_in_force(pack, direction, on)
    )
    return Selection(
        destination=dest,
        buyer_registered=any(buyer_registered_for(o.treatment, ids) for o in options),
        pack_states_treatments=any(t.kind is TreatmentKind.TAX for t in pack.tax_treatments),
        options=options,
        default=next((o.treatment for o in options if o.applicable), None),
    )


def default_treatment(
    pack: CountryPack,
    *,
    direction: TradeDirection,
    on: date,
    dest: Destination,
    buyer_id_types: Iterable[str] = (),
) -> TaxTreatment | None:
    return select(
        pack, direction=direction, on=on, dest=dest, buyer_id_types=buyer_id_types
    ).default


def known_treatment(
    pack: CountryPack, code: str, *, direction: TradeDirection, on: date
) -> TaxTreatment | None:
    """The tax treatment with this code in the seller pack, in force on `on` for `direction`
    (None: not one a person can choose for this invoice)."""
    key = code.strip().upper()
    return next((t for t in tax_treatments_in_force(pack, direction, on) if t.code == key), None)


def e_invoice_problem(
    pack: CountryPack, scheme_code: str, reference: str, *, on: date
) -> tuple[EInvoiceScheme | None, EInvoiceProblem | None]:
    """Check an e-invoice reference against the seller pack's scheme (in force on `on`)."""
    scheme = pack.e_invoice_scheme(scheme_code, on) if scheme_code.strip() else None
    if scheme is None:
        return None, EInvoiceProblem.SCHEME_UNKNOWN
    value = reference.strip()
    if not value or len(value) > MAX_REFERENCE:
        return scheme, EInvoiceProblem.REFERENCE_INVALID
    if scheme.reference_pattern is not None and not scheme.reference_pattern.fullmatch(value):
        return scheme, EInvoiceProblem.REFERENCE_INVALID
    return scheme, None
