"""Value sets for the sales work of C1 (ADRs 0086-0089): cost sheets and the Incoterm ladder,
margin approvals, buyer responses, sales-order amendments and line cancellations, the pipeline.
Each stored value set mirrors a CHECK constraint in migration 0051 (ADR 0006).

Lowest layer: imports nothing from the app except the order constants.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from app.core.order_constants import IncotermCode


class CostStage(StrEnum):
    """Where a cost arises on the way from the seller's door to the buyer's (Incoterms 2020,
    ADR 0086). A term's price includes the costs of the stages it covers (`TERM_STAGES`)."""

    ORIGIN = "origin"  # the goods, packing and marking at the seller's premises
    EXPORT = "export"  # export clearance and pre-carriage to the delivery place / port
    LOADING = "loading"  # origin terminal handling and loading on the main carrier
    CARRIAGE = "carriage"  # main carriage (ocean, air, road, rail)
    INSURANCE = "insurance"  # cargo insurance bought by the seller
    DESTINATION = "destination"  # destination terminal and on-carriage to the named place
    UNLOADING = "unloading"  # unloading at the named place (DPU)
    IMPORT = "import"  # import clearance, duties and taxes (DDP)
    PRICE = "price"  # a share of the price itself (commission, finance, bank charges)


class CostElementCode(StrEnum):
    """Cost-sheet elements (QUO-03). Each has a default stage; `other` may name its stage."""

    PACKING = "packing"
    INLAND_ORIGIN = "inland_origin"
    EXPORT_CLEARANCE = "export_clearance"
    ORIGIN_TERMINAL = "origin_terminal"
    MAIN_FREIGHT = "main_freight"
    INSURANCE = "insurance"
    DESTINATION_TERMINAL = "destination_terminal"
    INLAND_DESTINATION = "inland_destination"
    UNLOADING = "unloading"
    IMPORT_CLEARANCE = "import_clearance"
    DUTIES_TAXES = "duties_taxes"
    FINANCE = "finance"
    COMMISSION = "commission"
    BANK_CHARGES = "bank_charges"
    OTHER = "other"


class CostBasis(StrEnum):
    PER_UNIT = "per_unit"  # an amount per unit of the line's quantity
    PER_LOT = "per_lot"  # an amount for the whole quotation (or one line), allocated by value
    PERCENT = "percent"  # a percentage of the price at the term (insurance: of the cover)


ELEMENT_STAGE: Final[dict[CostElementCode, CostStage]] = {
    CostElementCode.PACKING: CostStage.ORIGIN,
    CostElementCode.INLAND_ORIGIN: CostStage.EXPORT,
    CostElementCode.EXPORT_CLEARANCE: CostStage.EXPORT,
    CostElementCode.ORIGIN_TERMINAL: CostStage.LOADING,
    CostElementCode.MAIN_FREIGHT: CostStage.CARRIAGE,
    CostElementCode.INSURANCE: CostStage.INSURANCE,
    CostElementCode.DESTINATION_TERMINAL: CostStage.DESTINATION,
    CostElementCode.INLAND_DESTINATION: CostStage.DESTINATION,
    CostElementCode.UNLOADING: CostStage.UNLOADING,
    CostElementCode.IMPORT_CLEARANCE: CostStage.IMPORT,
    CostElementCode.DUTIES_TAXES: CostStage.IMPORT,
    CostElementCode.FINANCE: CostStage.PRICE,
    CostElementCode.COMMISSION: CostStage.PRICE,
    CostElementCode.BANK_CHARGES: CostStage.PRICE,
    CostElementCode.OTHER: CostStage.ORIGIN,
}

_I = IncotermCode
_S = CostStage
_E = frozenset({_S.ORIGIN, _S.PRICE})
_F = _E | {_S.EXPORT}
_FOB = _F | {_S.LOADING}
_C = _FOB | {_S.CARRIAGE}
_CI = _C | {_S.INSURANCE}
_D = _CI | {_S.DESTINATION}

# Which stages each Incoterms 2020 rule's price covers (seller's costs, A9). FCA and FAS share a
# stage set (the goods are cleared for export and delivered at the named place / alongside the
# ship); CPT/CIP cover the same stages as CFR/CIF for any mode. D terms carry the seller's own
# insurance when the sheet has one (the seller bears the risk to destination, ADR 0023 §5).
TERM_STAGES: Final[dict[IncotermCode, frozenset[CostStage]]] = {
    _I.EXW: _E,
    _I.FCA: _F,
    _I.FAS: _F,
    _I.FOB: _FOB,
    _I.CFR: _C,
    _I.CIF: _CI,
    _I.CPT: _C,
    _I.CIP: _CI,
    _I.DAP: _D,
    _I.DPU: _D | {_S.UNLOADING},
    _I.DDP: _D | {_S.IMPORT},
}

# Display order of the ladder (QUO-03).
LADDER: Final[tuple[IncotermCode, ...]] = (
    _I.EXW,
    _I.FCA,
    _I.FAS,
    _I.FOB,
    _I.CFR,
    _I.CIF,
    _I.CPT,
    _I.CIP,
    _I.DAP,
    _I.DPU,
    _I.DDP,
)


class MarginApprovalStatus(StrEnum):
    """A quotation's sign-off for a margin below the workspace floor (QUO-07, ADR 0087)."""

    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"


class MarginDecision(StrEnum):
    REQUEST = "requested"
    APPROVE = "approved"
    REJECT = "rejected"


class ResponseDecision(StrEnum):
    """The buyer's answer on one quotation line (QUO-08)."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    COUNTER = "counter"


class ResponseOutcome(StrEnum):
    """The buyer's answer on the whole quotation, derived from its lines."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    COUNTERED = "countered"
    MIXED = "mixed"


class ResponseChannel(StrEnum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    PHONE = "phone"
    MEETING = "meeting"
    PORTAL = "portal"
    OTHER = "other"


class CancellationKind(StrEnum):
    """A sales-order line cancelled in part, or short-closed (the whole open balance)."""

    CANCEL = "cancel"
    SHORT_CLOSE = "short_close"


class PipelineKind(StrEnum):
    REQUIREMENT = "requirement"
    QUOTATION = "quotation"
    SALES_ORDER = "sales_order"


# How old a recorded rate may be for the pipeline and cost sheets (the rate date is shown).
FX_MAX_AGE_DAYS: Final = 30


class FxSource(StrEnum):
    """Where a cost-sheet or pipeline rate came from."""

    GIVEN = "given"  # typed into the cost sheet
    FX_TABLE = "fx_table"  # the workspace's recorded rates (`fx_rates`)
