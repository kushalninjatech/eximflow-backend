"""How far a party's tax id can be trusted, decided by the party's country pack (ADR 0119 §1).

Every pack on main either validates a tax-id type (format, plus a check digit where the scheme has
one: `ChecksumStatus` on the type) or says nothing about it; `_global` knows no national ids, so
ids of a country without a deep pack are accepted as written and reported `unverified`. The
assessment is pure and cheap, so the API computes it on every read; stored statuses only serve
filtering and are kept in step on writes and by `scripts/recheck_tax_ids.py`.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.setup_constants import UNTYPED_TAX_IDS, TaxIdCheck, TaxIdStatus
from app.packs.base import ChecksumStatus, CountryPack, TaxIdType, normalize_tax_id
from app.packs.registry import get_pack
from app.validators.codes import ValidationCode
from app.validators.result import Issue, Result, failed

_CHECKS: dict[ChecksumStatus, TaxIdCheck] = {
    ChecksumStatus.VERIFIED: TaxIdCheck.CHECK_DIGIT,
    ChecksumStatus.UNOFFICIAL: TaxIdCheck.UNOFFICIAL_CHECK_DIGIT,
    ChecksumStatus.NONE: TaxIdCheck.FORMAT,
}


@dataclass(frozen=True, slots=True)
class TaxIdAssessment:
    type: str  # upper-case type code (the pack's code when it knows the type)
    value: str  # normalised by the pack's validator, else as written (spaces/dashes stripped)
    status: TaxIdStatus
    check: TaxIdCheck
    name: str | None  # the pack's display name for the type
    # The error that makes it invalid, or a warning (an unofficial check digit that failed).
    issue: Issue | None = None
    # The type isn't one the country's pack knows (only possible for INVALID).
    unknown_type: bool = False

    @property
    def ok(self) -> bool:
        return self.status is not TaxIdStatus.INVALID

    def stored(self) -> dict[str, str]:
        """The JSON kept on the party: type, value and the status at write time."""
        return {"type": self.type, "value": self.value, "status": self.status.value}


def allowed_types(pack: CountryPack) -> tuple[str, ...]:
    return (*(t.code for t in pack.tax_ids), *sorted(UNTYPED_TAX_IDS))


def _as_written(raw: str) -> str:
    return normalize_tax_id(raw) or raw.strip()


def assess_tax_id(country: str | None, type_code: str, raw: str) -> TaxIdAssessment:
    """Check one id against the pack of `country` (ISO alpha-2; EU members get their VAT rules)."""
    pack = get_pack(country)
    kind = type_code.strip().upper()
    known: TaxIdType | None = pack.tax_id_type(kind)
    if kind in UNTYPED_TAX_IDS or (known is None and not pack.tax_ids):
        # Untyped, or a country whose pack knows no tax ids: nothing can check it.
        return TaxIdAssessment(
            kind, _as_written(raw), TaxIdStatus.UNVERIFIED, TaxIdCheck.NONE, None
        )
    if known is None:
        result: Result[str] = failed(
            ValidationCode.TAX_ID_TYPE_UNKNOWN, tax_id_type=kind, country=pack.name
        )
        return TaxIdAssessment(
            kind,
            _as_written(raw),
            TaxIdStatus.INVALID,
            TaxIdCheck.NONE,
            None,
            issue=result.errors[0],
            unknown_type=True,
        )
    check = _CHECKS[known.checksum]
    result = known.validate(raw)
    if not result.ok or result.value is None:
        return TaxIdAssessment(
            known.code,
            result.value or _as_written(raw),
            TaxIdStatus.INVALID,
            check,
            known.name,
            issue=result.errors[0] if result.errors else None,
        )
    status = (
        TaxIdStatus.VERIFIED
        if known.checksum is ChecksumStatus.VERIFIED and not result.warnings
        else TaxIdStatus.FORMAT_CHECKED
    )
    warning = result.warnings[0] if result.warnings else None
    return TaxIdAssessment(known.code, result.value, status, check, known.name, issue=warning)


def assess_tax_ids(country: str | None, entries: list[dict[str, object]]) -> list[TaxIdAssessment]:
    """Assess stored or submitted entries (`{"type", "value", ...}`), in order."""
    return [
        assess_tax_id(country, str(e.get("type", "")), str(e.get("value", ""))) for e in entries
    ]
