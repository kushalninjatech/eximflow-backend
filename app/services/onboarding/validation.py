"""Per-proposal checks that consolidation (#689) and review (#690) both run (ADR 0724).

The checks are the ones manual entry makes: party and product values go through the import
wizard's importers (`assess`, nothing is written), so the review shows exactly the errors that
accepting would hit; registrations and bank accounts follow the company screens' rules. A problem
is flagged, never fixed: validation never changes a value. A duplicate of an existing record is
reported and left alone. Messages never repeat a bank value (they are stored in clear text).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from app.core import copy
from app.core.constants import NumberingReset, TradeDirection
from app.core.integration_constants import ImportField, ImportRowStatus
from app.core.numbering import validate_template
from app.core.onboarding_constants import ProposalKind
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.onboarding_import import OnboardingProposal
from app.packs.base import RegistrationType, normalize_tax_id
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import CompanyBankAccountRepository, CompanyRegistrationRepository
from app.repositories.imports import MasterDataLookupRepository
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.reliability import TimerRepository
from app.services.imports.importers import Decision, PartyImporter, ProductImporter, Values
from app.services.imports.values import parse_country
from app.services.onboarding.grouping import (
    account_number_key,
    country_of,
    effective_values,
)
from app.services.party_service import PartyService
from app.services.product_service import ProductService
from app.validators.banking import normalize_iban
from app.validators.codes import ValidationCode

# Warnings consolidation adds (inferred values); they stay until the person edits the field.
INFERENCE_CODES: Final = frozenset({"sku_generated", "from_document_terms", "type_code_inferred"})
BANK_REQUIRED: Final = ("label", "currency", "country", "account_holder", "bank_name")
_PAGE = 200


@dataclass(frozen=True, slots=True)
class Issue:
    field: str | None
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class Validation:
    errors: tuple[Issue, ...] = ()
    warnings: tuple[Issue, ...] = ()
    duplicate_of: tuple[str, uuid.UUID] | None = None  # (record type, id) of an existing record
    duplicate_reason: str | None = None


def issue_message(code: str, **params: object) -> str:
    return copy.ONBOARDING_IMPORT[f"issue.{code}"].format(**params)


def _issue(field: str | None, code: str, **params: object) -> Issue:
    return Issue(field, code, issue_message(code, **params))


def registration_candidates(country: str, number: str) -> list[RegistrationType]:
    """The registration types of the country's pack whose own rule accepts `number` cleanly.
    Free-text types accept anything, so they never count."""
    found: list[RegistrationType] = []
    for rtype in get_pack(country).registration_types():
        if rtype.validator is None:
            continue
        result = rtype.validate(number)
        if result.ok and not result.warnings:
            found.append(rtype)
    return found


def _import_values(values: dict[str, str]) -> Values:
    known = {f.value: f for f in ImportField}
    return {known[k]: v for k, v in values.items() if k in known}


def _errors(decision: Decision) -> tuple[Issue, ...]:
    return tuple(
        Issue(e.field.value if e.field else None, e.code, e.message) for e in decision.errors
    )


def _kept_inference(proposal: OnboardingProposal) -> tuple[Issue, ...]:
    """The inference warnings of consolidation whose field a person has not edited."""
    return tuple(
        Issue(w.get("field"), str(w["code"]), str(w.get("message", "")))
        for w in proposal.warnings or []
        if w.get("code") in INFERENCE_CODES and w.get("field") not in (proposal.edits or {})
    )


async def validate_proposals(
    ctx: TenantContext,
    session: DbSession,
    *,
    home_country: str,
    proposals: Sequence[OnboardingProposal],
) -> dict[uuid.UUID, Validation]:
    """The errors, warnings and duplicate of each proposal (values with edits applied). Existing
    records are loaded once per kind and call."""
    by_kind: dict[str, list[OnboardingProposal]] = {}
    for p in proposals:
        by_kind.setdefault(p.kind, []).append(p)
    out: dict[uuid.UUID, Validation] = {}
    if parties := by_kind.get(ProposalKind.PARTY, []):
        out |= await _validate_parties(ctx, session, parties)
    if products := by_kind.get(ProposalKind.PRODUCT, []):
        out |= await _validate_products(ctx, session, home_country, products)
    if registrations := by_kind.get(ProposalKind.COMPANY_REGISTRATION, []):
        out |= await _validate_registrations(session, home_country, registrations)
    if banks := by_kind.get(ProposalKind.COMPANY_BANK_ACCOUNT, []):
        out |= await _validate_banks(session, banks)
    for p in by_kind.get(ProposalKind.NUMBERING_SERIES, []):
        out[p.id] = _validate_series(p)
    return {p.id: _with_inference(out.get(p.id, Validation()), p) for p in proposals}


def _with_inference(found: Validation, proposal: OnboardingProposal) -> Validation:
    kept = _kept_inference(proposal)
    if not kept:
        return found
    return Validation(
        errors=found.errors,
        warnings=(*found.warnings, *kept),
        duplicate_of=found.duplicate_of,
        duplicate_reason=found.duplicate_reason,
    )


def _audit(session: DbSession) -> tuple[AuditRepository, EventRepository]:
    return AuditRepository(session), EventRepository(session)


async def _validate_parties(
    ctx: TenantContext, session: DbSession, rows: Sequence[OnboardingProposal]
) -> dict[uuid.UUID, Validation]:
    audit, events = _audit(session)
    importer = PartyImporter(
        MasterDataLookupRepository(session),
        PartyService(
            ctx,
            PartyRepository(session),
            PartyAddressRepository(session),
            ContactRepository(session),
            audit,
            events,
        ),
    )
    await importer.load()
    existing = list(importer._keys)
    out: dict[uuid.UUID, Validation] = {}
    for p in rows:
        # Each proposal is checked against the workspace's records only, never against the
        # proposals checked before it.
        importer._keys = list(existing)
        values = effective_values(p.values or {}, p.edits or {})
        decision = importer.assess(_import_values(values), row_number=0)
        duplicate = None
        if decision.status is ImportRowStatus.DUPLICATE and decision.entity_id is not None:
            duplicate = ("party", decision.entity_id)
        errors = _errors(decision)
        if not errors and (tax := _tax_id_issue(values)) is not None:
            errors = (tax,)
        out[p.id] = Validation(
            errors=errors,
            duplicate_of=duplicate,
            duplicate_reason=decision.reason if duplicate else None,
        )
    return out


def _tax_id_issue(values: dict[str, str]) -> Issue | None:
    """A tax id that has the shape of one of the country's types but fails its check (a wrong
    check digit). The importer keeps an id it can't type as unverified, as manual entry does;
    one that is plainly a mistyped GSTIN or VAT number is flagged."""
    country = parse_country(values.get("country", ""))
    value = values.get("tax_id", "")
    if country is None or not value:
        return None
    types = get_pack(country).tax_ids
    results = [(t, t.validate(value)) for t in types]
    if any(r.ok for _, r in results):
        return None
    for t, r in results:
        if r.code is ValidationCode.TAX_ID_CHECKSUM:
            message = copy.COMPANY["tax_id_invalid"].format(type=t.code, message=r.message)
            return Issue("tax_id", "tax_id_invalid", message)
    return None


async def _validate_products(
    ctx: TenantContext, session: DbSession, home_country: str, rows: Sequence[OnboardingProposal]
) -> dict[uuid.UUID, Validation]:
    audit, events = _audit(session)
    importer = ProductImporter(
        MasterDataLookupRepository(session),
        ProductService(
            ctx,
            ProductRepository(session),
            ProductDGRepository(session),
            audit,
            events,
            TimerRepository(session),
        ),
    )
    await importer.load()
    existing = list(importer._keys)
    pack = get_pack(home_country)
    out: dict[uuid.UUID, Validation] = {}
    for p in rows:
        importer._keys = list(existing)
        values = effective_values(p.values or {}, p.edits or {})
        decision = importer.assess(_import_values(values), row_number=0)
        warnings: list[Issue] = []
        hs = values.get("hs_code")
        if hs and not any(e.field is ImportField.HS_CODE for e in decision.errors):
            checked = pack.validate_tariff_code(hs, TradeDirection.EXPORT)
            if not checked.ok:
                warnings.append(Issue("hs_code", "hs_not_in_home_schedule", checked.message or ""))
        duplicate = None
        if decision.status is ImportRowStatus.DUPLICATE and decision.entity_id is not None:
            duplicate = ("product", decision.entity_id)
        out[p.id] = Validation(
            errors=_errors(decision),
            warnings=tuple(warnings),
            duplicate_of=duplicate,
            duplicate_reason=decision.reason if duplicate else None,
        )
    return out


async def _live_registrations(session: DbSession) -> list[tuple[uuid.UUID, str, str, str]]:
    """(id, country, type code, normalised number) of every live registration."""
    repo = CompanyRegistrationRepository(session)
    out: list[tuple[uuid.UUID, str, str, str]] = []
    cursor: str | None = None
    while True:
        page, cursor = await repo.search(
            type_code=None,
            country=None,
            expiring_before=None,
            include_archived=False,
            cursor=cursor,
            limit=_PAGE,
        )
        out += [(r.id, r.country, r.type_code, normalize_tax_id(r.number)) for r in page]
        if cursor is None:
            return out


async def _validate_registrations(
    session: DbSession, home_country: str, rows: Sequence[OnboardingProposal]
) -> dict[uuid.UUID, Validation]:
    existing = await _live_registrations(session)
    out: dict[uuid.UUID, Validation] = {}
    for p in rows:
        values = effective_values(p.values or {}, p.edits or {})
        out[p.id] = _validate_registration(values, home_country, existing)
    return out


def _validate_registration(
    values: dict[str, str],
    home_country: str,
    existing: list[tuple[uuid.UUID, str, str, str]],
) -> Validation:
    country = country_of(values, home_country)
    number = values.get("number", "")
    if not number:
        return Validation(errors=(_issue("number", "required", label="Number"),))
    pack = get_pack(country)
    errors: list[Issue] = []
    warnings: list[Issue] = []
    rtype: RegistrationType | None = None
    code = values.get("type_code", "").strip().upper()
    if code:
        rtype = pack.registration_type(code)
        checked = pack.validate_registration(code, number)
        if rtype is None or not checked.ok:
            message = checked.message or issue_message("registration_type_invalid")
            errors.append(Issue("number", "registration_invalid", message))
            rtype = None
        elif checked.value is not None:
            number = checked.value
    else:
        candidates = registration_candidates(country, number)
        if not candidates:
            errors.append(_issue("number", "registration_invalid"))
        elif len(candidates) == 1:
            rtype = candidates[0]
            code = rtype.code
        else:
            names = ", ".join(f"{c.name} ({c.code})" for c in candidates)
            warnings.append(_issue("type_code", "registration_type_unclear", candidates=names))
    valid_to = values.get("valid_to", "")
    if valid_to:
        try:
            date.fromisoformat(valid_to)
        except ValueError:
            errors.append(_issue("valid_to", "date_invalid"))
    elif rtype is not None and rtype.expires:
        errors.append(_issue("valid_to", "registration_valid_to_required", name=rtype.name))
    duplicate: tuple[str, uuid.UUID] | None = None
    reason: str | None = None
    if code:
        wanted = normalize_tax_id(number)
        for rid, rcountry, rcode, rnumber in existing:
            if (rcountry, rcode, rnumber) == (country, code, wanted):
                duplicate = ("company_registration", rid)
                reason = issue_message("duplicate_registration", name=rcode)[:200]
                break
    return Validation(tuple(errors), tuple(warnings), duplicate, reason)


async def _validate_banks(
    session: DbSession, rows: Sequence[OnboardingProposal]
) -> dict[uuid.UUID, Validation]:
    repo = CompanyBankAccountRepository(session)
    ibans: dict[str, uuid.UUID] = {}
    accounts: dict[str, uuid.UUID] = {}
    cursor: str | None = None
    while True:
        page, cursor = await repo.search(
            currency=None, include_archived=False, cursor=cursor, limit=_PAGE
        )
        for account in page:
            if account.iban:
                ibans.setdefault(normalize_iban(account.iban), account.id)
            if account.account_number:
                accounts.setdefault(account_number_key(account.account_number), account.id)
        if cursor is None:
            break
    out: dict[uuid.UUID, Validation] = {}
    for p in rows:
        values = effective_values(p.values or {}, p.edits or {})
        errors = tuple(
            _issue(name, "required", label=name.replace("_", " ").capitalize())
            for name in BANK_REQUIRED
            if name not in values
        )
        found: uuid.UUID | None = None
        if iban := normalize_iban(values.get("iban", "")):
            found = ibans.get(iban)
        if found is None and (number := account_number_key(values.get("account_number", ""))):
            found = accounts.get(number)
        out[p.id] = Validation(
            errors=errors,
            duplicate_of=("company_bank_account", found) if found else None,
            duplicate_reason=issue_message("duplicate_bank_account") if found else None,
        )
    return out


def _validate_series(p: OnboardingProposal) -> Validation:
    values = effective_values(p.values or {}, p.edits or {})
    errors: list[Issue] = []
    try:
        validate_template(values.get("template", ""))
    except ValueError:
        errors.append(_issue("template", "template_invalid"))
    reset = values.get("reset")
    if reset is not None and reset not in {r.value for r in NumberingReset}:
        errors.append(_issue("reset", "reset_invalid"))
    try:
        if int(values.get("next_value", "")) < 1:
            raise ValueError
    except ValueError:
        errors.append(_issue("next_value", "next_value_invalid"))
    return Validation(errors=tuple(errors))
