"""Value sets of the products-and-pricing module (ADRs 0082-0084), mirrored by CHECK constraints
(ADR 0006)."""

from __future__ import annotations

from enum import StrEnum

# Numbering series key for price lists (PRL-0001; `PL` is the packing list's).
PRICE_LIST_SERIES = "price_list"


class ProductGroupBy(StrEnum):
    """Board columns of the products list (PRD-01)."""

    CATEGORY = "category"
    HS_CHAPTER = "hs_chapter"
    DG = "dg"
    ORIGIN_COUNTRY = "origin_country"


class PriceListStatus(StrEnum):
    """Only active lists price anything; drafts are being prepared, inactive ones are kept."""

    DRAFT = "draft"
    ACTIVE = "active"
    INACTIVE = "inactive"


class PriceScope(StrEnum):
    """Whom a price list applies to, most specific first (the lookup's first tie-break)."""

    BUYER = "buyer"
    COUNTRY = "country"
    GENERAL = "general"


SCOPE_RANK: dict[PriceScope, int] = {
    PriceScope.BUYER: 3,
    PriceScope.COUNTRY: 2,
    PriceScope.GENERAL: 1,
}


class BulkUpdateMethod(StrEnum):
    PERCENT = "percent"
    AMOUNT = "amount"


class RoundingMode(StrEnum):
    HALF_UP = "half_up"
    UP = "up"
    DOWN = "down"


class PriceHistoryKind(StrEnum):
    QUOTATION = "quotation"
    SALES_ORDER = "sales_order"


class CandidateOutcome(StrEnum):
    """Why a price list did or didn't price a lookup (the "explain" of QUO-02's price pre-fill)."""

    MATCHED = "matched"
    OUTRANKED = "outranked"
    NOT_ACTIVE = "not_active"
    NOT_VALID_ON_DATE = "not_valid_on_date"
    BUYER_NOT_COVERED = "buyer_not_covered"
    CURRENCY_MISMATCH = "currency_mismatch"
    INCOTERM_MISMATCH = "incoterm_mismatch"
    PACKING_MISMATCH = "packing_mismatch"
    UNIT_NOT_CONVERTIBLE = "unit_not_convertible"
    BELOW_MOQ = "below_moq"
