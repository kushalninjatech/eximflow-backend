"""Reports (RPT-01…RPT-09, ADR 0109-0111): keys, column and filter types, who may see a column."""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class ReportKey(StrEnum):
    """The P0 reports (C7). P1 adds lc, sales, margin, freight and licences."""

    ORDER_BOOK = "order-book"
    SHIPMENT_REGISTER = "shipment-register"
    PENDING_DOCUMENTS = "pending-documents"
    RECEIVABLES_AGEING = "receivables-ageing"
    REALISATION_PENDING = "realisation-pending"
    INCENTIVES_PENDING = "incentives-pending"
    EXPORT_REGISTER = "export-register"
    # --- #295 lc report
    LC = "lc"
    # --- end #295
    # --- #299 sales report
    SALES = "sales"
    # --- end #299
    # --- #313 margin and freight reports
    MARGIN = "margin"
    FREIGHT = "freight"
    # --- end #313
    # --- #314 licences report
    LICENCES = "licences"
    # --- end #314


class ColumnType(StrEnum):
    TEXT = "text"
    # A record's human number; the row carries the record id in `<key>_id` for the link.
    REF = "ref"
    DATE = "date"
    # Shown in the workspace's time zone.
    DATETIME = "datetime"
    # Exact decimal; the currency is another column of the row or a fixed code (the base).
    MONEY = "money"
    # Exact decimal; the unit (UN/ECE Rec 20) is another column of the row.
    QUANTITY = "quantity"
    INTEGER = "integer"
    # An exchange rate (exact, up to 8 decimals).
    RATE = "rate"
    PERCENT = "percent"
    BOOLEAN = "boolean"
    # One of a fixed list of codes; the catalogue gives each code's label.
    ENUM = "enum"


class FilterType(StrEnum):
    PARTY = "party"  # a party id (uuid)
    PRODUCT = "product"  # a product id (uuid)
    SHIPMENT = "shipment"  # a shipment id (uuid)
    USER = "user"  # a member's user id (uuid)
    ENUM = "enum"  # one or more of the filter's options
    CURRENCY = "currency"  # ISO 4217 code
    COUNTRY = "country"  # ISO 3166 alpha-2
    PORT = "port"  # UN/LOCODE or a customs port code
    DATE_RANGE = "date_range"  # {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}, both inclusive
    FLAG = "flag"  # true limits the rows; false or absent doesn't
    TEXT = "text"  # case-insensitive search in the report's reference columns


class Sensitivity(StrEnum):
    """Who may see a column (ADR 0110). Hidden columns are absent everywhere, files included."""

    NONE = "none"
    # Supplier costs, supplier identities, margins (ADR 0025): the field policy per class.
    COSTS = "costs"
    # Receivable, realisation and incentive amounts (ADR 0044 §6): `finance:read`.
    AMOUNTS = "amounts"


class RealisationProgress(StrEnum):
    """Where the proceeds of one export invoice stand (realisation-pending)."""

    NOT_RECEIVED = "not_received"
    PART_RECEIVED = "part_received"
    AWAITING_CERTIFICATE = "awaiting_certificate"
    COMPLETE = "complete"


class ReportRequirement(StrEnum):
    """What the workspace's country pack must have for a report to exist there."""

    REALISATION = "realisation"
    INCENTIVES = "incentives"


# Saved views and view preferences of a report live on page `report:<key>`.
REPORT_PAGE_PREFIX: Final = "report:"
# A PDF is for reading: larger reports go to XLSX/CSV (422 above it).
REPORT_PDF_MAX_ROWS: Final = 2_000
# Rows per keyset page when an export job walks a report.
REPORT_EXPORT_BATCH: Final = 1_000
# The JSON `filters` query parameter, at most (as saved views, MAX_FILTERS_BYTES).
REPORT_FILTERS_MAX_BYTES: Final = 8_000


# --- #299 sales report


class SalesCompare(StrEnum):
    """What the sales report compares the period with."""

    PREVIOUS_PERIOD = "previous_period"  # as many days, just before
    PREVIOUS_YEAR = "previous_year"  # the same dates a year earlier
    NONE = "none"


class SalesDimension(StrEnum):
    """What one row of the sales report is (its group-by)."""

    PRODUCT = "product"
    CATEGORY = "category"
    COUNTRY = "country"
    BUYER = "buyer"
    SALESPERSON = "salesperson"
    MONTH = "month"
    QUARTER = "quarter"


# --- end #299


# --- #603 saved view state, groups only
REPORT_MAX_GROUPS: Final = 1_000
# --- end #603


# --- #313 margin and freight reports (ADR 0394)


class VarianceDriver(StrEnum):
    """The cost group whose actual differs most from its costed amount (margin report)."""

    PURCHASE = "purchase"
    FREIGHT = "freight"
    LOCAL = "local"
    FX = "fx"
    OTHER = "other"
    NONE = "none"


class FreightMode(StrEnum):
    """How the cargo travelled (freight report filter)."""

    SEA_FCL = "sea_fcl"
    SEA_LCL = "sea_lcl"
    AIR = "air"


# The margin and freight reports compute each shipment with the shipment-costs and margin
# services (one definition of margin); a filtered set larger than this is refused (422).
REPORT_MARGIN_MAX_SHIPMENTS: Final = 500
# A request without an ETD filter gets the last this many days, up to today.
MARGIN_FREIGHT_DEFAULT_DAYS: Final = 90
# --- end #313
