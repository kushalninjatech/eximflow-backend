"""Compare a received letter of credit with the terms sheet of the orders it covers (ADR 0137):
the deviations LC scrutiny flags on its clauses. Reads only."""

from __future__ import annotations

from dataclasses import dataclass

from app.core import copy
from app.core.rules_constants import ShipmentTerm
from app.models.lc_terms_sheet import LcTermsSheet
from app.models.letter_of_credit import LetterOfCredit
from app.repositories.lc_terms_sheet import LcTermsLookupRepository, LcTermsSheetRepository
from app.rules.lc import terms_sheet as rules
from app.schemas.lc_terms_sheet import DeviationRead
from app.validators.iso import country


def country_name(code: str | None) -> str:
    found = country(code) if code else None
    return found.name if found is not None else (code or "")


@dataclass(frozen=True)
class TermsCheck:
    sheet: LcTermsSheet
    deviations: list[DeviationRead]


def deviation_read(d: rules.Deviation) -> DeviationRead:
    template = copy.LC_TERMS_DEVIATIONS[d.field]
    return DeviationRead(
        clause_key=d.clause_key,
        field=d.field,
        severity=d.severity,
        expected=d.expected,
        found=d.found,
        message=template.format(expected=d.expected or "-", found=d.found or "-")[:500],
    )


class TermsSheetChecker:
    """The deviations of a received LC from the terms sheet of the orders it covers."""

    def __init__(self, sheets: LcTermsSheetRepository, lookups: LcTermsLookupRepository) -> None:
        self._sheets = sheets
        self._lookups = lookups

    async def check(self, lc: LetterOfCredit) -> TermsCheck | None:
        sheet = await self._sheets.best_for_orders(await self._lookups.lc_orders(lc))
        if sheet is None:
            return None
        terms = rules.LcTermsSheetTerms.model_validate(sheet.terms)
        received = rules.ReceivedLC(
            currency=lc.currency,
            amount=lc.amount,
            tolerance_plus_pct=lc.tolerance_plus_pct,
            tolerance_minus_pct=lc.tolerance_minus_pct,
            expiry_date=lc.expiry_date,
            expiry_place=lc.expiry_place,
            latest_shipment_date=lc.latest_shipment_date,
            presentation_days=lc.presentation_days,
            partial_shipments=ShipmentTerm(lc.partial_shipments) if lc.partial_shipments else None,
            transhipment=ShipmentTerm(lc.transhipment) if lc.transhipment else None,
            port_of_loading=lc.port_of_loading,
            port_of_discharge=lc.port_of_discharge,
            draft_terms=lc.draft_terms,
            goods_description=lc.goods_description,
            documents=tuple(
                rules.ReceivedDocument(position, code)
                for position, code in await self._lookups.lc_documents(lc.id)
            ),
        )
        names = [country_name(terms.expiry_country)] if terms.expiry_country else []
        found = rules.deviations(terms, received, country_names=names)
        return TermsCheck(sheet, [deviation_read(d) for d in found])
