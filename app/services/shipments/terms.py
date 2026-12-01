"""Defaults of the shipment's parties block from its Incoterm (Incoterms® 2020, ADR 0090). Pure.

- Freight terms: the seller contracts and pays the main carriage under the C and D rules
  (prepaid); under E and F rules the buyer does (collect).
- Insurance: CIF and CIP oblige the seller to insure; under the D rules the seller bears the risk
  until destination, so cover is the seller's concern; under the other rules the risk passes to
  the buyer before the main carriage (the buyer insures).

These are defaults a person can change on the shipment (a seller may prepay FOB freight and invoice
it, for instance).
"""

from __future__ import annotations

from app.core.execution_constants import (
    RISK_TO_DESTINATION_TERMS,
    FreightTerms,
    InsuranceResponsibility,
)
from app.schemas.shipment import ShipmentCreate
from app.validators.incoterms import INCOTERMS_2020


def default_freight_terms(incoterm: str) -> FreightTerms | None:
    rule = INCOTERMS_2020.get(incoterm)
    if rule is None:
        return None
    return FreightTerms.PREPAID if rule.seller_pays_main_carriage else FreightTerms.COLLECT


def default_insurance(incoterm: str) -> InsuranceResponsibility | None:
    rule = INCOTERMS_2020.get(incoterm)
    if rule is None:
        return None
    if rule.seller_insures or incoterm in RISK_TO_DESTINATION_TERMS:
        return InsuranceResponsibility.SELLER
    return InsuranceResponsibility.BUYER


def with_incoterm_defaults(data: ShipmentCreate) -> ShipmentCreate:
    """Fill the freight terms and insurance responsibility the request left out (not those it set
    to null on purpose)."""
    update: dict[str, object] = {}
    if "freight_terms" not in data.model_fields_set:
        update["freight_terms"] = default_freight_terms(data.incoterm)
    if "insurance_responsibility" not in data.model_fields_set:
        update["insurance_responsibility"] = default_insurance(data.incoterm)
    return data.model_copy(update=update) if update else data
